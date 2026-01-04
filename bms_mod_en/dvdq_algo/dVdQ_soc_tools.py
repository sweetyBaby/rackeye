# -*- coding: utf-8 -*-
"""
Tools for dV/dQ analysis from constant‑current (CC) discharge data.

Reconstructed from screenshots:
1) `moving_avg_data(...)` — time‑window moving average using a record interval (sec) and
   a window length (min).
2) Use of `moving_avg_data` to smooth SOC, Voltage and Capacity, then compute dV/dQ.
3) `search_dVdQ_decrease(...)` — scan a dV/dQ curve and keep the longest early
   monotonically‑decreasing segment (within a tolerance).
4) A minimal pipeline that demonstrates how the pieces fit together.

Notes
-----
* The code assumes a pandas DataFrame with at least two columns:
  - 'Voltage(V)': pack or cell voltage measured during discharge
  - 'Capacity(Ah)': cumulative discharged capacity (0 → Q_rated)
* SOC is computed as: SOC[%] = (1 - Capacity / Q_rated) * 100
  which decreases from ~100 → 0 during discharge.
* Sampling period `t_record` is the time between two raw points (seconds).
* Smoothing window `t_win` is given in minutes.

This file is meant to be a faithful and usable reconstruction rather than a 1:1
byte‑for‑byte copy of the original screenshots.
"""

from __future__ import annotations

import re
import numpy as np
import pandas as pd
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple, Sequence, Optional, List, Dict, Union

_CACHED_CJK_FONT: Optional[str] = None

DEFAULT_SLIDING_STRIDE_SEC: float = 0.1
DEFAULT_AVG_WINDOW_SEC: float = 120.0
DEFAULT_SLIDING_DQ_SOURCE: str = "auto"



def _ensure_cjk_font() -> Optional[str]:
    """
    Enable a font that can render Chinese characters so plot titles/labels don't show garbled squares.
    """
    global _CACHED_CJK_FONT
    if _CACHED_CJK_FONT is not None:
        return _CACHED_CJK_FONT or None
    try:
        from matplotlib import font_manager, rcParams
    except Exception:
        _CACHED_CJK_FONT = ""
        return None

    candidates = [
        "SimHei",
        "Noto Sans CJK SC",
        "Microsoft YaHei",
        "PingFang SC",
        "Heiti SC",
        "Arial Unicode MS",
        "Sarasa UI SC",
    ]
    for name in candidates:
        try:
            font_path = font_manager.findfont(name, fallback_to_default=False)
        except Exception:
            continue
        if font_path and Path(font_path).exists():
            rcParams["font.sans-serif"] = [name] + rcParams.get("font.sans-serif", [])
            rcParams["axes.unicode_minus"] = False
            _CACHED_CJK_FONT = name
            return name
    _CACHED_CJK_FONT = ""
    return None


def _normalize_event_times(event_times: Optional[Dict[str, Sequence[object]]]) -> Dict[str, List[pd.Timestamp]]:
    """Convert raw event dict to datetime list per type, dropping invalids."""
    if not event_times:
        return {}
    out: Dict[str, List[pd.Timestamp]] = {}
    for key, values in event_times.items():
        times: List[pd.Timestamp] = []
        for v in values:
            try:
                ts = pd.to_datetime(v, errors="coerce")
            except Exception:
                ts = pd.NaT
            if ts is not None and not pd.isna(ts):
                times.append(ts)
        if times:
            out[key] = times
    return out


def _convert_events_for_axis(
    events_dt: Dict[str, List[pd.Timestamp]],
    use_timestamp: bool,
    ts_reference: Optional[Sequence[object]] = None,
) -> Dict[str, List[object]]:
    """
    Convert datetime events to x-axis coordinates (datetime or elapsed hours).
    If timestamps are absent, returns empty dict.
    """
    if not events_dt:
        return {}
    if use_timestamp:
        return events_dt
    if ts_reference is None:
        return {}
    try:
        ref_start = pd.to_datetime(ts_reference[0], errors="coerce")
    except Exception:
        ref_start = pd.NaT
    if ref_start is None or pd.isna(ref_start):
        return {}
    out: Dict[str, List[object]] = {}
    for key, vals in events_dt.items():
        xs: List[float] = []
        for ts in vals:
            try:
                xs.append((ts - ref_start).total_seconds() / 3600.0)
            except Exception:
                continue
        if xs:
            out[key] = xs
    return out


def moving_avg_data(raw_X: Sequence[float], t_record: float = 10.0, t_win: float = 5.0) -> np.ndarray:
    """
    Compute a simple time-window moving average using explicit time parameters.

    Parameters
    ----------
    raw_X : array-like
        The raw signal sampled every `t_record` seconds.
    t_record : float, default 10
        Time between two data points in `raw_X`, in *seconds*.
    t_win : float, default 5
        Time window over which to average, in *minutes*.

    Returns
    -------
    np.ndarray
        The window-averaged signal. Each output sample corresponds to a
        contiguous block in the input sequence.
    """
    raw_X = np.asarray(raw_X, dtype=float)
    n_points = len(raw_X)
    if n_points == 0:
        return np.array([], dtype=float)

    # number of raw points per window
    n_interval = int(max(1, round((t_win * 60.0) / float(t_record))))

    # indices that partition the array into windows
    index_points = [int(i) for i in np.arange(0, n_points, n_interval)]
    if index_points[-1] < n_points - 1:
        index_points.append(n_points - 1)

    X_avg = []
    for j in range(len(index_points) - 1):
        a, b = index_points[j], index_points[j + 1]
        # include b in the slice by +1
        X_avg.append(np.mean(raw_X[a : b + 1]))

    return np.asarray(X_avg, dtype=float)


def _sliding_window_mean(raw_X: Sequence[float], window: int) -> np.ndarray:
    """Compute a sliding (overlapping) mean with a stride of one sample."""
    if window <= 0:
        raise ValueError("window must be positive for sliding_window_mean.")
    arr = np.asarray(raw_X, dtype=float)
    n = arr.size
    if n < window:
        return np.array([], dtype=float)
    cumsum = np.concatenate(([0.0], np.cumsum(arr)))
    window_len = float(window)
    return (cumsum[window:] - cumsum[:-window]) / window_len


def _resolve_sampling_period(time_s: np.ndarray, cfg: DVdQConfig) -> float:
    """Resolve the effective sampling period in seconds."""
    t_record = float(cfg.t_record_sec)
    if not np.isfinite(t_record) or t_record <= 0:
        diffs = np.diff(time_s)
        diffs = diffs[np.isfinite(diffs) & (diffs > 0)]
        if diffs.size:
            t_record = float(np.median(diffs))
        else:
            t_record = 1.0
    return t_record


@dataclass
class DVdQConfig:
    Q_rated_Ah: float = 100.0     # rated capacity in Ah (e.g., 100)
    t_record_sec: float = 10.0    # time between two raw samples (seconds)
    t_win_min: float = 2.0        # window length for averaging (minutes)
    dVdQ_tolerance: float = 0.0   # tolerance for monotonic-decrease check (volts per Ah)


@dataclass
class DVdQTrace:
    """
    Container for a smoothed dV/dQ trace.
    """
    time_s: np.ndarray
    timestamp: Optional[np.ndarray]
    capacity_Ah: np.ndarray
    soc_pct: np.ndarray
    dVdQ: np.ndarray
    voltage_avg: np.ndarray
    soc_lookup_pct: Optional[np.ndarray] = None
    delta_v: Optional[np.ndarray] = None
    delta_q: Optional[np.ndarray] = None


def _read_and_concatenate_logs(log_dir: Path) -> pd.DataFrame:
    """
    Read every CSV file in a directory and concatenate them chronologically.
    """
    if not log_dir.is_dir():
        raise FileNotFoundError(f"Log directory not found: {log_dir}")

    csv_files = sorted(log_dir.glob("*.csv"))
    if not csv_files:
        raise FileNotFoundError(f"No CSV files found in {log_dir}")

    frames: List[pd.DataFrame] = []
    for csv_path in csv_files:
        df = pd.read_csv(csv_path, index_col=False)
        if "Time" not in df.columns:
            raise KeyError(f"Expected a 'Time' column in {csv_path}")
        df["Time"] = pd.to_datetime(df["Time"])

        object_cols = [col for col in df.select_dtypes(include="object").columns if col != "Time"]
        for col in object_cols:
            series = df[col].astype(str)
            if series.str.contains(";", regex=False).any():
                normalized = series.str.replace(";", ".", regex=False).str.replace(",", ".", regex=False)
                df[col] = pd.to_numeric(normalized, errors="coerce")

        frames.append(df)

    concatenated = pd.concat(frames, ignore_index=True)
    concatenated.sort_values("Time", inplace=True)
    concatenated.reset_index(drop=True, inplace=True)
    return concatenated


def _compute_elapsed_seconds(time_series: pd.Series) -> np.ndarray:
    """
    Turn a datetime series into a strictly increasing elapsed-seconds vector.

    When multiple samples share the exact same timestamp (common with 2 Hz logs
    that only record seconds), this injects evenly spaced offsets so that time
    remains strictly increasing and the overall duration is preserved.
    """
    if time_series.empty:
        return np.array([], dtype=float)

    time_series = time_series.sort_values().reset_index(drop=True)
    base_seconds = (time_series - time_series.iloc[0]).dt.total_seconds().to_numpy(dtype=float)

    unique_seconds = np.unique(base_seconds)
    diffs = np.diff(unique_seconds)
    positive_diffs = diffs[diffs > 0]
    base_resolution = float(np.median(positive_diffs)) if positive_diffs.size else 1.0
    if not np.isfinite(base_resolution) or base_resolution <= 0.0:
        base_resolution = 1.0

    group = time_series.groupby(time_series)
    sample_index = group.cumcount().to_numpy(dtype=float)
    group_sizes = group.transform("size").to_numpy(dtype=float)
    group_sizes[group_sizes <= 0.0] = 1.0

    offset = sample_index / group_sizes * base_resolution
    elapsed_seconds = base_seconds + offset
    return elapsed_seconds


