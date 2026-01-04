#!/usr/bin/env python3
"""
Hybrid SOC estimator that keeps the original dV/dQ tooling intact while
introducing a system-SOC-tracking + dV/dQ activation workflow (with coulomb
counting kept for reference/diagnostics).

The estimator:
    * Uses the system-reported SOC as the initial state for every cell.
    * Follows system SOC deltas by default (instead of standalone coulomb integration).
    * Monitors the smoothed dV/dQ trace in a sliding window (default: 5 samples)
      and checks for a sustained decrease plus a lookup SOC below 40%.
    * When both conditions are met, switches to the dV/dQ-derived SOC.
    * If the dV/dQ signal rises again, the algorithm falls back to system SOC
      delta tracking and restarts the detection process.

Outputs include per-cell data tables and illustrative plots so the optimized
algorithm can be compared against the existing workflow without modifying the
original codebase.
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

try:
    from . import dVdQ_soc_tools as dvdq_module
    from .dVdQ_soc_tools import (
        DVdQConfig,
        DVdQTrace,
        build_pack_dataframe_from_logs,
        compute_dvdq_trace,
        detect_available_cell_indices,
        interpolate_soc_from_lookup,
        load_soc_lookup_table,
        moving_avg_data,
        parse_cell_indices,
        prepare_cell_discharge_dataframe,
    )
except ImportError:  # pragma: no cover - fallback for direct script execution
    import dVdQ_soc_tools as dvdq_module
    from dVdQ_soc_tools import (  # type: ignore
        DVdQConfig,
        DVdQTrace,
        build_pack_dataframe_from_logs,
        compute_dvdq_trace,
        detect_available_cell_indices,
        interpolate_soc_from_lookup,
        load_soc_lookup_table,
        moving_avg_data,
        parse_cell_indices,
        prepare_cell_discharge_dataframe,
    )


@dataclass
class HybridSOCParams:
    """
    Tunable parameters for the hybrid SOC estimator.
    """

    window_samples: int = 5
    soc_activation_threshold: float = 40.0
    monotonic_max_increase: float = 5e-4
    monotonic_min_drop: float = 0.002
    rise_reset_tolerance: float = 5e-4
    soc_clip_min: float = 0.0
    soc_clip_max: float = 100.0
    discharge_current_threshold: float = -5.0
    dvdq_slowdown_gain: float = 0.4
    dvdq_catch_up_gain: float = 0.6

    def validate(self) -> None:
        if self.window_samples < 2:
            raise ValueError("window_samples must be >= 2.")
        if self.soc_clip_max <= self.soc_clip_min:
            raise ValueError("SOC clip range is invalid (max <= min).")
        if self.discharge_current_threshold >= 0:
            raise ValueError("discharge_current_threshold must be negative for a discharge condition.")
        if not (0.0 <= self.dvdq_slowdown_gain <= 1.0):
            raise ValueError("dvdq_slowdown_gain must be between 0 and 1.")
        if not (0.0 <= self.dvdq_catch_up_gain <= 1.0):
            raise ValueError("dvdq_catch_up_gain must be between 0 and 1.")


@dataclass
class HybridSOCResult:
    cell_index: int
    data: pd.DataFrame
    trace: DVdQTrace
    q_rated_ah: float
    t_record_sec: float
    activation_indices: List[int]


def _infer_sampling_period(time_s: np.ndarray) -> float:
    diffs = np.diff(time_s)
    diffs = diffs[np.isfinite(diffs) & (diffs > 0)]
    if diffs.size == 0:
        return 1.0
    return float(np.median(diffs))


def _sustained_decrease(values: Sequence[float], max_increase: float, min_drop: float) -> bool:
    arr = np.asarray(list(values), dtype=float)
    if arr.size < 2 or np.any(~np.isfinite(arr)):
        return False
    diffs = np.diff(arr)
    if np.any(diffs > max_increase):
        return False
    return (arr[0] - arr[-1]) >= min_drop


def _clip_soc(value: float, params: HybridSOCParams) -> float:
    return float(np.clip(value, params.soc_clip_min, params.soc_clip_max))


def compute_hybrid_soc_series(
    prepared_df: pd.DataFrame,
    trace: DVdQTrace,
    soc_lookup: np.ndarray,
    q_rated_ah: float,
    t_record_sec: float,
    cfg: DVdQConfig,
    params: HybridSOCParams,
    freeze_windows: Optional[List[Tuple[pd.Timestamp, Optional[pd.Timestamp]]]] = None,
    freeze_lead_minutes: float = 5.0,
) -> Tuple[pd.DataFrame, List[int]]:
    """
    Build a per-sample SOC table that includes coulomb counting, dV/dQ predictions,
    and the hybrid result with activation flags.
    """
    params.validate()

    if "SystemSOC(%)" not in prepared_df.columns:
        raise ValueError("SystemSOC column missing; required for initialization.")
    if "Current(A)" not in prepared_df.columns:
        raise ValueError("Current(A) column missing; required for coulomb counting.")

    system_soc_raw = pd.to_numeric(prepared_df["SystemSOC(%)"], errors="coerce").to_numpy(dtype=float)
    if np.all(np.isnan(system_soc_raw)):
        raise ValueError("SystemSOC column contains only NaN values.")

    initial_soc = float(system_soc_raw[np.flatnonzero(np.isfinite(system_soc_raw))[0]])

    time_raw = pd.to_numeric(prepared_df["Time(s)"], errors="coerce").to_numpy(dtype=float)
    current_raw = pd.to_numeric(prepared_df["Current(A)"], errors="coerce").to_numpy(dtype=float)

    if time_raw.size == 0:
        raise ValueError("Prepared dataframe has no time samples.")

    effective_t_record = float(t_record_sec) if t_record_sec and t_record_sec > 0 else float(cfg.t_record_sec)
    if not (effective_t_record and effective_t_record > 0):
        effective_t_record = _infer_sampling_period(time_raw)

    window_minutes = cfg.t_win_min if cfg.t_win_min and cfg.t_win_min > 0 else 2.0

    time_avg = moving_avg_data(time_raw, t_record=effective_t_record, t_win=window_minutes)
    current_avg = moving_avg_data(current_raw, t_record=effective_t_record, t_win=window_minutes)

    n_points = len(trace.time_s)
    if n_points == 0:
        raise ValueError("dV/dQ trace is empty; cannot compute hybrid SOC.")

    if time_avg.size < n_points + 1:
        raise ValueError("Not enough averaged time samples to align with dV/dQ trace.")

    def _mid_series(series_avg: np.ndarray) -> np.ndarray:
        if series_avg.size >= n_points + 1:
            arr = series_avg[1 : n_points + 1]
        else:
            arr = np.full(n_points, np.nan, dtype=float)
            valid = max(0, min(series_avg.size - 1, n_points))
            if valid:
                arr[:valid] = series_avg[1 : valid + 1]
            if valid > 0 and valid < n_points:
                arr[valid:] = arr[valid - 1]
        return arr

    current_mid = _mid_series(current_avg)

    system_soc_aligned = np.full(n_points, np.nan, dtype=float)
    valid_mask = np.isfinite(time_raw) & np.isfinite(system_soc_raw)
    if np.any(valid_mask):
        time_valid = time_raw[valid_mask]
        soc_valid = system_soc_raw[valid_mask]
        order = np.argsort(time_valid)
        time_sorted = time_valid[order]
        soc_sorted = soc_valid[order]
        unique_time, unique_indices = np.unique(time_sorted, return_index=True)
        soc_unique = soc_sorted[unique_indices]
        if unique_time.size >= 2:
            system_soc_aligned = np.interp(
                trace.time_s[:n_points],
                unique_time,
                soc_unique,
                left=soc_unique[0],
                right=soc_unique[-1],
            )
        elif unique_time.size == 1:
            system_soc_aligned.fill(soc_unique[0])

    dt_seconds = np.zeros(n_points, dtype=float)
    diffs = np.diff(time_avg)
    if diffs.size > 0 and n_points > 1:
        count = min(diffs.size, n_points - 1)
        dt_seconds[1 : count + 1] = diffs[:count]
    dt_seconds[~np.isfinite(dt_seconds)] = 0.0
    dt_seconds = np.maximum(dt_seconds, 0.0)

    if q_rated_ah is None or q_rated_ah <= 0:
        cap_span = float(np.nanmax(trace.capacity_Ah) - np.nanmin(trace.capacity_Ah))
        q_rated_ah = cap_span if cap_span > 0 else 1.0

    soc_lookup = np.asarray(soc_lookup, dtype=float)
    if soc_lookup.size < n_points:
        soc_lookup = np.pad(soc_lookup, (0, n_points - soc_lookup.size), constant_values=np.nan)

    soc_coulomb = np.full(n_points, np.nan, dtype=float)
    soc_system_delta = np.full(n_points, np.nan, dtype=float)
    soc_hybrid = np.full(n_points, np.nan, dtype=float)
    active_flags = np.full(n_points, False, dtype=bool)
    trigger_flags = np.full(n_points, False, dtype=bool)
    mode_labels: List[str] = []

    if system_soc_aligned.size and np.isfinite(system_soc_aligned[0]):
        current_soc = float(system_soc_aligned[0])
    else:
        current_soc = float(initial_soc)
    prev_dvdq = np.nan
    window: deque = deque(maxlen=params.window_samples)
    dvdq_values = np.asarray(trace.dVdQ, dtype=float)
    activation_indices: List[int] = []
    last_system_soc = system_soc_aligned[0] if system_soc_aligned.size and np.isfinite(system_soc_aligned[0]) else np.nan
    lead_delta = pd.Timedelta(minutes=float(freeze_lead_minutes)) if freeze_windows else pd.Timedelta(0)
    normalized_windows: List[Tuple[pd.Timestamp, Optional[pd.Timestamp]]] = []
    if freeze_windows:
        for anchor, release in freeze_windows:
            anchor_ts = pd.to_datetime(anchor, errors="coerce")
            release_ts = pd.to_datetime(release, errors="coerce") if release is not None else None
            if anchor_ts is not None and not pd.isna(anchor_ts):
                normalized_windows.append((anchor_ts, release_ts))
    frozen_soc: Optional[float] = None

    for idx in range(n_points):
        prev_soc = current_soc
        dt_hours = float(dt_seconds[idx] / 3600.0) if idx < dt_seconds.size else 0.0
        cur_val = current_mid[idx] if idx < current_mid.size else np.nan
        if not np.isfinite(cur_val):
            cur_val = 0.0
        is_discharge = cur_val <= params.discharge_current_threshold
        delta_soc = cur_val * dt_hours / float(q_rated_ah) * 100.0 if dt_hours > 0 else 0.0
        coulomb_soc = _clip_soc(prev_soc + delta_soc, params)
        if is_discharge and coulomb_soc > prev_soc:
            # During discharge, prevent SOC from increasing due to noise.
            coulomb_soc = prev_soc
        soc_integrated = coulomb_soc

        sys_delta = np.nan
        sys_cur = system_soc_aligned[idx] if idx < system_soc_aligned.size else np.nan
        if np.isfinite(sys_cur):
            if np.isfinite(last_system_soc):
                sys_delta = sys_cur - last_system_soc if idx > 0 else 0.0
            else:
                sys_delta = 0.0
            last_system_soc = sys_cur

        ts_cur = None
        if trace.timestamp is not None and idx < len(trace.timestamp):
            ts_cur = pd.to_datetime(trace.timestamp[idx], errors="coerce")
        allow_freeze = False
        if ts_cur is not None and not pd.isna(ts_cur) and normalized_windows:
            for anchor_ts, release_ts in normalized_windows:
                if ts_cur >= anchor_ts - lead_delta and (release_ts is None or ts_cur < release_ts):
                    allow_freeze = True
                    break
        if frozen_soc is not None and (not allow_freeze):
            frozen_soc = None

        dvdq_val = dvdq_values[idx]
        if np.isfinite(dvdq_val):
            window.append(dvdq_val)
        else:
            window.clear()

        active = active_flags[idx - 1] if idx > 0 else False
        triggered = False
        deactivated_due_to_rise = False

        if active and np.isfinite(dvdq_val) and np.isfinite(prev_dvdq):
            if dvdq_val > prev_dvdq + params.rise_reset_tolerance:
                active = False
                window.clear()
                deactivated_due_to_rise = True

        if active and not is_discharge:
            active = False
            window.clear()

        if not active:
            if (
                len(window) == params.window_samples
                and np.isfinite(soc_lookup[idx])
                and soc_lookup[idx] <= params.soc_activation_threshold
                and _sustained_decrease(window, params.monotonic_max_increase, params.monotonic_min_drop)
                and is_discharge
            ):
                active = True
                triggered = True
                activation_indices.append(idx)

        if deactivated_due_to_rise:
            window.clear()
            frozen_soc = prev_soc if allow_freeze else None

        if frozen_soc is not None:
            soc_follow = _clip_soc(frozen_soc, params)
            fallback_mode = "frozen"
        elif np.isfinite(sys_delta):
            soc_follow = _clip_soc(prev_soc + sys_delta, params)
            soc_system_delta[idx] = soc_follow
            fallback_mode = "system"
        else:
            soc_follow = soc_integrated
            fallback_mode = "coulomb"

        use_dvdq = active and np.isfinite(soc_lookup[idx])
        hybrid_soc = soc_follow
        mode_label = fallback_mode

        if use_dvdq:
            target_soc = _clip_soc(soc_lookup[idx], params)
            if np.isfinite(target_soc):
                diff = target_soc - prev_soc
                drop_from_baseline = max(prev_soc - soc_follow, 0.0)

                if diff >= 0.0:
                    slowdown = max(0.0, min(1.0, 1.0 - params.dvdq_slowdown_gain))
                    adjusted_drop = drop_from_baseline * slowdown
                    hybrid_soc = prev_soc - adjusted_drop
                else:
                    diff_abs = abs(diff)
                    catch_up_extra = diff_abs * params.dvdq_catch_up_gain
                    adjusted_drop = drop_from_baseline + catch_up_extra
                    adjusted_drop = min(adjusted_drop, diff_abs)
                    hybrid_soc = prev_soc - adjusted_drop
                    if hybrid_soc < target_soc:
                        hybrid_soc = target_soc

                mode_label = "dvdq"
            else:
                use_dvdq = False

        if not use_dvdq and not np.isfinite(soc_lookup[idx]):
            active = False
            window.clear()

        if mode_label != "system":
            if is_discharge and hybrid_soc > prev_soc:
                hybrid_soc = prev_soc
            if is_discharge:
                hybrid_soc = min(prev_soc, hybrid_soc)
        hybrid_soc = _clip_soc(hybrid_soc, params)
        current_soc = hybrid_soc

        soc_coulomb[idx] = soc_integrated
        soc_hybrid[idx] = hybrid_soc
        mode_labels.append(mode_label)
        active_flags[idx] = active
        trigger_flags[idx] = triggered
        prev_dvdq = dvdq_val

    time_col = trace.time_s[:n_points]
    timestamp_col = trace.timestamp[:n_points] if trace.timestamp is not None else np.full(n_points, pd.NaT)

    result_df = pd.DataFrame(
        {
            "Time(s)": time_col,
            "Timestamp": timestamp_col,
            "SystemSOC_initial(%)": initial_soc,
            "SystemSOC_raw(%)": system_soc_aligned,
            "SOC_coulomb(%)": soc_coulomb,
            "SOC_system_delta(%)": soc_system_delta,
            "SOC_dvdq_lookup(%)": soc_lookup[:n_points],
            "SOC_hybrid(%)": soc_hybrid,
            "Hybrid_Mode": mode_labels,
            "dVdQ(V/Ah)": dvdq_values[:n_points],
            "Delta_t(s)": dt_seconds,
            "Current_avg(A)": current_mid[:n_points],
            "DVdQ_active": active_flags,
            "DVdQ_trigger": trigger_flags,
            "Discharge_condition": current_mid[:n_points] <= params.discharge_current_threshold,
        }
    )

    return result_df, activation_indices


def plot_hybrid_soc(
    result: HybridSOCResult,
    params: HybridSOCParams,
    out_path: Path,
    plot_mode: str = "overlay",
) -> None:
    df = result.data.copy()
    df = df.sort_values("Time(s)")
    time_hours = df["Time(s)"] / 3600.0

    if plot_mode not in {"overlay", "hybrid"}:
        raise ValueError(f"Unsupported plot_mode '{plot_mode}'. Use 'overlay' or 'hybrid'.")

    fig, ax_soc = plt.subplots(figsize=(9, 5))
    ax_soc.plot(time_hours, df["SOC_hybrid(%)"], color="#d62728", linewidth=1.2, label="Hybrid SOC")

    if plot_mode == "overlay":
        ax_soc.plot(time_hours, df["SOC_coulomb(%)"], color="#1f77b4", linestyle="--", label="Coulomb SOC")
        system_soc_col: Optional[str] = None
        system_soc_label = "System SOC"
        if "SystemSOC_raw(%)" in df.columns and df["SystemSOC_raw(%)"].notna().any():
            system_soc_col = "SystemSOC_raw(%)"
        elif "SystemSOC_avg(%)" in df.columns and df["SystemSOC_avg(%)"].notna().any():
            system_soc_col = "SystemSOC_avg(%)"
            system_soc_label = "System SOC (avg)"
        if system_soc_col is not None:
            ax_soc.plot(time_hours, df[system_soc_col], color="#7f7f7f", linestyle=":", label=system_soc_label)
        if df["SOC_dvdq_lookup(%)"].notna().any():
            ax_soc.plot(time_hours, df["SOC_dvdq_lookup(%)"], color="#ff7f0e", linestyle="-.", label="dV/dQ lookup")

    if df["DVdQ_active"].any():
        active_mask = df["DVdQ_active"].to_numpy(dtype=bool)
        ax_soc.fill_between(
            time_hours,
            params.soc_clip_min,
            df["SOC_hybrid(%)"],
            where=active_mask,
            color="#ffe5e0",
            alpha=0.35,
            label="dV/dQ active region",
        )

    if plot_mode == "overlay":
        ax_dvdq = ax_soc.twinx()
        ax_dvdq.plot(time_hours, df["dVdQ(V/Ah)"], color="#2ca02c", linewidth=0.9, alpha=0.65, label="dV/dQ")
        ax_dvdq.set_ylabel("dV/dQ (V/Ah)", color="#2ca02c")
        ax_dvdq.tick_params(axis="y", labelcolor="#2ca02c")

    ax_soc.set_xlabel("Time (h)")
    ax_soc.set_ylabel("SOC (%)")
    ax_soc.set_ylim(params.soc_clip_min, params.soc_clip_max)
    ax_soc.grid(alpha=0.3)

    if plot_mode == "overlay":
        lines_soc, labels_soc = ax_soc.get_legend_handles_labels()
        lines_dvdq, labels_dvdq = ax_dvdq.get_legend_handles_labels()
        ax_soc.legend(lines_soc + lines_dvdq, labels_soc + labels_dvdq, loc="upper right", fontsize=9)
    else:
        ax_soc.legend(loc="upper right", fontsize=9)

    ax_soc.set_title(f"Cell {result.cell_index} Hybrid SOC")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(out_path, dpi=180)
    plt.close(fig)


def process_cells_with_hybrid_soc(
    raw_source: Union[Path, str, pd.DataFrame],
    cell_indices: Sequence[int],
    step_type: str,
    base_cfg: DVdQConfig,
    lookup_curve: Tuple[np.ndarray, np.ndarray],
    params: HybridSOCParams,
    excel_path: Optional[Path],
    plots_dir: Optional[Path] = None,
    plot_mode: str = "overlay",
    hybrid_csv_path: Optional[Path] = None,
    voltage_scale: Optional[float] = None,
    freeze_windows: Optional[List[Tuple[pd.Timestamp, Optional[pd.Timestamp]]]] = None,
    freeze_lead_minutes: float = 5.0,
) -> Dict[int, HybridSOCResult]:
    params.validate()
    if isinstance(raw_source, (str, Path)):
        raw_path = Path(raw_source)
        if raw_path.is_dir():
            raw_df = build_pack_dataframe_from_logs(raw_path)
        else:
            raw_df = pd.read_csv(raw_path)
    elif isinstance(raw_source, pd.DataFrame):
        raw_df = raw_source.copy()
    else:
        raise TypeError("raw_source must be a path or a pandas DataFrame.")

    if not cell_indices:
        cell_indices = detect_available_cell_indices(raw_df)
        if not cell_indices:
            raise ValueError("No cell indices provided and none detected automatically.")

    results: Dict[int, HybridSOCResult] = {}
    meta_records: List[Dict[str, float]] = []
    wide_df: Optional[pd.DataFrame] = None

    for cell in cell_indices:
        prepared_df, inferred_t_record = prepare_cell_discharge_dataframe(
            raw_df,
            cell_index=cell,
            step_type=step_type,
            voltage_scale=voltage_scale,
            q_rated_hint=base_cfg.Q_rated_Ah if base_cfg.Q_rated_Ah > 0 else None,
        )

        if inferred_t_record and inferred_t_record > 0:
            t_record_sec = float(inferred_t_record)
        elif base_cfg.t_record_sec and base_cfg.t_record_sec > 0:
            t_record_sec = float(base_cfg.t_record_sec)
        else:
            t_record_sec = _infer_sampling_period(pd.to_numeric(prepared_df["Time(s)"], errors="coerce").to_numpy())

        cfg_cell = DVdQConfig(
            Q_rated_Ah=base_cfg.Q_rated_Ah,
            t_record_sec=t_record_sec,
            t_win_min=base_cfg.t_win_min,
            dVdQ_tolerance=base_cfg.dVdQ_tolerance,
        )
        trace = compute_dvdq_trace(prepared_df, cfg_cell)
        soc_lookup = interpolate_soc_from_lookup(trace.dVdQ, *lookup_curve)

        hybrid_df, activation_indices = compute_hybrid_soc_series(
            prepared_df,
            trace,
            soc_lookup,
            cfg_cell.Q_rated_Ah,
            t_record_sec,
            cfg_cell,
            params,
            freeze_windows=freeze_windows,
            freeze_lead_minutes=freeze_lead_minutes,
        )

        hybrid_df.insert(0, "Cell", cell)
        results[cell] = HybridSOCResult(
            cell_index=cell,
            data=hybrid_df,
            trace=trace,
            q_rated_ah=cfg_cell.Q_rated_Ah,
            t_record_sec=t_record_sec,
            activation_indices=activation_indices,
        )

        meta_records.append(
            {
                "Cell": cell,
                "Samples": len(hybrid_df),
                "Rated_Ah": cfg_cell.Q_rated_Ah,
                "t_record(s)": t_record_sec,
                "Window(min)": cfg_cell.t_win_min,
                "Activation_Count": len(activation_indices),
            }
        )

        df_for_wide = hybrid_df[["Time(s)", "SOC_hybrid(%)", "SOC_coulomb(%)", "SOC_dvdq_lookup(%)"]].copy()
        df_for_wide = df_for_wide.rename(
            columns={
                "SOC_hybrid(%)": f"SOC_hybrid_cell{cell}",
                "SOC_coulomb(%)": f"SOC_coulomb_cell{cell}",
                "SOC_dvdq_lookup(%)": f"SOC_dvdq_cell{cell}",
            }
        )
        if wide_df is None:
            wide_df = df_for_wide
        else:
            wide_df = pd.merge(wide_df, df_for_wide, on="Time(s)", how="outer")

        if plots_dir is not None:
            plots_dir.mkdir(parents=True, exist_ok=True)
            overlay_path = plots_dir / f"cell{cell:02d}_hybrid_soc.png"
            plot_hybrid_soc(results[cell], params, overlay_path, plot_mode=plot_mode)
            hybrid_only_path = plots_dir / f"cell{cell:02d}_hybrid_soc_only.png"
            if hybrid_only_path != overlay_path or plot_mode != "hybrid":
                plot_hybrid_soc(results[cell], params, hybrid_only_path, plot_mode="hybrid")

    if excel_path is not None:
        excel_path.parent.mkdir(parents=True, exist_ok=True)
        with pd.ExcelWriter(excel_path) as writer:
            for cell, result in results.items():
                sheet_name = f"Cell{cell:02d}"
                result.data.to_excel(writer, sheet_name=sheet_name, index=False)
            meta_df = pd.DataFrame(meta_records)
            meta_df.to_excel(writer, sheet_name="Meta", index=False)
            if wide_df is not None:
                wide_df.sort_values("Time(s)", inplace=True)
                wide_df.to_excel(writer, sheet_name="SOC_wide", index=False)

    if hybrid_csv_path is not None and wide_df is not None:
        hybrid_cols = ["Time(s)"]
        if "Timestamp" in wide_df.columns:
            hybrid_cols.append("Timestamp")
        hybrid_cols += [col for col in wide_df.columns if col.startswith("SOC_hybrid_cell")]
        hybrid_only_df = wide_df[hybrid_cols].copy()
        hybrid_only_df.sort_values("Time(s)", inplace=True)
        hybrid_csv_path.parent.mkdir(parents=True, exist_ok=True)
        hybrid_only_df.to_csv(hybrid_csv_path, index=False)

    return results


def _default_lookup_path() -> Optional[Path]:
    module_path = Path(__file__).resolve().parent
    candidate = module_path / "dVdQ_SOC_lookup.csv"
    return candidate if candidate.exists() else None


def export_legacy_dvdq_artifacts(
    raw_source: Union[Path, str, pd.DataFrame],
    cell_indices: Sequence[int],
    step_type: str,
    base_cfg: DVdQConfig,
    lookup_path: Optional[Path],
    result_dir: Path,
    base_name: str,
    voltage_scale: Optional[float],
    compare_sliding: bool = False,
    events: Optional[pd.DataFrame] = None,
) -> None:
    """
    Recreate the historical dV/dQ artifacts (Excel + PNGs) so downstream
    tooling still finds assets such as *.cells_dvdq.xlsx.
    """
    if not cell_indices:
        return

    dvdq_module.base_stem = base_name
    dvdq_module.output_parent = result_dir

    excel_path = result_dir / f"{base_name}.cells_dvdq.xlsx"
    plot_path = result_dir / f"{base_name}.cells_dvdq.png"
    sliding_stride = (
        base_cfg.t_record_sec
        if base_cfg.t_record_sec and base_cfg.t_record_sec > 0
        else dvdq_module.DEFAULT_SLIDING_STRIDE_SEC
    )

    event_times: Optional[dict] = None
    if isinstance(events, pd.DataFrame) and len(events):
        ev_tmp = events.copy()
        ev_tmp["time"] = pd.to_datetime(ev_tmp.get("time"), errors="coerce")
        mapping = ["charge_start", "charge_end", "discharge_start", "discharge_end"]
        event_times = {}
        for key in mapping:
            ts = ev_tmp[ev_tmp["event_type"] == key]["time"].dropna()
            if len(ts):
                event_times[key] = list(ts)

    dvdq_module.process_cells_to_excel_and_plot(
        raw_source=raw_source,
        cell_indices=cell_indices,
        step_type=step_type,
        base_cfg=base_cfg,
        excel_path=excel_path,
        plot_path=plot_path,
        lookup_path=lookup_path,
        voltage_scale=voltage_scale,
        compare_sliding=compare_sliding,
        sliding_stride_sec=sliding_stride,
        sliding_dq_source=dvdq_module.DEFAULT_SLIDING_DQ_SOURCE,
        event_times=event_times,
    )


def generate_html_report(base_name: str, result_dir: Path) -> Optional[Path]:
    """
    Emit a lightweight HTML report that links the legacy dV/dQ plots.
    """
    images: List[Tuple[str, Path, str]] = []
    cell_plot = result_dir / f"{base_name}.cell1.dvdq_time.png"
    overlay_plot = result_dir / f"{base_name}.cells_dvdq.png"

    if cell_plot.exists():
        images.append(
            (
                "Cell 1 dV/dQ vs Time",
                cell_plot,
                "Single-cell dV/dQ over time with SOC overlay.",
            )
        )
    if overlay_plot.exists():
        images.append(
            (
                "Pack dV/dQ Overlay",
                overlay_plot,
                "Multi-cell dV/dQ and SOC lookup overlay.",
            )
        )

    if not images:
        return None

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    html_path = result_dir / f"{base_name}_report.html"
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        f"<meta charset=\"utf-8\"><title>Hybrid SOC Report - {base_name}</title>",
        "<style>",
        "body{font-family:Arial, sans-serif;margin:20px;line-height:1.6;}",
        "h1{margin-bottom:6px;}",
        ".meta{color:#555;font-size:0.95em;}",
        ".panel{margin-top:18px;margin-bottom:30px;}",
        ".panel h2{margin-bottom:6px;}",
        ".panel p{margin-top:0;margin-bottom:10px;}",
        "img{max-width:100%;height:auto;border:1px solid #ddd;padding:4px;background:#fafafa;}",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>Hybrid SOC Report - {base_name}</h1>",
        f"<div class=\"meta\">Generated: {timestamp}</div>",
    ]

    for title, path, desc in images:
        parts.append('<div class="panel">')
        parts.append(f"<h2>{title}</h2>")
        parts.append(f"<p>{desc}</p>")
        parts.append(f"<img src=\"{path.name}\" alt=\"{title}\">")
        parts.append("</div>")

    parts.append("</body></html>")
    html_path.write_text("\n".join(parts), encoding="utf-8")
    return html_path


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Hybrid SOC estimator (coulomb + dV/dQ activation).")
    parser.add_argument("source", type=Path, help="Input CSV file or logs directory.")
    parser.add_argument("--step-type", type=str, default="Discharge", help="Step label to filter (default: Discharge).")
    parser.add_argument("--cell-list", type=str, default="auto", help="Cells to process, e.g., '1-5,12'. Use 'auto' to detect.")
    parser.add_argument("--lookup", type=Path, default=None, help="dV/dQ→SOC lookup CSV (defaults to module CSV if present).")
    parser.add_argument("--q-rated", type=float, default=133.0, help="Rated capacity in Ah (default: 133).")
    parser.add_argument("--t-record", type=float, default=None, help="Sampling period in seconds (auto if omitted).")
    parser.add_argument("--t-win", type=float, default=2.0, help="Smoothing window in minutes (default: 2).")
    parser.add_argument("--dvq-tol", type=float, default=0.0, help="Tolerance for monotonic decrease in dV/dQ.")
    parser.add_argument(
        "--soc-threshold",
        type=float,
        default=40.0,
        help="SOC threshold (%%) to enable dV/dQ usage.",
    )
    parser.add_argument("--window", type=int, default=5, help="Sliding window size for dV/dQ detection (default: 5).")
    parser.add_argument("--rise-reset", type=float, default=5e-4, help="dV/dQ rise tolerance to disable hybrid mode.")
    parser.add_argument("--max-increase", type=float, default=5e-4, help="Allowed increase inside the decreasing window.")
    parser.add_argument("--min-drop", type=float, default=0.002, help="Minimum total drop required inside the window.")
    parser.add_argument("--discharge-threshold", type=float, default=-5.0, help="Current threshold (A) that defines a discharge state (default: -5A).")
    parser.add_argument("--voltage-scale", type=float, default=None, help="Optional divisor applied to raw cell voltage.")
    parser.add_argument(
        "--output-excel",
        type=Path,
        default=None,
        help="Excel workbook path for per-cell tables (default result/<source>/<source>_hybrid_soc.xlsx).",
    )
    parser.add_argument("--plots-dir", type=Path, default=None, help="Directory for per-cell plots.")
    parser.add_argument("--no-plots", action="store_true", help="Skip generating plots.")
    parser.add_argument(
        "--hybrid-csv",
        type=Path,
        default=None,
        help="CSV path for hybrid SOC curves (default result/<source>/<source>_hybrid_soc.csv).",
    )
    parser.add_argument("--no-excel", action="store_true", help="Skip exporting the Excel workbook.")
    parser.add_argument("--no-hybrid-csv", action="store_true", help="Skip exporting the hybrid SOC CSV.")
    parser.add_argument(
        "--no-dvdq-artifacts",
        action="store_true",
        help="Skip generating legacy dV/dQ Excel/plot outputs (.cells_dvdq.*).",
    )
    parser.add_argument(
        "--plot-mode",
        type=str,
        default="overlay",
        choices=("overlay", "hybrid"),
        help="Plot style for the main figure (default 'overlay'). A hybrid-only image is always generated as well.",
    )
    args = parser.parse_args(argv)

    source_path = args.source
    base_name = source_path.stem if source_path.is_file() else source_path.name
    script_dir = Path(__file__).resolve().parent
    result_dir = script_dir / "result" / base_name
    result_dir.mkdir(parents=True, exist_ok=True)

    lookup_path = args.lookup or _default_lookup_path()
    if lookup_path is None:
        raise FileNotFoundError("Lookup CSV not provided and default lookup file not found.")
    if not lookup_path.exists():
        raise FileNotFoundError(f"Lookup CSV not found: {lookup_path}")

    if source_path.is_dir():
        raw_source_obj: Union[pd.DataFrame, Path] = build_pack_dataframe_from_logs(source_path)
    else:
        raw_source_obj = source_path

    if args.no_excel:
        excel_path = None
    elif args.output_excel:
        excel_path = args.output_excel
    else:
        excel_path = result_dir / f"{base_name}_hybrid_soc.xlsx"

    plots_dir = None
    if not args.no_plots:
        plots_dir = args.plots_dir or (result_dir / "hybrid_plots")

    if args.no_hybrid_csv:
        hybrid_csv_path = None
    elif args.hybrid_csv:
        hybrid_csv_path = args.hybrid_csv
    else:
        hybrid_csv_path = result_dir / f"{base_name}_hybrid_soc.csv"

    if args.cell_list.strip().lower() == "auto":
        cell_indices: List[int] = []
    else:
        cell_indices = parse_cell_indices(args.cell_list)

    base_cfg = DVdQConfig(
        Q_rated_Ah=float(args.q_rated) if args.q_rated else 0.0,
        t_record_sec=float(args.t_record) if args.t_record else 0.0,
        t_win_min=float(args.t_win),
        dVdQ_tolerance=float(args.dvq_tol),
    )
    params = HybridSOCParams(
        window_samples=int(args.window),
        soc_activation_threshold=float(args.soc_threshold),
        monotonic_max_increase=float(args.max_increase),
        monotonic_min_drop=float(args.min_drop),
        rise_reset_tolerance=float(args.rise_reset),
        discharge_current_threshold=float(args.discharge_threshold),
    )

    lookup_curve = load_soc_lookup_table(lookup_path)

    results = process_cells_with_hybrid_soc(
        raw_source=raw_source_obj,
        cell_indices=cell_indices,
        step_type=args.step_type,
        base_cfg=base_cfg,
        lookup_curve=lookup_curve,
        params=params,
        excel_path=excel_path,
        plots_dir=plots_dir,
        plot_mode=args.plot_mode,
        hybrid_csv_path=hybrid_csv_path,
        voltage_scale=args.voltage_scale,
    )

    if not args.no_dvdq_artifacts:
        processed_cells = sorted(results.keys())
        export_legacy_dvdq_artifacts(
            raw_source=raw_source_obj,
            cell_indices=processed_cells,
            step_type=args.step_type,
            base_cfg=base_cfg,
            lookup_path=lookup_path,
            result_dir=result_dir,
            base_name=base_name,
            voltage_scale=args.voltage_scale,
            compare_sliding=False,
        )
        report_path = generate_html_report(base_name, result_dir)
        if report_path:
            print(f"Saved HTML report to: {report_path}")
        else:
            print("HTML report not generated because expected plots were missing.")


if __name__ == "__main__":
    main()