def build_pack_dataframe_from_logs(
    logs_root: Path,
    tolerance_seconds: float = 1.0,
    require_contactors_closed: bool = True,
) -> pd.DataFrame:
    """
    Assemble auxiliary and cell-voltage log files into a pack dataframe compatible
    with :func:`prepare_cell_discharge_dataframe`.
    """
    aux_dir = logs_root / "AuxDataLogs"
    cell_dir = logs_root / "CellVoltageLogs"

    aux_df = _read_and_concatenate_logs(aux_dir)
    cell_df = _read_and_concatenate_logs(cell_dir)

    voltage_columns = [col for col in cell_df.columns if re.fullmatch(r"V\d+", str(col))]
    voltage_columns = [col for col in voltage_columns if (cell_df[col] != 0).any()]

    if not voltage_columns:
        raise ValueError(f"No valid cell voltage columns found under {cell_dir}.")

    cell_df = cell_df[["Time"] + voltage_columns]

    merged = pd.merge_asof(
        aux_df,
        cell_df,
        on="Time",
        direction="nearest",
        tolerance=pd.Timedelta(seconds=float(tolerance_seconds)),
    )

    merged = merged.dropna(subset=voltage_columns, how="all")

    if "SystemSOC" in merged.columns:
        merged["SystemSOC"] = pd.to_numeric(merged["SystemSOC"], errors="coerce")

    if require_contactors_closed and {"LoContactor", "HiContactor"}.issubset(merged.columns):
        merged = merged[(merged["LoContactor"]) & (merged["HiContactor"])]

    merged = merged.dropna(subset=["PackCurrent (A)"])
    merged.sort_values("Time", inplace=True)
    merged.reset_index(drop=True, inplace=True)

    if merged.empty:
        raise ValueError("No samples remain after aligning auxiliary and cell-voltage logs.")

    elapsed_seconds = _compute_elapsed_seconds(merged["Time"])
    merged["Total_Time (h)"] = elapsed_seconds / 3600.0
    merged["Step_Type"] = "Discharge"
    merged["Timestamp"] = merged["Time"]

    for col in voltage_columns:
        series = merged[col].astype(float)
        series = series.replace(0.0, np.nan)
        # Logs provide millivolts and now need an extra /1000 factor per requirements.
        merged[col] = series / 1_000_000.0

    desired_columns = ["Timestamp", "Step_Type", "PackCurrent (A)", "Total_Time (h)"] + voltage_columns
    if "ShuntCurrent (A)" in merged.columns:
        desired_columns.insert(3, "ShuntCurrent (A)")
    if "SystemSOC" in merged.columns:
        desired_columns.append("SystemSOC")
    pack_df = merged[desired_columns].copy()
    pack_df = pack_df.dropna(subset=["PackCurrent (A)"])
    pack_df = pack_df.reset_index(drop=True)

    return pack_df


def compute_soc_from_capacity(capacity_Ah: Sequence[float], Q_rated_Ah: float) -> np.ndarray:
    """
    SOC[%] = (1 - Q / Q_rated) * 100. Assumes `capacity_Ah` increases during discharge.
    """
    Q = np.asarray(capacity_Ah, dtype=float)
    return (1.0 - Q / float(Q_rated_Ah)) * 100.0


def _extract_trace_inputs(
    dchg_df: pd.DataFrame,
    cfg: DVdQConfig,
) -> Tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    Optional[np.ndarray],
    Optional[pd.Series],
    Optional[np.ndarray],
]:
    """Return time-aligned core series sorted by time for downstream dV/dQ computation."""
    if 'Voltage(V)' not in dchg_df.columns or 'Capacity(Ah)' not in dchg_df.columns:
        raise KeyError("Input dataframe must have columns: 'Voltage(V)' and 'Capacity(Ah)'.")

    V = dchg_df['Voltage(V)'].to_numpy(dtype=float)
    Q = dchg_df['Capacity(Ah)'].to_numpy(dtype=float)

    if len(V) != len(Q):
        raise ValueError("Voltage and capacity series must have the same length.")
    if len(V) < 2:
        raise ValueError("Need at least two samples to compute dV/dQ.")

    system_soc_raw: Optional[np.ndarray] = None
    if 'SystemSOC(%)' in dchg_df.columns:
        system_soc_raw = dchg_df['SystemSOC(%)'].to_numpy(dtype=float)

    timestamp_series: Optional[pd.Series] = None
    if 'Timestamp' in dchg_df.columns:
        timestamp_series = pd.to_datetime(dchg_df['Timestamp'])

    current_raw: Optional[np.ndarray] = None
    if 'Current(A)' in dchg_df.columns:
        current_raw = dchg_df['Current(A)'].to_numpy(dtype=float)

    if 'Time(s)' in dchg_df.columns:
        T = dchg_df['Time(s)'].to_numpy(dtype=float)
    elif 'Total_Time (h)' in dchg_df.columns:
        time_h = dchg_df['Total_Time (h)'].to_numpy(dtype=float)
        T = (time_h - time_h[0]) * 3600.0
    else:
        T = np.arange(len(V), dtype=float) * float(cfg.t_record_sec)

    order = np.argsort(T)
    if not np.all(order == np.arange(len(order))):
        V = V[order]
        Q = Q[order]
        T = T[order]
        if system_soc_raw is not None:
            system_soc_raw = system_soc_raw[order]
        if timestamp_series is not None:
            timestamp_series = timestamp_series.iloc[order].reset_index(drop=True)
        if current_raw is not None:
            current_raw = current_raw[order]

    return V, Q, T, system_soc_raw, timestamp_series, current_raw


def compute_dvdq_trace(
    dchg_df: pd.DataFrame,
    cfg: DVdQConfig = DVdQConfig(),
) -> DVdQTrace:
    """
    Smooth voltage, capacity and optionally time, then compute dV/dQ using non-overlapping windows.

    Parameters
    ----------
    dchg_df : pd.DataFrame
        DataFrame with columns 'Voltage(V)' and 'Capacity(Ah)' measured during CC discharge.
        Optionally includes 'Time(s)' giving the elapsed time in seconds.
    cfg : DVdQConfig
        Configuration with rated capacity, sampling period and smoothing window.

    Returns
    -------
    DVdQTrace
        Smoothed trace with aligned time, capacity, SOC and dV/dQ arrays.
    """
    V, Q, T, system_soc_raw, timestamp_series, _ = _extract_trace_inputs(dchg_df, cfg)
    # Moving averages using the time-aware helper
    V_avg = moving_avg_data(V, t_record=cfg.t_record_sec, t_win=cfg.t_win_min)
    Q_avg = moving_avg_data(Q, t_record=cfg.t_record_sec, t_win=cfg.t_win_min)
    T_avg = moving_avg_data(T, t_record=cfg.t_record_sec, t_win=cfg.t_win_min)
    Q_rated = float(cfg.Q_rated_Ah) if cfg.Q_rated_Ah > 0 else float(np.nanmax(Q_avg) or 1.0)
    if system_soc_raw is not None:
        SOC_avg = moving_avg_data(system_soc_raw, t_record=cfg.t_record_sec, t_win=cfg.t_win_min)
    else:
        SOC_avg = compute_soc_from_capacity(Q_avg, Q_rated)

    # Derivatives on averaged signals
    dV = np.diff(V_avg)
    dQ = np.diff(Q_avg)

    # Avoid division-by-zero; mask tiny dQ
    eps = max(np.finfo(float).eps * 10, 1e-8)
    mask = np.abs(dQ) > eps

    y_dVdQ = np.empty_like(dQ)
    y_dVdQ[:] = np.nan
    if np.any(mask):
        y_dVdQ[mask] = dV[mask] / dQ[mask]
    else:
        raise ValueError("All ΔQ are ~0 after smoothing; cannot compute dV/dQ. Check data and window size.")

    # Align outputs (length N-1)
    time_mid = T_avg[1:]
    capacity_mid = Q_avg[1:]
    soc_mid = SOC_avg[1:]
    voltage_mid = V_avg[1:]

    n = min(len(y_dVdQ), len(time_mid), len(capacity_mid), len(soc_mid), len(voltage_mid))
    if n == 0:
        raise ValueError("Not enough smoothed samples to align dV/dQ outputs.")

    delta_v = dV[:n] if len(dV) >= n else np.full(n, np.nan)
    delta_q = dQ[:n] if len(dQ) >= n else np.full(n, np.nan)

    timestamp_array: Optional[np.ndarray] = None
    if timestamp_series is not None and len(time_mid) >= n:
        origin = timestamp_series.iloc[0]
        if pd.notna(origin):
            abs_times = origin + pd.to_timedelta(time_mid[:n], unit="s")
            timestamp_array = abs_times.to_numpy(dtype='datetime64[ns]')

    return DVdQTrace(
        time_s=time_mid[:n],
        timestamp=timestamp_array,
        capacity_Ah=capacity_mid[:n],
        soc_pct=soc_mid[:n],
        dVdQ=y_dVdQ[:n],
        voltage_avg=voltage_mid[:n],
        delta_v=delta_v,
        delta_q=delta_q,
    )


def compute_dvdq_trace_sliding(
    dchg_df: pd.DataFrame,
    cfg: DVdQConfig = DVdQConfig(),
    stride_sec: Optional[float] = None,
    dq_source: str = "auto",
) -> DVdQTrace:
    """
    Compute a higher-frequency dV/dQ trace using overlapping windows.

    The smoothing window length remains ``cfg.t_win_min``. Consecutive output
    points compare two adjacent windows separated by exactly one window length,
    but the window start advances by one sample (or by ``stride_sec`` if
    provided). ``dq_source`` controls how the ΔQ term is derived:

    * ``"auto"`` (default) — use coulomb-counted current when available, else
      fall back to capacity differences.
    * ``"current"`` — force use of the measured current for ΔQ (error if
      current is missing).
    * ``"capacity"`` — always use the smoothed capacity series.
    """

    V, Q, T, system_soc_raw, timestamp_series, current_raw = _extract_trace_inputs(dchg_df, cfg)

    dq_source_normalized = dq_source.strip().lower() if isinstance(dq_source, str) else "auto"
    valid_sources = {"auto", "current", "capacity"}
    if dq_source_normalized not in valid_sources:
        raise ValueError(f"Invalid dq_source '{dq_source}'; expected one of {sorted(valid_sources)}.")

    t_record = _resolve_sampling_period(T, cfg)
    if not np.isfinite(t_record) or t_record <= 0:
        raise ValueError("Unable to infer a positive sampling period from data or configuration.")

    window_samples = int(max(1, round((cfg.t_win_min * 60.0) / t_record)))
    if 2 * window_samples > len(V):
        raise ValueError("Not enough samples to compute sliding-window dV/dQ.")

    if stride_sec is None:
        stride_samples = 1
    else:
        stride_samples = int(max(1, round(float(stride_sec) / t_record)))

    if stride_samples >= window_samples and dq_source_normalized != "current":
        return compute_dvdq_trace(dchg_df, cfg)

    V_avg = _sliding_window_mean(V, window_samples)
    Q_avg = _sliding_window_mean(Q, window_samples)
    T_avg = _sliding_window_mean(T, window_samples)

    if V_avg.size < window_samples + stride_samples:
        raise ValueError("Sliding averages are too short relative to window/stride configuration.")

    if system_soc_raw is not None:
        SOC_avg = _sliding_window_mean(system_soc_raw, window_samples)
    else:
        Q_rated = float(cfg.Q_rated_Ah) if cfg.Q_rated_Ah > 0 else float(np.nanmax(Q_avg) or 1.0)
        SOC_avg = compute_soc_from_capacity(Q_avg, Q_rated)

    step_indices = np.arange(0, V_avg.size - window_samples, stride_samples, dtype=int)
    valid_mask = step_indices + window_samples < V_avg.size
    step_indices = step_indices[valid_mask]
    if step_indices.size == 0:
        raise ValueError("No valid sliding windows remain after applying stride.")

    later_idx = step_indices + window_samples

    delta_v = V_avg[later_idx] - V_avg[step_indices]

    use_current = dq_source_normalized == "current" or (
        dq_source_normalized == "auto" and current_raw is not None
    )
    if dq_source_normalized == "current" and current_raw is None:
        raise ValueError("Current-based ΔQ requested but 'Current(A)' column is missing.")

    if use_current and current_raw is not None:
        current = np.asarray(current_raw, dtype=float)
        dt = np.diff(T, prepend=T[0])
        if dt.size > 1:
            positive = dt[1:][dt[1:] > 0]
            default_dt = float(np.median(positive)) if positive.size else float(t_record)
        else:
            default_dt = float(t_record)
        dt[0] = default_dt
        dt = np.where(dt <= 0, default_dt, dt)
        dq_samples = -current * dt / 3600.0
        cumulative = np.concatenate(([0.0], np.cumsum(dq_samples)))
        # window_sum has length len(V) - window_samples + 1
        window_sum = cumulative[window_samples:] - cumulative[:-window_samples]
        q_window_avg = cumulative[:-window_samples] + 0.5 * window_sum
        delta_q = q_window_avg[later_idx] - q_window_avg[step_indices]
    else:
        delta_q = Q_avg[later_idx] - Q_avg[step_indices]

    eps = max(np.finfo(float).eps * 10, 1e-8)
    mask = np.abs(delta_q) > eps
    y_dVdQ = np.empty_like(delta_q)
    y_dVdQ[:] = np.nan
    if np.any(mask):
        y_dVdQ[mask] = delta_v[mask] / delta_q[mask]
    else:
        raise ValueError("All ΔQ are ~0 after sliding smoothing; cannot compute dV/dQ.")

    time_mid = T_avg[later_idx]
    capacity_mid = Q_avg[later_idx]
    soc_mid = SOC_avg[later_idx]
    voltage_mid = V_avg[later_idx]

    timestamp_array: Optional[np.ndarray] = None
    if timestamp_series is not None and len(time_mid):
        origin = timestamp_series.iloc[0]
        if pd.notna(origin):
            abs_times = origin + pd.to_timedelta(time_mid, unit="s")
            timestamp_array = abs_times.to_numpy(dtype='datetime64[ns]')

    return DVdQTrace(
        time_s=time_mid,
        timestamp=timestamp_array,
        capacity_Ah=capacity_mid,
        soc_pct=soc_mid,
        dVdQ=y_dVdQ,
        voltage_avg=voltage_mid,
        delta_v=delta_v,
        delta_q=delta_q,
    )


def compute_dVdQ_from_discharge(
    dchg_df: pd.DataFrame,
    cfg: DVdQConfig = DVdQConfig(),
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Backwards-compatible wrapper returning SOC and dV/dQ arrays.
    """
    trace = compute_dvdq_trace(dchg_df, cfg)
    return trace.soc_pct, trace.dVdQ, trace.voltage_avg


def prepare_cell_discharge_dataframe(
    raw_df: pd.DataFrame,
    cell_index: int = 1,
    step_type: str = "discharge",
    voltage_scale: Optional[float] = None,
    q_rated_hint: Optional[float] = None,
) -> Tuple[pd.DataFrame, float]:
    """
    Reduce a full pack dataset to a single-cell discharge dataframe ready for dV/dQ.

    Parameters
    ----------
    raw_df : pd.DataFrame
        Original dataset containing at least the columns 'Step_Type', 'PackCurrent (A)',
        'Total_Time (h)', and cell voltages in columns V1, V2, ...
    cell_index : int, default 1
        Which cell column to extract (1-based index, e.g., 1 -> 'V1').
    step_type : str, default 'discharge'
        Name (case-insensitive) of the step to filter (e.g., 'Discharge').
    voltage_scale : float, optional
        If provided, divide the raw cell voltage by this factor. If omitted, values above 100
        are assumed to be in millivolts and divided by 1000.
    q_rated_hint : float, optional
        When `SystemSOC` is present in the dataframe, use this value (in Ah) as the total capacity
        to convert SOC readings into discharged capacity. Defaults to 133 Ah if not provided.

    Returns
    -------
    prepared_df : pd.DataFrame
        DataFrame with columns 'Time(s)', 'Voltage(V)', 'Capacity(Ah)', 'Current(A)'.
        If `SystemSOC` is present in the source data, the dataframe also includes 'SystemSOC(%)'.
    t_record_sec : float
        Median sampling interval inferred from the time column (seconds).
    """
    if cell_index < 1:
        raise ValueError("cell_index must be >= 1.")

    cell_col = f"V{cell_index}"
    available_current_cols = [col for col in ("ShuntCurrent (A)", "PackCurrent (A)") if col in raw_df.columns]
    if not available_current_cols:
        raise KeyError("Missing current measurement columns: expected 'ShuntCurrent (A)' or 'PackCurrent (A)'.")

    # Prefer the first candidate that actually carries data; fall back instead of accepting an all-NaN column.
    current_source_col: Optional[str] = None
    for cand in available_current_cols:
        col_data = pd.to_numeric(raw_df[cand], errors="coerce")
        if col_data.notna().any():
            current_source_col = cand
            break
    if current_source_col is None:
        raise ValueError("Current measurement columns are present but contain no valid samples.")

    required_cols = {'Step_Type', 'Total_Time (h)', cell_col, current_source_col}
    missing = [col for col in required_cols if col not in raw_df.columns]
    if missing:
        raise KeyError(f"Missing required columns: {missing}")

    step_normalized = raw_df['Step_Type'].astype(str).str.strip().str.lower()
    mask = step_normalized == step_type.strip().lower()
    cols_extract = ['Total_Time (h)', current_source_col, cell_col]
    if 'Timestamp' in raw_df.columns:
        cols_extract.append('Timestamp')
    if 'SystemSOC' in raw_df.columns:
        cols_extract.append('SystemSOC')
    discharge_df = raw_df.loc[mask, cols_extract].copy()
    if discharge_df.empty:
        raise ValueError(f"No rows found for step_type='{step_type}'.")

    essential_cols = ['Total_Time (h)', current_source_col, cell_col]
    for col in essential_cols:
        series = discharge_df[col]
        if col == 'Total_Time (h)':
            discharge_df[col] = pd.to_numeric(series, errors="coerce")
        else:
            normalized = (
                series.astype(str)
                .str.replace(";", ".", regex=False)
                .str.replace(",", ".", regex=False)
            )
            discharge_df[col] = pd.to_numeric(normalized, errors="coerce")

    discharge_df = discharge_df.dropna(subset=essential_cols)
    discharge_df = discharge_df.sort_values('Total_Time (h)')
    discharge_df.reset_index(drop=True, inplace=True)

    time_h = discharge_df['Total_Time (h)'].to_numpy(dtype=float)
    timestamp_series: Optional[pd.Series] = None
    if 'Timestamp' in discharge_df.columns:
        timestamp_series = pd.to_datetime(discharge_df['Timestamp'])
    current_a = discharge_df[current_source_col].to_numpy(dtype=float)
    voltage_raw = discharge_df[cell_col].to_numpy(dtype=float)

    if len(time_h) < 2:
        raise ValueError("Not enough discharge samples to build a trace.")

    time_s = (time_h - time_h[0]) * 3600.0
    delta_h = np.diff(time_h, prepend=time_h[0])
    delta_h[0] = 0.0
    delta_h = np.clip(delta_h, 0.0, None)
    capacity_Ah = np.cumsum(-current_a * delta_h)

    system_soc: Optional[np.ndarray] = None
    if 'SystemSOC' in discharge_df.columns:
        soc_series = pd.to_numeric(discharge_df['SystemSOC'], errors="coerce")
        if soc_series.notna().any():
            soc_series = soc_series.ffill().bfill()
            system_soc = soc_series.to_numpy(dtype=float)
            q_rated_soc = float(q_rated_hint) if q_rated_hint is not None and q_rated_hint > 0 else 133.0
            soc_frac = system_soc / 100.0
            delta_soc = np.diff(soc_frac, prepend=soc_frac[0])
            capacity_Ah = np.cumsum(-delta_soc * q_rated_soc)

    if voltage_scale is None:
        vmax = np.nanmax(np.abs(voltage_raw))
        scale = 1000.0 if vmax > 100.0 else 1.0
    else:
        scale = float(voltage_scale)
    # 维持原始缩放（mV→V）后再放大 1000 倍，匹配最新 RackEye 口径
    voltage_v = (voltage_raw / scale) * 1000.0

    data_dict = {
        'Time(s)': time_s,
        'Voltage(V)': voltage_v,
        'Capacity(Ah)': capacity_Ah,
        'Current(A)': current_a,
    }
    if timestamp_series is not None:
        data_dict['Timestamp'] = timestamp_series.to_numpy(dtype='datetime64[ns]')
    if system_soc is not None:
        data_dict['SystemSOC(%)'] = system_soc

    prepared_df = pd.DataFrame(data_dict)

    dt_candidates = np.diff(time_s)
    t_record_sec = float(np.median(dt_candidates)) if len(dt_candidates) else float(0.0)

    return prepared_df, t_record_sec


def load_soc_lookup_table(csv_path: Path) -> Tuple[np.ndarray, np.ndarray]:
    """
    Load a dV/dQ→SOC lookup table from CSV.
    """
    df = pd.read_csv(csv_path)
    if df.empty:
        raise ValueError(f"Lookup table {csv_path} is empty.")

    def _norm(label: str) -> str:
        return "".join(ch for ch in label.lower() if ch.isalnum())

    col_map = {_norm(col): col for col in df.columns}

    dvdq_col = col_map.get("dvdq")
    if dvdq_col is None:
        raise KeyError("Lookup table must contain a 'dVdQ' column.")

    soc_col = None
    for candidate in ("remainingsoc", "soc", "socpct", "socpercent", "remainingpercentage", "socremainder"):
        if candidate in col_map:
            soc_col = col_map[candidate]
            break
    if soc_col is None:
        raise KeyError("Lookup table must contain a SOC column (e.g., 'remaining SOC').")

    lookup_df = (
        df[[dvdq_col, soc_col]]
        .dropna()
        .rename(columns={dvdq_col: "dVdQ", soc_col: "SOC"})
    )
    if lookup_df.empty:
        raise ValueError("Lookup table has no valid entries after dropping NaNs.")

    lookup_df = (
        lookup_df.groupby("dVdQ", as_index=False)["SOC"]
        .mean()
        .sort_values("dVdQ")
        .reset_index(drop=True)
    )

    dvdq_vals = lookup_df["dVdQ"].to_numpy(dtype=float)
    soc_vals = lookup_df["SOC"].to_numpy(dtype=float)

    return dvdq_vals, soc_vals


def interpolate_soc_from_lookup(
    dvdq_values: np.ndarray,
    lookup_dvdq: np.ndarray,
    lookup_soc: np.ndarray,
) -> np.ndarray:
    """
    Interpolate SOC from the lookup table for the provided dV/dQ samples.
    """
    if lookup_dvdq.ndim != 1 or lookup_soc.ndim != 1:
        raise ValueError("Lookup arrays must be one-dimensional.")
    if lookup_dvdq.size != lookup_soc.size:
        raise ValueError("Lookup arrays must have the same length.")
    if lookup_dvdq.size < 2:
        raise ValueError("Lookup table must contain at least two points for interpolation.")

    dvdq_values = np.asarray(dvdq_values, dtype=float)
    soc_interp = np.full_like(dvdq_values, np.nan, dtype=float)
    mask = np.isfinite(dvdq_values)
    if np.any(mask):
        soc_interp[mask] = np.interp(
            dvdq_values[mask],
            lookup_dvdq,
            lookup_soc,
            left=lookup_soc[0],
            right=lookup_soc[-1],
        )
    return soc_interp


def parse_cell_indices(spec: str) -> List[int]:
    """
    Parse cell index specifications like '1-4,7,10' into a sorted list of ints.
    """
    if spec is None:
        raise ValueError("Cell list specification cannot be None.")
    tokens = re.split(r"[,\s]+", spec.strip())
    indices: set[int] = set()
    for token in tokens:
        if not token:
            continue
        if "-" in token:
            try:
                start_str, end_str = token.split("-", 1)
                start = int(start_str)
                end = int(end_str)
            except ValueError as exc:
                raise ValueError(f"Invalid range token '{token}' in cell list.") from exc
            if start > end:
                start, end = end, start
            for idx in range(start, end + 1):
                if idx < 1:
                    raise ValueError(f"Cell indices must be >= 1 (got {idx}).")
                indices.add(idx)
        else:
            try:
                idx = int(token)
            except ValueError as exc:
                raise ValueError(f"Invalid cell token '{token}'.") from exc
            if idx < 1:
                raise ValueError(f"Cell indices must be >= 1 (got {idx}).")
            indices.add(idx)
    if not indices:
        raise ValueError(f"No valid cell indices found in '{spec}'.")
    return sorted(indices)


def detect_available_cell_indices(df: pd.DataFrame) -> List[int]:
    """
    Infer which cell voltage columns (V1, V2, ...) are present and carry data.
    """
    pattern = re.compile(r"^V0*(\d+)$", re.IGNORECASE)
    indices: List[int] = []
    for col in df.columns:
        match = pattern.match(str(col))
        if not match:
            continue
        idx = int(match.group(1))
        col_data = pd.to_numeric(df[col], errors="coerce")
        if col_data.notna().any() and (col_data.fillna(0.0).abs() > 0).any():
            indices.append(idx)
    return sorted(set(indices))


def trace_to_dataframe(trace: DVdQTrace, cell_index: int, trace_type: str = "block") -> pd.DataFrame:
    """
    Convert a DVdQTrace to a tabular representation with a cell identifier column.
    """
    base_dict: Dict[str, np.ndarray] = {
        "Cell": np.full(trace.time_s.shape, cell_index, dtype=int),
        "TraceType": np.full(trace.time_s.shape, trace_type, dtype=object),
        "Time(s)": trace.time_s,
        "Capacity(Ah)": trace.capacity_Ah,
        "Voltage_avg(V)": trace.voltage_avg,
        "Delta_Q(Ah)": trace.delta_q if trace.delta_q is not None else np.full_like(trace.time_s, np.nan),
        "Delta_V(V)": trace.delta_v if trace.delta_v is not None else np.full_like(trace.time_s, np.nan),
        "dV/dQ (V/Ah)": trace.dVdQ,
        "SOC(%)": trace.soc_pct,
    }
    if trace.timestamp is not None:
        base_dict["Timestamp"] = pd.to_datetime(trace.timestamp)
    df = pd.DataFrame(base_dict)
    if trace.timestamp is not None:
        cols = ["Cell", "TraceType", "Time(s)", "Timestamp"]
        remaining = [c for c in df.columns if c not in cols]
        df = df[cols + remaining]
    if trace.soc_lookup_pct is not None:
        df["SOC_lookup(%)"] = trace.soc_lookup_pct
    return df


def save_multi_cell_overlay(
    traces: Dict[int, DVdQTrace],
    out_path: Path,
    title: str = "Pack cell dV/dQ overlays",
    comparison_traces: Optional[Dict[int, DVdQTrace]] = None,
    comparison_label: str = "sliding",
    avg_window_sec: Optional[float] = None,
    stride_sec: Optional[float] = None,
    event_times: Optional[Dict[str, Sequence[object]]] = None,
) -> None:
    """
    Plot voltage, dV/dQ and lookup SOC (when present) for multiple cells on shared axes.
    """
    if not traces:
        raise ValueError("No traces provided for multi-cell plot.")

    import matplotlib.pyplot as plt  # local import to keep optional dependency
    from matplotlib import lines as mlines
    from matplotlib import lines as mlines
    from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
    import pandas as pd
    _ensure_cjk_font()

    cell_ids = sorted(traces.keys())
    comparison_ids: List[int] = sorted(comparison_traces.keys()) if comparison_traces else []
    include_lookup = any(
        trace.soc_lookup_pct is not None and np.any(np.isfinite(trace.soc_lookup_pct))
        for trace in traces.values()
    ) or (
        comparison_traces is not None
        and any(
            trace.soc_lookup_pct is not None and np.any(np.isfinite(trace.soc_lookup_pct))
            for trace in comparison_traces.values()
        )
    )
    n_rows = 3 if include_lookup else 2
    fig_height = 3.0 * n_rows
    fig, axes = plt.subplots(
        n_rows,
        1,
        figsize=(10.0, fig_height),
        sharex=True,
        constrained_layout=False,
    )
    if n_rows == 1:
        axes = [axes]

    ax_voltage = axes[0]
    ax_dvdq = axes[1] if n_rows > 1 else axes[0]
    ax_lookup = axes[2] if include_lookup else None

    cmap_size = max(len(cell_ids), 3)
    cmap = plt.get_cmap("tab20", cmap_size)

    use_timestamp = any(traces[cell].timestamp is not None for cell in cell_ids) or (
        comparison_traces is not None
        and any(tr.timestamp is not None for tr in comparison_traces.values())
    )
    reference_ts = traces[cell_ids[0]].timestamp if cell_ids and traces[cell_ids[0]].timestamp is not None else None
    events_norm = _normalize_event_times(event_times)
    events_for_axis = _convert_events_for_axis(events_norm, use_timestamp, reference_ts)

    for idx, cell in enumerate(cell_ids):
        trace = traces[cell]
        color = cmap(idx % cmap.N)
        label = f"Cell {cell:02d}"

        if use_timestamp and trace.timestamp is not None:
            x_data = pd.to_datetime(trace.timestamp)
            x_label = "Time"
        else:
            x_data = trace.time_s / 3600.0
            x_label = "Time (h)"

        ax_voltage.plot(
            x_data,
            trace.voltage_avg,
            linewidth=0.9,
            color=color,
            label=label,
        )
        ax_dvdq.plot(
            x_data,
            trace.dVdQ,
            linewidth=0.9,
            color=color,
            label=f"{label} (block)",
        )

        if include_lookup and ax_lookup is not None and trace.soc_lookup_pct is not None:
            ax_lookup.plot(
                x_data,
                trace.soc_lookup_pct,
                linewidth=0.9,
                color=color,
                label=f"{label} (block)",
            )

        if comparison_traces and cell in comparison_traces:
            trace_cmp = comparison_traces[cell]
            if use_timestamp and trace_cmp.timestamp is not None:
                x_cmp = pd.to_datetime(trace_cmp.timestamp)
            else:
                x_cmp = trace_cmp.time_s / 3600.0
            ax_dvdq.plot(
                x_cmp,
                trace_cmp.dVdQ,
                linewidth=0.9,
                linestyle="--",
                color=color,
                alpha=0.85,
                label=f"Cell {cell:02d} ({comparison_label})",
            )
            if include_lookup and ax_lookup is not None and trace_cmp.soc_lookup_pct is not None:
                ax_lookup.plot(
                    x_cmp,
                    trace_cmp.soc_lookup_pct,
                    linewidth=0.9,
                    linestyle="--",
                    color=color,
                    alpha=0.85,
                    label=f"Cell {cell:02d} ({comparison_label})",
                )

    # Event markers (charge/discharge start/end)
    if events_for_axis:
        event_styles = {
            "charge_start": ("#2ca02c", "Charge start"),
            "charge_end": ("#196127", "Charge end"),
            "discharge_start": ("#ff7f0e", "Discharge start"),
            "discharge_end": ("#d62728", "Discharge end"),
        }
        axes_to_mark = [ax_voltage, ax_dvdq] + ([ax_lookup] if ax_lookup is not None else [])
        event_handles: List[mlines.Line2D] = []
        for ev_key, times in events_for_axis.items():
            color, label = event_styles.get(ev_key, ("#888888", ev_key))
            if not times:
                continue
            event_handles.append(mlines.Line2D([], [], color=color, linestyle="--", linewidth=1.0, alpha=0.5, label=label))
            for t in times:
                for ax_evt in axes_to_mark:
                    ax_evt.axvline(t, color=color, linestyle="--", linewidth=0.9, alpha=0.35)
        if event_handles:
            ax_voltage.legend(handles=event_handles, loc="upper left", fontsize=9)

    ax_voltage.set_ylabel("Voltage (V)")
    ax_voltage.grid(alpha=0.35)

    ax_dvdq.set_ylabel("dV/dQ (V/Ah)")
    ax_dvdq.grid(alpha=0.35)

    if use_timestamp:
        ax_dvdq.set_xlabel("Time")
        locator = AutoDateLocator()
        formatter = ConciseDateFormatter(locator)
        axes_to_format = [ax_voltage, ax_dvdq]
        if include_lookup and ax_lookup is not None:
            axes_to_format.append(ax_lookup)
        for axis in axes_to_format:
            axis.xaxis.set_major_locator(locator)
            axis.xaxis.set_major_formatter(formatter)
        fig.autofmt_xdate()
    else:
        ax_dvdq.set_xlabel("Time (h)")

    info_lines: List[str] = []
    if avg_window_sec is not None:
        info_lines.append(f"Window: {avg_window_sec:g}s")
    if stride_sec is not None:
        info_lines.append(f"Stride: {stride_sec:g}s")
    if info_lines:
        ax_dvdq.text(
            0.01,
            0.95,
            "\n".join(info_lines),
            transform=ax_dvdq.transAxes,
            fontsize=9,
            va="top",
            ha="left",
            bbox={"boxstyle": "round", "facecolor": "white", "alpha": 0.6},
        )

    legend_axes = ax_lookup if include_lookup else ax_dvdq
    legend_handles, legend_labels = legend_axes.get_legend_handles_labels()
    legend_axes.legend(
        legend_handles,
        legend_labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 1.15),
        ncol=min(5, len(cell_ids)),
        fontsize=8,
        frameon=False,
    )

    if include_lookup and ax_lookup is not None:
        ax_lookup.set_ylabel("SOC_lookup (%)")
        ax_lookup.grid(alpha=0.35)

    fig.suptitle(title)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="This figure includes Axes that are not compatible with tight_layout")
        fig.tight_layout(rect=[0, 0, 1, 0.97])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=180)
    plt.close(fig)


def process_cells_to_excel_and_plot(
    raw_source: Union[Path, str, pd.DataFrame],
    cell_indices: Sequence[int],
    step_type: str,
    base_cfg: DVdQConfig,
    excel_path: Path,
    plot_path: Optional[Path] = None,
    lookup_path: Optional[Path] = None,
    voltage_scale: Optional[float] = None,
    compare_sliding: bool = False,
    sliding_stride_sec: Optional[float] = None,
    sliding_dq_source: str = "auto",
    event_times: Optional[Dict[str, Sequence[object]]] = None,
) -> Dict[str, Dict[int, DVdQTrace]]:
    """
    Process multiple cells, collect trace metrics into a single Excel workbook,
    and optionally generate an overlay plot.
    """
    cell_indices = list(cell_indices)
    if not cell_indices:
        raise ValueError("No cell indices provided for batch processing.")

    if isinstance(raw_source, (str, Path)):
        raw_df = pd.read_csv(Path(raw_source))
    elif isinstance(raw_source, pd.DataFrame):
        raw_df = raw_source.copy()
    else:
        raise TypeError("raw_source must be a path-like object or a pandas DataFrame.")

    lookup_curve: Optional[Tuple[np.ndarray, np.ndarray]] = None
    if lookup_path is not None:
        lookup_curve = load_soc_lookup_table(lookup_path)

    traces: Dict[int, DVdQTrace] = {}
    sliding_traces: Dict[int, DVdQTrace] = {}
    trace_frames: List[pd.DataFrame] = []
    sliding_frames: List[pd.DataFrame] = []
    metadata_records: List[Dict[str, float]] = []

    window_sec_multi = base_cfg.t_win_min * 60.0 if base_cfg.t_win_min else None

    for cell in cell_indices:
        prepared_df, inferred_t_record = prepare_cell_discharge_dataframe(
            raw_df,
            cell_index=cell,
            step_type=step_type,
            voltage_scale=voltage_scale,
            q_rated_hint=base_cfg.Q_rated_Ah if base_cfg.Q_rated_Ah > 0 else None,
        )

        cap_max = prepared_df["Capacity(Ah)"].max()
        if base_cfg.Q_rated_Ah > 0:
            q_rated = base_cfg.Q_rated_Ah
        elif "SystemSOC(%)" in prepared_df.columns:
            q_rated = 133.0
        else:
            q_rated = float(cap_max if cap_max > 0 else 1.0)
        t_record_sec: float
        if inferred_t_record and inferred_t_record > 0:
            t_record_sec = float(inferred_t_record)
        elif base_cfg.t_record_sec and base_cfg.t_record_sec > 0:
            t_record_sec = float(base_cfg.t_record_sec)
        else:
            t_record_sec = 1.0

        cfg_cell = DVdQConfig(
            Q_rated_Ah=q_rated,
            t_record_sec=t_record_sec,
            t_win_min=base_cfg.t_win_min,
            dVdQ_tolerance=base_cfg.dVdQ_tolerance,
        )
        trace = compute_dvdq_trace(prepared_df, cfg_cell)

        if lookup_curve is not None:
            soc_lookup = interpolate_soc_from_lookup(trace.dVdQ, *lookup_curve)
            trace.soc_lookup_pct = soc_lookup

        if compare_sliding:
            try:
                trace_sliding = compute_dvdq_trace_sliding(
                    prepared_df,
                    cfg_cell,
                    stride_sec=sliding_stride_sec,
                    dq_source=sliding_dq_source,
                )
                if lookup_curve is not None:
                    soc_lookup_slide = interpolate_soc_from_lookup(trace_sliding.dVdQ, *lookup_curve)
                    trace_sliding.soc_lookup_pct = soc_lookup_slide
                sliding_traces[cell] = trace_sliding
            except Exception as exc:
                warnings.warn(f"Sliding dV/dQ failed for cell {cell}: {exc}")

        traces[cell] = trace
        trace_frames.append(trace_to_dataframe(trace, cell, trace_type="block"))
        metadata_records.append(
            {
                "Cell": cell,
                "Samples": len(trace.time_s),
                "Q_rated(Ah)": q_rated,
                "Window(min)": base_cfg.t_win_min,
                "t_record(s)": t_record_sec,
                "Samples_sliding": len(sliding_traces[cell].time_s) if cell in sliding_traces else np.nan,
            }
        )
        if cell in sliding_traces:
            sliding_frames.append(trace_to_dataframe(sliding_traces[cell], cell, trace_type="sliding"))

    reference_cell = cell_indices[0]
    reference_trace = traces[reference_cell]
    time_ref = reference_trace.time_s
    timestamp_ref = None
    if reference_trace.timestamp is not None:
        timestamp_ref = pd.to_datetime(reference_trace.timestamp)
    consistent_time = all(
        len(trace.time_s) == len(time_ref) and np.allclose(trace.time_s, time_ref, atol=1e-6)
        for trace in traces.values()
    )

    voltage_cols: List[str] = []
    soc_cols: List[str] = []
    soc_lookup_cols: List[str] = []

    if consistent_time:
        wide_df_dict = {
            "Time(s)": time_ref,
            "Total_Capacity(Ah)": reference_trace.capacity_Ah,
            "SOC_total(%)": reference_trace.soc_pct,
        }
        if timestamp_ref is not None:
            wide_df_dict["Timestamp"] = timestamp_ref
        wide_df = pd.DataFrame(wide_df_dict)
        if reference_trace.soc_lookup_pct is not None:
            wide_df["SOC_lookup_total(%)"] = reference_trace.soc_lookup_pct
    for cell in cell_indices:
        trace = traces[cell]
        v_col = f"V{cell}"
        soc_col = f"SOC{cell}"
        voltage_cols.append(v_col)
        soc_cols.append(soc_col)
        wide_df[v_col] = trace.voltage_avg
        wide_df[soc_col] = trace.soc_pct
        if trace.soc_lookup_pct is not None:
            lookup_col = f"SOC_lookup{cell}"
            soc_lookup_cols.append(lookup_col)
            wide_df[lookup_col] = trace.soc_lookup_pct
    else:
        wide_df_dict = {
            "Time(s)": reference_trace.time_s,
            "Total_Capacity(Ah)": reference_trace.capacity_Ah,
            "SOC_total(%)": reference_trace.soc_pct,
        }
        if timestamp_ref is not None:
            wide_df_dict["Timestamp"] = timestamp_ref
        wide_df = pd.DataFrame(wide_df_dict)
        if reference_trace.soc_lookup_pct is not None:
            wide_df["SOC_lookup_total(%)"] = reference_trace.soc_lookup_pct
        wide_df["Time_key"] = np.round(wide_df["Time(s)"], 6)
        wide_df.set_index("Time_key", inplace=True)

        for cell in cell_indices:
            trace = traces[cell]
            v_col = f"V{cell}"
            soc_col = f"SOC{cell}"
            voltage_cols.append(v_col)
            soc_cols.append(soc_col)
            df_cell = pd.DataFrame(
                {
                    v_col: trace.voltage_avg,
                    soc_col: trace.soc_pct,
                },
                index=np.round(trace.time_s, 6),
            )
            if trace.soc_lookup_pct is not None:
                lookup_col = f"SOC_lookup{cell}"
                soc_lookup_cols.append(lookup_col)
                df_cell[lookup_col] = trace.soc_lookup_pct
            wide_df = wide_df.join(df_cell, how="outer")

        wide_df.sort_index(inplace=True)
        wide_df.reset_index(inplace=True)
        wide_df.rename(columns={"index": "Time_key"}, inplace=True)
        wide_df["Time(s)"] = wide_df["Time(s)"].fillna(wide_df["Time_key"])
        wide_df.drop(columns=["Time_key"], inplace=True)
        wide_df["Total_Capacity(Ah)"] = wide_df["Total_Capacity(Ah)"].interpolate(limit_direction="both")
        wide_df["SOC_total(%)"] = wide_df["SOC_total(%)"].interpolate(limit_direction="both")
        if "SOC_lookup_total(%)" in wide_df.columns:
            wide_df["SOC_lookup_total(%)"] = wide_df["SOC_lookup_total(%)"].interpolate(limit_direction="both")
        if "Timestamp" in wide_df.columns:
            wide_df["Timestamp"] = pd.to_datetime(wide_df["Timestamp"]).ffill().bfill()

    ordered_columns = ["Time(s)"]
    if "Timestamp" in wide_df.columns:
        ordered_columns.append("Timestamp")
    ordered_columns += ["Total_Capacity(Ah)", "SOC_total(%)"]
    if "SOC_lookup_total(%)" in wide_df.columns:
        ordered_columns.append("SOC_lookup_total(%)")
    ordered_columns += voltage_cols + soc_cols + soc_lookup_cols
    wide_df = wide_df.reindex(columns=ordered_columns)

    sliding_wide_df: Optional[pd.DataFrame] = None
    if sliding_traces:
        sliding_cells = [cell for cell in cell_indices if cell in sliding_traces]
        if sliding_cells:
            ref_cell_sl = sliding_cells[0]
            ref_trace_sl = sliding_traces[ref_cell_sl]
            time_sl = ref_trace_sl.time_s
            timestamp_sl = None
            if ref_trace_sl.timestamp is not None:
                timestamp_sl = pd.to_datetime(ref_trace_sl.timestamp)
            consistent_sl = all(
                cell in sliding_traces
                and len(sliding_traces[cell].time_s) == len(time_sl)
                and np.allclose(sliding_traces[cell].time_s, time_sl, atol=1e-6)
                for cell in sliding_cells
            )

            if consistent_sl:
                sliding_dict: Dict[str, Sequence] = {"Time(s)": time_sl}
                if timestamp_sl is not None:
                    sliding_dict["Timestamp"] = timestamp_sl
                sliding_wide_df = pd.DataFrame(sliding_dict)
                for cell in sliding_cells:
                    tr_sl = sliding_traces[cell]
                    prefix = f"cell{cell}"
                    sliding_wide_df[f"dV/dQ_{prefix}"] = tr_sl.dVdQ
                    sliding_wide_df[f"SOC_{prefix}"] = tr_sl.soc_pct
                    if tr_sl.soc_lookup_pct is not None:
                        sliding_wide_df[f"SOC_lookup_{prefix}"] = tr_sl.soc_lookup_pct
            else:
                base_df = pd.DataFrame({"Time(s)": time_sl})
                base_df["Time_key"] = np.round(time_sl, 6)
                base_df.set_index("Time_key", inplace=True)
                if timestamp_sl is not None:
                    base_df["Timestamp"] = timestamp_sl
                for cell in sliding_cells:
                    tr_sl = sliding_traces[cell]
                    prefix = f"cell{cell}"
                    df_cell = pd.DataFrame(
                        {
                            f"dV/dQ_{prefix}": tr_sl.dVdQ,
                            f"SOC_{prefix}": tr_sl.soc_pct,
                        },
                        index=np.round(tr_sl.time_s, 6),
                    )
                    if tr_sl.soc_lookup_pct is not None:
                        df_cell[f"SOC_lookup_{prefix}"] = tr_sl.soc_lookup_pct
                    base_df = base_df.join(df_cell, how="outer")

                base_df.reset_index(inplace=True)
                base_df.rename(columns={"index": "Time_key"}, inplace=True)
                base_df["Time(s)"] = base_df["Time(s)"].fillna(base_df["Time_key"])
                base_df.drop(columns=["Time_key"], inplace=True)
                if "Timestamp" in base_df.columns:
                    base_df["Timestamp"] = pd.to_datetime(base_df["Timestamp"]).ffill().bfill()
                sliding_wide_df = base_df

            if sliding_wide_df is not None:
                ordered_sl_cols = ["Time(s)"]
                if "Timestamp" in sliding_wide_df.columns:
                    ordered_sl_cols.append("Timestamp")
                ordered_sl_cols += [col for col in sliding_wide_df.columns if col not in ordered_sl_cols]
                sliding_wide_df = sliding_wide_df.reindex(columns=ordered_sl_cols)

    sliding_row_total = sum(len(tr.time_s) for tr in sliding_traces.values()) if sliding_traces else 0
    if sliding_frames and sliding_row_total <= 1_000_000:
        all_frames = trace_frames + sliding_frames
    else:
        if sliding_frames and sliding_row_total > 1_000_000:
            warnings.warn(
                "Sliding traces exceed Excel row limit (skipping detailed sliding rows in dVdQ_traces sheet)."
            )
        all_frames = trace_frames
    combined_df = pd.concat(all_frames, ignore_index=True) if all_frames else pd.DataFrame()
    too_large_traces = len(combined_df) > 1_000_000
    excel_path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(excel_path) as writer:
        if not too_large_traces:
            combined_df.to_excel(writer, sheet_name="dVdQ_traces", index=False)
        else:
            warnings.warn("dVdQ_traces exceeds Excel row limit; skipping this sheet.")
        meta_df = pd.DataFrame(metadata_records).sort_values("Cell")
        meta_df.to_excel(writer, sheet_name="Meta", index=False)
        wide_df.to_excel(writer, sheet_name="Time_Volt_SOC", index=False)
        if sliding_wide_df is not None:
            sliding_wide_df.to_excel(writer, sheet_name="Sliding_dVdQ_SOC", index=False)
        if lookup_curve is not None:
            lookup_df = pd.DataFrame(
                {
                    "dV/dQ (V/Ah)": lookup_curve[0],
                    "SOC_lookup(%)": lookup_curve[1],
                }
            )
            lookup_df.to_excel(writer, sheet_name="Lookup_Table", index=False)

    if plot_path is not None:
        title = f"dV/dQ overlays for cells {cell_indices[0]}-{cell_indices[-1]} (block)"
        save_multi_cell_overlay(
            traces,
            plot_path,
            title=title,
            comparison_traces=None,
            avg_window_sec=window_sec_multi,
            stride_sec=window_sec_multi,
            event_times=event_times,
        )
        print(f"Saved block-window overlay plot to: {plot_path}")

        if compare_sliding and sliding_traces:
            sliding_path = plot_path.with_name(f"{plot_path.stem}.sliding{plot_path.suffix}")
            title_sliding = f"dV/dQ overlays for cells {cell_indices[0]}-{cell_indices[-1]} (sliding)"
            save_multi_cell_overlay(
                sliding_traces,
                sliding_path,
                title=title_sliding,
                comparison_traces=None,
                avg_window_sec=window_sec_multi,
                stride_sec=sliding_stride_sec,
                event_times=event_times,
            )
            print(f"Saved sliding-window overlay plot to: {sliding_path}")

        first_cell = cell_indices[0]
        lookup_curve_multi: Optional[Tuple[np.ndarray, np.ndarray]] = None
        if lookup_path is not None:
            lookup_curve_multi = load_soc_lookup_table(lookup_path)
        if first_cell in traces:
            first_block = traces[first_cell]
            first_block_path = output_parent / f"{base_stem}.cell{first_cell}.dvdq_time.png"
            title_first = f"dV/dQ vs time ({base_stem}.cell{first_cell})"
            save_dvdq_plot(
                first_block,
                first_block_path,
                title=title_first,
                lookup_curve=lookup_curve_multi,
                avg_window_sec=window_sec_multi,
                stride_sec=window_sec_multi,
                event_times=event_times,
            )
            print(f"Saved representative cell plot to: {first_block_path}")
        if compare_sliding and first_cell in sliding_traces:
            first_sliding = sliding_traces[first_cell]
            first_sliding_path = output_parent / f"{base_stem}.cell{first_cell}.dvdq_time.sliding.png"
            title_first_sliding = f"Sliding dV/dQ vs time ({base_stem}.cell{first_cell})"
            save_dvdq_plot(
                first_sliding,
                first_sliding_path,
                title=title_first_sliding,
                lookup_curve=lookup_curve_multi,
                comparison_trace=None,
                avg_window_sec=window_sec_multi,
                stride_sec=sliding_stride_sec,
                event_times=event_times,
            )
            print(f"Saved representative sliding plot to: {first_sliding_path}")

    return {
        "block": traces,
        "sliding": sliding_traces,
    }


def save_dvdq_plot(
    trace: DVdQTrace,
    out_path: Path,
    title: Optional[str] = None,
    lookup_curve: Optional[Tuple[np.ndarray, np.ndarray]] = None,
    comparison_trace: Optional[DVdQTrace] = None,
    comparison_label: str = "dV/dQ (sliding)",
    avg_window_sec: Optional[float] = None,
    stride_sec: Optional[float] = None,
    event_times: Optional[Dict[str, Sequence[object]]] = None,
) -> None:
    """
    Write dV/dQ vs time plot (with SOC overlays) and optionally SOC vs dV/dQ panel.

    When ``comparison_trace`` is provided, its dV/dQ curve is overlaid on the
    primary axis so the block-based and sliding-window results can be viewed
    together.
    ``avg_window_sec`` and ``stride_sec`` (when provided) are annotated on the
    chart so the reader knows the effective smoothing window and stride.
    """
    import matplotlib.pyplot as plt  # local import to avoid hard dependency when plotting is skipped
    from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
    import pandas as pd
    _ensure_cjk_font()

    if trace.timestamp is not None:
        time_x = pd.to_datetime(trace.timestamp)
        x_label = "Time"
        use_timestamp = True
    else:
        time_x = trace.time_s / 3600.0
        x_label = "Time (h)"
        use_timestamp = False

    events_norm = _normalize_event_times(event_times)
    events_for_axis = _convert_events_for_axis(events_norm, use_timestamp, trace.timestamp)

    has_lookup_soc = trace.soc_lookup_pct is not None and np.any(np.isfinite(trace.soc_lookup_pct))
    include_lookup_panel = has_lookup_soc or lookup_curve is not None

    fig, ax = plt.subplots(figsize=(8.0, 4.5))
    ax_lookup = None

    dvdq_line = ax.plot(time_x, trace.dVdQ, color="#1f77b4", linewidth=1.2, label="dV/dQ (block)")[0]
    event_handles: List[mlines.Line2D] = []

    comparison_line = None
    if comparison_trace is not None:
        if use_timestamp:
            if comparison_trace.timestamp is not None:
                cmp_x = pd.to_datetime(comparison_trace.timestamp)
            else:
                cmp_x = time_x
        else:
            cmp_x = comparison_trace.time_s / 3600.0
        comparison_line = ax.plot(
            cmp_x,
            comparison_trace.dVdQ,
            color="#2ca02c",
            linewidth=1.0,
            alpha=0.8,
            label=comparison_label,
        )[0]
    ax.set_xlabel(x_label)
    ax.set_ylabel("dV/dQ (V/Ah)")
    ax.set_title(title or "dV/dQ vs Time")
    ax.grid(alpha=0.3)
    info_lines: List[str] = []
    if avg_window_sec is not None:
        info_lines.append(f"Window: {avg_window_sec:g}s")
    if stride_sec is not None:
        info_lines.append(f"Stride: {stride_sec:g}s")
    if info_lines:
        ax.text(
            0.01,
            0.95,
            "\n".join(info_lines),
            transform=ax.transAxes,
            fontsize=9,
            va="top",
            ha="left",
            bbox={"boxstyle": "round", "facecolor": "white", "alpha": 0.6},
        )
    ax.set_ylim(-4.0, 2.0)

    ax2 = ax.twinx()
    soc_line = ax2.plot(
        time_x,
        trace.soc_pct,
        color="#ff7f0e",
        linewidth=0.95,
        linestyle="--",
        alpha=0.9,
        label="SOC (from Q)",
    )[0]
    plot_lines = [soc_line]

    if has_lookup_soc:
        lookup_line = ax2.plot(
            time_x,
            trace.soc_lookup_pct,
            color="#d62728",
            linewidth=1.1,
            alpha=0.9,
            label="SOC (lookup)",
        )[0]
        plot_lines.append(lookup_line)

    ax2.set_ylabel("SOC (%)", color="#ff7f0e")
    ax2.tick_params(axis="y", labelcolor="#ff7f0e")
    ax2.grid(alpha=0.15)

    # Event markers (charge/discharge start/end)
    if events_for_axis:
        event_styles = {
            "charge_start": ("#2ca02c", "Charge start"),
            "charge_end": ("#196127", "Charge end"),
            "discharge_start": ("#ff7f0e", "Discharge start"),
            "discharge_end": ("#d62728", "Discharge end"),
        }
        axes_to_mark = [ax, ax2]
        for ev_key, times in events_for_axis.items():
            color, label = event_styles.get(ev_key, ("#888888", ev_key))
            if not times:
                continue
            event_handles.append(mlines.Line2D([], [], color=color, linestyle="--", linewidth=1.0, alpha=0.5, label=label))
            for t in times:
                for ax_evt in axes_to_mark:
                    ax_evt.axvline(t, color=color, linestyle="--", linewidth=0.9, alpha=0.35)

    if use_timestamp:
        locator = AutoDateLocator()
        formatter = ConciseDateFormatter(locator)
        for axis in (ax, ax2):
            axis.xaxis.set_major_locator(locator)
            axis.xaxis.set_major_formatter(formatter)
        fig.autofmt_xdate()

    if plot_lines:
        ax2.legend(plot_lines, [line.get_label() for line in plot_lines], loc="upper right")

    handles = [dvdq_line]
    labels = [dvdq_line.get_label()]
    if comparison_line is not None:
        handles.append(comparison_line)
        labels.append(comparison_line.get_label())
    if event_handles:
        handles.extend(event_handles)
        labels.extend([h.get_label() for h in event_handles])
    if handles:
        ax.legend(handles, labels, loc="upper left")

    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message="This figure includes Axes that are not compatible with tight_layout",
        )
        fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def search_dVdQ_decrease(
    x_soc: Sequence[float],
    y_dVdQ: Sequence[float],
    point_start: int = 1,
    dVdQ_tolerance: float = 0.0
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Find the longest early monotonically-decreasing segment of the dV/dQ curve.

    This reconstructs the behavior from the screenshot:
    it scans forward starting at `point_start`, and stops once the
    sequence stops decreasing within a small tolerance.

    Parameters
    ----------
    x_soc : array-like
        SOC values aligned with `y_dVdQ` (descending with discharge).
    y_dVdQ : array-like
        dV/dQ values.
    point_start : int, default 1
        Index to start the search from (skip the very first noisy point).
    dVdQ_tolerance : float, default 0.0
        Allowed non-decreasing slack. If y[i] <= y[i-1] + tol the trend is
        still considered decreasing; otherwise we stop.

    Returns
    -------
    x_sel, y_sel : np.ndarray, np.ndarray
        The selected decreasing segment. If none is found, returns the first
        element and warns via print (mimic original code behavior).
    """
    x = np.asarray(x_soc, dtype=float)
    y = np.asarray(y_dVdQ, dtype=float)

    if len(y) == 0:
        return x, y

    i = max(1, int(point_start))
    # Walk while the sequence keeps decreasing (within tolerance)
    while i < len(y):
        if y[i] <= y[i - 1] + dVdQ_tolerance:
            i += 1
        else:
            break

    if i == 1:
        print("Warning: No decreasing trend of dVdQ is found!")

    return x[:i], y[:i]


def pipeline_compute_and_search(
    dchg_df: pd.DataFrame,
    cfg: DVdQConfig = DVdQConfig(),
    soc_limit: Optional[float] = None,
    soc_tol: float = 0.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Convenience pipeline:
    1) compute (SOC, dV/dQ) from discharge data
    2) optionally restrict to a SOC range (e.g., only below a limit)
    3) keep the initial decreasing branch

    Parameters
    ----------
    dchg_df : pd.DataFrame
        Input discharge dataframe.
    cfg : DVdQConfig
        Parameters.
    soc_limit : float, optional
        If provided, only consider SOC values <= soc_limit (useful when a
        model is only valid below some SOC). SOC is in percent.
    soc_tol : float, default 0
        SOC tolerance used when cropping w.r.t. `soc_limit`.

    Returns
    -------
    x_sel, y_sel : arrays
        Selected decreasing branch of the dV/dQ curve.
    """
    x_soc, y_dVdQ, _ = compute_dVdQ_from_discharge(dchg_df, cfg)

    # Optional SOC gating similar to the intent in the fourth screenshot
    if soc_limit is not None and len(x_soc):
        if x_soc[0] < x_soc[-1]:
            # Make sure we interpret 'below' correctly regardless of ordering
            mask = x_soc <= (soc_limit + soc_tol)
        else:
            mask = x_soc <= (soc_limit + soc_tol)
        x_soc, y_dVdQ = x_soc[mask], y_dVdQ[mask]

    x_sel, y_sel = search_dVdQ_decrease(x_soc, y_dVdQ, point_start=1, dVdQ_tolerance=cfg.dVdQ_tolerance)
    return x_sel, y_sel


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="Compute dV/dQ traces (including dV/dQ vs time) from discharge CSV data.")
    p.add_argument("csv", type=str, help="Input CSV file.")
    p.add_argument("--cell-index", type=int, default=None, help="Cell index to extract when V1..Vn columns are present (default: 1).")
    p.add_argument("--step-type", type=str, default="Discharge", help="Step name to filter when extracting a single cell (default: 'Discharge').")
    p.add_argument("--voltage-scale", type=float, default=None, help="Optional divisor applied to cell voltage (auto-detect if omitted).")
    p.add_argument("--q_rated", type=float, default=None, help="Rated capacity in Ah (default: infer from data).")
    p.add_argument("--t_record", type=float, default=None, help="Sampling period in seconds (default: infer from data).")
    p.add_argument("--t_win", type=float, default=None, help="Smoothing window in minutes (overrides default averaging window).")
    p.add_argument("--avg-window-sec", type=float, default=None, help="Smoothing window in seconds (alternative to --t_win).")
    p.add_argument("--soc_limit", type=float, default=None, help="Optional SOC upper bound when exporting the decreasing branch.")
    p.add_argument("--soc_tol", type=float, default=0.0, help="Tolerance applied to SOC limit (default: 0).")
    p.add_argument("--dvq_tol", type=float, default=0.0, help="Tolerance for decreasing check (V/Ah).")
    p.add_argument("--skip-decreasing", action="store_true", help="Skip exporting the monotonic-decreasing dV/dQ segment.")
    p.add_argument("--plot", action="store_true", help="Save a dV/dQ vs time plot.")
    p.add_argument("--plot-path", type=str, default=None, help="Custom output path for the plot (requires --plot).")
    p.add_argument("--lookup", type=str, default=None, help="Optional dV/dQ→SOC lookup CSV to annotate SOC predictions.")
    p.add_argument("--multi-cells", action="store_true", help="Process multiple cells and aggregate results into Excel and a combined plot.")
    p.add_argument("--cell-list", type=str, default="auto", help="Cell indices to process when using --multi-cells (e.g., '1-10,15' or 'auto').")
    p.add_argument("--excel-path", type=str, default=None, help="Output Excel workbook path for --multi-cells results.")
    p.add_argument("--multi-plot-path", type=str, default=None, help="Output image path for the multi-cell overlay plot.")
    p.add_argument("--per-cell-plots", action="store_true", help="When set with multi-cell mode, also save individual plots per cell.")
    p.add_argument(
        "--compare-sliding",
        dest="compare_sliding",
        action="store_true",
        default=None,
        help="Overlay a sliding-window dV/dQ trace (e.g., 0.1 s stride) on the plot.",
    )
    p.add_argument(
        "--no-compare-sliding",
        dest="compare_sliding",
        action="store_false",
        default=None,
        help="Disable the sliding-window dV/dQ overlay.",
    )
    p.add_argument("--sliding-stride", type=float, default=None, help="Stride in seconds for the sliding dV/dQ overlay (default: sampling period).")
    p.add_argument(
        "--sliding-dq-source",
        type=str,
        default="auto",
        help="How to compute ΔQ in the sliding trace: 'auto', 'current', or 'capacity'.",
    )

    args = p.parse_args()

    compare_sliding = args.compare_sliding
    if compare_sliding is None:
        compare_sliding = True

    sliding_stride_sec = (
        args.sliding_stride if args.sliding_stride is not None else DEFAULT_SLIDING_STRIDE_SEC
    )
    sliding_dq_source = args.sliding_dq_source or DEFAULT_SLIDING_DQ_SOURCE

    if args.avg_window_sec is not None:
        if args.avg_window_sec <= 0:
            raise ValueError("avg-window-sec must be positive.")
        avg_window_sec = float(args.avg_window_sec)
        avg_window_min = avg_window_sec / 60.0
    elif args.t_win is not None:
        if args.t_win <= 0:
            raise ValueError("t_win must be positive when provided.")
        avg_window_min = float(args.t_win)
        avg_window_sec = avg_window_min * 60.0
    else:
        avg_window_sec = DEFAULT_AVG_WINDOW_SEC
        avg_window_min = avg_window_sec / 60.0

    base_path = Path(args.csv)
    input_is_directory = base_path.is_dir()
    script_dir = Path(__file__).resolve().parent
    result_root = script_dir / "result"
    base_stem = base_path.stem if not input_is_directory else base_path.name
    output_parent = result_root / base_stem
    output_parent.mkdir(parents=True, exist_ok=True)

    if args.q_rated is not None:
        q_rated_hint = float(args.q_rated)
    elif input_is_directory:
        q_rated_hint = 133.0
    else:
        q_rated_hint = None

    if input_is_directory:
        raw_df = build_pack_dataframe_from_logs(base_path)
        raw_source: Union[Path, str, pd.DataFrame] = raw_df
    else:
        raw_df = pd.read_csv(base_path)
        raw_source = base_path

    lookup_path: Optional[Path] = None
    if args.lookup:
        lookup_path = Path(args.lookup)
    else:
        default_lookup = output_parent / "dVdQ_SOC_lookup.csv"
        if default_lookup.exists():
            lookup_path = default_lookup
        else:
            module_lookup = Path(__file__).resolve().parent / "dVdQ_SOC_lookup.csv"
            if module_lookup.exists():
                lookup_path = module_lookup

    if lookup_path is not None and not lookup_path.exists():
        raise FileNotFoundError(f"Lookup file not found: {lookup_path}")

    auto_cell_indices: List[int] = []
    if not args.multi_cells and args.cell_index is None:
        auto_cell_indices = detect_available_cell_indices(raw_df)
        if auto_cell_indices:
            args.multi_cells = True

    if args.multi_cells:
        if args.cell_list and args.cell_list.strip().lower() != "auto":
            cell_indices = parse_cell_indices(args.cell_list)
        else:
            cell_indices = auto_cell_indices if auto_cell_indices else detect_available_cell_indices(raw_df)
            if not cell_indices:
                raise ValueError("Unable to infer cell indices automatically; please specify --cell-list.")
        excel_path = Path(args.excel_path) if args.excel_path else output_parent / f"{base_stem}.cells_dvdq.xlsx"
        plot_path = Path(args.multi_plot_path) if args.multi_plot_path else output_parent / f"{base_stem}.cells_dvdq.png"
        q_rated_for_multi = q_rated_hint if q_rated_hint is not None else 0.0
        base_cfg_multi = DVdQConfig(
            Q_rated_Ah=q_rated_for_multi,
            t_record_sec=float(args.t_record) if args.t_record is not None else 0.0,
            t_win_min=avg_window_min,
            dVdQ_tolerance=args.dvq_tol,
        )
        multi_result = process_cells_to_excel_and_plot(
            raw_source,
            cell_indices,
            step_type=args.step_type,
            base_cfg=base_cfg_multi,
            excel_path=excel_path,
            plot_path=plot_path,
            lookup_path=lookup_path,
            voltage_scale=args.voltage_scale,
            compare_sliding=compare_sliding,
            sliding_stride_sec=sliding_stride_sec,
            sliding_dq_source=sliding_dq_source,
        )
        traces = multi_result.get("block", {})
        sliding_traces = multi_result.get("sliding", {})
        print(f"Saved multi-cell Excel workbook to: {excel_path}")
        if plot_path is not None:
            print(f"Saved multi-cell overlay plot to: {plot_path}")
        window_sec_multi = base_cfg_multi.t_win_min * 60.0 if base_cfg_multi.t_win_min else None
        lookup_curve_multi: Optional[Tuple[np.ndarray, np.ndarray]] = None
        if lookup_path is not None:
            lookup_curve_multi = load_soc_lookup_table(lookup_path)
        if args.per_cell_plots:
            for cell in cell_indices:
                if cell not in traces:
                    continue
                trace_block = traces[cell]
                plot_path_cell = output_parent / f"{base_stem}.cell{cell}.dvdq_time.png"
                title = f"dV/dQ vs time ({base_stem}.cell{cell})"
                save_dvdq_plot(
                    trace_block,
                    plot_path_cell,
                    title=title,
                    lookup_curve=lookup_curve_multi,
                    avg_window_sec=window_sec_multi,
                    stride_sec=window_sec_multi,
                )
                print(f"Saved block-window plot for cell {cell} to: {plot_path_cell}")
                if compare_sliding and cell in sliding_traces:
                    sliding_trace = sliding_traces[cell]
                    sliding_path = output_parent / f"{base_stem}.cell{cell}.dvdq_time.sliding.png"
                    sliding_title = f"Sliding dV/dQ vs time ({base_stem}.cell{cell})"
                    save_dvdq_plot(
                        sliding_trace,
                        sliding_path,
                        title=sliding_title,
                        lookup_curve=lookup_curve_multi,
                        comparison_trace=None,
                        avg_window_sec=window_sec_multi,
                        stride_sec=sliding_stride_sec,
                    )
                    print(f"Saved sliding-window plot for cell {cell} to: {sliding_path}")
        raise SystemExit(0)

    has_pack_ready_columns = {'Voltage(V)', 'Capacity(Ah)'}.issubset(raw_df.columns)
    cell_index_single = args.cell_index if args.cell_index is not None else 1

    if has_pack_ready_columns:
        prepared_df = raw_df.copy()
        if 'Time(s)' not in prepared_df.columns:
            if 'Total_Time (h)' in prepared_df.columns:
                time_h = prepared_df['Total_Time (h)'].to_numpy(dtype=float)
                prepared_df['Time(s)'] = (time_h - time_h[0]) * 3600.0
            else:
                guess = args.t_record if args.t_record is not None else 1.0
                prepared_df['Time(s)'] = np.arange(len(prepared_df), dtype=float) * float(guess)
        dt_series = prepared_df['Time(s)'].diff().dropna()
        inferred_t_record = float(dt_series.median()) if not dt_series.empty else float(args.t_record or 1.0)
        cell_suffix = ""
    else:
        prepared_df, inferred_t_record = prepare_cell_discharge_dataframe(
            raw_df,
            cell_index=cell_index_single,
            step_type=args.step_type,
            voltage_scale=args.voltage_scale,
            q_rated_hint=q_rated_hint,
        )
        cell_suffix = f".cell{cell_index_single}"

    t_record_sec = float(args.t_record) if args.t_record is not None else inferred_t_record
    if t_record_sec <= 0:
        raise ValueError("Sampling period (t_record) must be positive.")

    cap_max = prepared_df['Capacity(Ah)'].max()
    if args.q_rated is not None:
        q_rated = float(args.q_rated)
    elif q_rated_hint is not None:
        q_rated = q_rated_hint
    elif "SystemSOC(%)" in prepared_df.columns:
        q_rated = 133.0
    else:
        q_rated = float(cap_max if cap_max > 0 else 1.0)

    cfg = DVdQConfig(
        Q_rated_Ah=q_rated,
        t_record_sec=t_record_sec,
        t_win_min=avg_window_min,
        dVdQ_tolerance=args.dvq_tol,
    )

    trace = compute_dvdq_trace(prepared_df, cfg)

    comparison_trace: Optional[DVdQTrace] = None
    if compare_sliding:
        try:
            comparison_trace = compute_dvdq_trace_sliding(
                prepared_df,
                cfg,
                stride_sec=sliding_stride_sec,
                dq_source=sliding_dq_source,
            )
        except Exception as exc:
            warnings.warn(f"Sliding-window dV/dQ overlay skipped: {exc}")
            comparison_trace = None
            compare_sliding = False

    lookup_curve: Optional[Tuple[np.ndarray, np.ndarray]] = None
    if lookup_path is not None:
        lookup_dv, lookup_soc = load_soc_lookup_table(lookup_path)
        lookup_curve = (lookup_dv, lookup_soc)
        soc_lookup = interpolate_soc_from_lookup(trace.dVdQ, lookup_dv, lookup_soc)
        trace.soc_lookup_pct = soc_lookup
        if comparison_trace is not None:
            try:
                comp_lookup = interpolate_soc_from_lookup(comparison_trace.dVdQ, lookup_dv, lookup_soc)
            except Exception as exc:  # safeguard against shape issues
                warnings.warn(f"Failed to compute lookup SOC for sliding trace: {exc}")
                comp_lookup = None
            if comp_lookup is not None:
                comparison_trace.soc_lookup_pct = comp_lookup

    if args.plot_path:
        plot_path = Path(args.plot_path)
    else:
        plot_path = output_parent / f"{base_stem}{cell_suffix}.dvdq_time.png"
    title = f"dV/dQ vs time ({base_stem}{cell_suffix})"
    save_dvdq_plot(
        trace,
        plot_path,
        title=title,
        lookup_curve=lookup_curve,
        comparison_trace=None,
        avg_window_sec=avg_window_sec,
        stride_sec=avg_window_sec,
    )
    print(f"Saved block-window dV/dQ plot to: {plot_path}")

    if compare_sliding and comparison_trace is not None:
        sliding_path = plot_path.with_name(f"{plot_path.stem}.sliding{plot_path.suffix}")
        sliding_title = f"Sliding dV/dQ vs time ({base_stem}{cell_suffix})"
        save_dvdq_plot(
            comparison_trace,
            sliding_path,
            title=sliding_title,
            lookup_curve=lookup_curve,
            comparison_trace=None,
            avg_window_sec=avg_window_sec,
            stride_sec=sliding_stride_sec,
        )
        print(f"Saved sliding-window dV/dQ plot to: {sliding_path}")
DEFAULT_SLIDING_STRIDE_SEC: float = 0.1
DEFAULT_SLIDING_DQ_SOURCE: str = "auto"
