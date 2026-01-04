"""
Bridge helpers to run dvdqaigo's hybrid SOC pipeline inside RackEye reports.

This module tries to locate the sibling `dvdqAlgo` project, import
`hybrid_soc_optimizer`, execute the hybrid SOC analysis on the same RackEye
logs (AuxDataLogs + CellVoltageLogs), and return an embeddable HTML section.
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import math
import tempfile
import shutil
import pandas as pd
from .common import cell_color


def _local_dvdq_root() -> Path:
    """Return the vendored dvdqAlgo bundle path inside RackEye."""
    return Path(__file__).resolve().parent / "dvdq_algo"


def _locate_dvdq_algo() -> Optional[Path]:
    """Prefer the bundled dvdqAlgo; fall back to legacy sibling search."""
    vendored = _local_dvdq_root()
    if (vendored / "hybrid_soc_optimizer.py").exists():
        return vendored

    here = Path(__file__).resolve().parent
    meipass = Path(getattr(sys, "_MEIPASS", here)).resolve()
    candidates = [
        here.parent / "dvdqAlgo",
        here.parent.parent / "dvdqAlgo",
        here.parent / ".." / "dvdqAlgo",
        meipass / "dvdqAlgo",
    ]
    for cand in candidates:
        cand = cand.resolve()
        if (cand / "hybrid_soc_optimizer.py").exists():
            return cand
    return None


def _import_hybrid_module(dvdq_root: Path):
    """Import hybrid_soc_optimizer, preferring the vendored package."""
    try:
        from .dvdq_algo import hybrid_soc_optimizer as hso  # type: ignore

        return hso
    except Exception:
        pass
    if str(dvdq_root) not in sys.path:
        sys.path.insert(0, str(dvdq_root))
    import importlib

    return importlib.import_module("hybrid_soc_optimizer")


def _filter_results_by_window(
    results: Dict[int, object],
    time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]],
) -> Dict[int, object]:
    """Slice cached Hybrid SOC results by a time window, returning shallow copies.
    If filtering yields empty, fall back to original results to avoid loss."""
    if not time_window:
        return results
    start_ts, end_ts = time_window
    if start_ts is None and end_ts is None:
        return results

    class _HybridResultView:
        def __init__(self, data: pd.DataFrame, activation_indices):
            self.data = data
            self.activation_indices = activation_indices

    out: Dict[int, object] = {}
    for cell, res in results.items():
        df = getattr(res, "data", None)
        if df is None or not isinstance(df, pd.DataFrame):
            continue
        df_f = df.copy()
        if start_ts is not None:
            try:
                df_f = df_f[pd.to_datetime(df_f.get("Timestamp", df_f["_Time"] if "_Time" in df_f.columns else df_f.index), errors="coerce") >= pd.to_datetime(start_ts)]
            except Exception:
                pass
        if end_ts is not None:
            try:
                df_f = df_f[pd.to_datetime(df_f.get("Timestamp", df_f["_Time"] if "_Time" in df_f.columns else df_f.index), errors="coerce") <= pd.to_datetime(end_ts)]
            except Exception:
                pass
        if df_f.empty:
            continue
        out[cell] = _HybridResultView(df_f, getattr(res, "activation_indices", None))
    return out or results


def _read_b64(path: Path) -> Optional[str]:
    try:
        return base64.b64encode(path.read_bytes()).decode("ascii")
    except Exception:
        return None


def _save_hybrid_overlay(
    results: Dict[int, object],
    params,
    out_path: Path,
    events: Optional[pd.DataFrame] = None,
    eval_points: Optional[Dict[int, Tuple[object, float]]] = None,
    max_cell: Optional[int] = None,
    min_cell: Optional[int] = None,
) -> Optional[Path]:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return None
    if not results:
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(10, 5))
    x_is_time = False
    time_axis = None
    for idx, (cell, res) in enumerate(sorted(results.items(), key=lambda kv: kv[0])):
        try:
            df = res.data.sort_values("Time(s)")
            if "Timestamp" in df.columns and df["Timestamp"].notna().any():
                x = pd.to_datetime(df["Timestamp"])
                x_is_time = True
                time_axis = x
            else:
                x = df["Time(s)"] / 3600.0
            color = cell_color(cell)
            ax.plot(x, df["SOC_hybrid(%)"], linewidth=0.8, alpha=0.9, color=color, label=f"Cell{cell:02d}")
        except Exception:
            continue
    if isinstance(events, pd.DataFrame) and len(events):
        try:
            ev = events.copy()
            ev["time"] = pd.to_datetime(ev.get("time"), errors="coerce")
            ev = ev.dropna(subset=["time"])
            if len(ev):
                if x_is_time and time_axis is not None:
                    times_x = ev["time"]
                else:
                    t0 = min(ev["time"])
                    times_x = (ev["time"] - t0).dt.total_seconds() / 3600.0
                label_map = {
                    "charge_start": "充电开始",
                    "charge_end": "充电结束",
                    "charge_interrupt": "充电中断",
                    "charge_resume": "充电继续",
                    "discharge_start": "放电开始",
                    "discharge_end": "放电结束",
                    "discharge_interrupt": "放电中断",
                    "discharge_resume": "放电继续",
                    "power_on_failure": "上电失败",
                }
                level_cycle = [1, -1, 1, -1]
                li = 0
                prev_t = None
                y_min, y_max = ax.get_ylim()
                yr = max(1e-6, y_max - y_min)
                for (idx_ev, row), t_x in zip(ev.iterrows(), times_x):
                    et = str(row.get("event_type", ""))
                    label = label_map.get(et, et or "事件")
                    if not x_is_time:
                        if prev_t is not None and abs(t_x - prev_t) < 1e-4:
                            li = (li + 1) % len(level_cycle)
                        else:
                            li = 0
                    else:
                        if prev_t is not None and abs((t_x - prev_t).total_seconds()) < 1.0:
                            li = (li + 1) % len(level_cycle)
                        else:
                            li = 0
                    prev_t = t_x
                    ax.axvline(t_x, linestyle="--", linewidth=0.9, color="#666666", alpha=0.8)
                    va = "bottom" if level_cycle[li] >= 0 else "top"
                    ha = "right" if (li % 2 == 0) else "left"
                    y_text = y_max + 0.05 * yr * level_cycle[li]
                    ax.text(t_x, y_text, label, rotation=90, va=va, ha=ha, fontsize=8)
        except Exception:
            pass
    # annotate max/min at eval point if provided
    if eval_points and (max_cell is not None or min_cell is not None):
        try:
            for cell_id, color in ((max_cell, "#d62728"), (min_cell, "#1f77b4")):
                if cell_id is None or cell_id not in eval_points:
                    continue
                x_pt, y_pt = eval_points[cell_id]
                ax.scatter([x_pt], [y_pt], color=color, zorder=5)
                ax.text(
                    x_pt,
                    y_pt,
                    f"Cell{cell_id} {y_pt:.2f}%",
                    fontsize=8,
                    color=color,
                    ha="left",
                    va="bottom",
                )
        except Exception:
            pass
    ax.set_xlabel("Time" if x_is_time else "Time (h)")
    ax.set_ylabel("Hybrid SOC (%)")
    ax.set_ylim(params.soc_clip_min, params.soc_clip_max)
    ax.grid(alpha=0.3)
    if len(results) <= 12:
        ax.legend(loc="upper right", fontsize=8, ncol=2)
    fig.tight_layout()
    try:
        fig.savefig(out_path, dpi=160)
        plt.close(fig)
        return out_path
    except Exception:
        plt.close(fig)
        return None


def _build_hybrid_overlay_b64(
    results: Dict[int, object],
    params,
    events: Optional[pd.DataFrame] = None,
    eval_points: Optional[Dict[int, Tuple[object, float]]] = None,
    max_cell: Optional[int] = None,
    min_cell: Optional[int] = None,
) -> Optional[str]:
    """Render overlay to base64 without touching disk (fallback when file missing)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import io
    except Exception:
        return None
    if not results:
        return None
    fig, ax = plt.subplots(figsize=(10, 5))
    x_is_time = False
    for cell, res in sorted(results.items(), key=lambda kv: kv[0]):
        try:
            df = res.data.sort_values("Time(s)")
            if "Timestamp" in df.columns and df["Timestamp"].notna().any():
                x = pd.to_datetime(df["Timestamp"])
                x_is_time = True
            else:
                x = df["Time(s)"] / 3600.0
            color = cell_color(cell)
            ax.plot(x, df["SOC_hybrid(%)"], linewidth=0.8, alpha=0.9, color=color, label=f"Cell{cell:02d}")
        except Exception:
            continue
    if isinstance(events, pd.DataFrame) and len(events):
        try:
            ev = events.copy()
            ev["time"] = pd.to_datetime(ev.get("time"), errors="coerce")
            ev = ev.dropna(subset=["time"])
            if len(ev):
                times_x = ev["time"] if x_is_time else (ev["time"] - ev["time"].min()).dt.total_seconds() / 3600.0
                label_map = {
                    "charge_start": "充电开始",
                    "charge_end": "充电结束",
                    "charge_interrupt": "充电中断",
                    "charge_resume": "充电继续",
                    "discharge_start": "放电开始",
                    "discharge_end": "放电结束",
                    "discharge_interrupt": "放电中断",
                    "discharge_resume": "放电继续",
                    "power_on_failure": "上电失败",
                }
                level_cycle = [1, -1, 1, -1]
                li = 0
                prev_t = None
                y_min, y_max = ax.get_ylim()
                yr = max(1e-6, y_max - y_min)
                for (_, row), t_x in zip(ev.iterrows(), times_x):
                    et = str(row.get("event_type", ""))
                    label = label_map.get(et, et or "事件")
                    if not x_is_time:
                        if prev_t is not None and abs(t_x - prev_t) < 1e-4:
                            li = (li + 1) % len(level_cycle)
                        else:
                            li = 0
                    else:
                        if prev_t is not None and abs((t_x - prev_t).total_seconds()) < 1.0:
                            li = (li + 1) % len(level_cycle)
                        else:
                            li = 0
                    prev_t = t_x
                    ax.axvline(t_x, linestyle="--", linewidth=0.9, color="#666666", alpha=0.8)
                    va = "bottom" if level_cycle[li] >= 0 else "top"
                    ha = "right" if (li % 2 == 0) else "left"
                    y_text = y_max + 0.05 * yr * level_cycle[li]
                    ax.text(t_x, y_text, label, rotation=90, va=va, ha=ha, fontsize=8)
        except Exception:
            pass
    if eval_points and (max_cell is not None or min_cell is not None):
        try:
            for cell_id, color in ((max_cell, "#d62728"), (min_cell, "#1f77b4")):
                if cell_id is None or cell_id not in eval_points:
                    continue
                x_pt, y_pt = eval_points[cell_id]
                ax.scatter([x_pt], [y_pt], color=color, zorder=5)
                ax.text(
                    x_pt,
                    y_pt,
                    f"Cell{cell_id} {y_pt:.2f}%",
                    fontsize=8,
                    color=color,
                    ha="left",
                    va="bottom",
                )
        except Exception:
            pass
    ax.set_xlabel("Time" if x_is_time else "Time (h)")
    ax.set_ylabel("Hybrid SOC (%)")
    ax.set_ylim(params.soc_clip_min, params.soc_clip_max)
    ax.grid(alpha=0.3)
    if len(results) <= 12:
        ax.legend(loc="upper right", fontsize=8, ncol=2)
    fig.tight_layout()
    try:
        buf = io.BytesIO()
        fig.savefig(buf, format="png", bbox_inches="tight", dpi=160)
        plt.close(fig)
        buf.seek(0)
        return base64.b64encode(buf.read()).decode("ascii")
    except Exception:
        plt.close(fig)
        return None


def _layout_columns() -> List[List[int]]:
    left_even = [50, 48, 46, 44, 42, 40, 38, 36]
    left_odd = [49, 47, 45, 43, 41, 39, 37, 35]
    center_even = [18, 20, 22, 24, 26, 28, 30, 32, 34]
    center_odd = [17, 19, 21, 23, 25, 27, 29, 31, 33]
    right_even = [16, 14, 12, 10, 8, 6, 4, 2]
    right_odd = [15, 13, 11, 9, 7, 5, 3, 1]
    return [left_even, left_odd, center_even, center_odd, right_even, right_odd]


def _plot_soc_layout(
    soc_map: Dict[int, float],
    title: str,
    out_path: Path,
    valid_cells: Optional[set[int]] = None,
) -> Optional[Path]:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import colors as mcolors
    except Exception:
        return None
    cols = _layout_columns()
    col_heights = [len(col) for col in cols]
    max_rows = max(col_heights)
    cell_w = cell_h = 1.0
    pad_x = pad_y = 0.2
    fig_w = 6 * (cell_w + pad_x) + 1.2
    fig_h = max_rows * (cell_h + pad_y) + 1.0
    fig = plt.figure(figsize=(fig_w, fig_h), dpi=160)
    ax = plt.gca()
    ax.set_aspect("equal")
    ax.set_xlim(0, 6 * (cell_w + pad_x))
    ax.set_ylim(0, max_rows * (cell_h + pad_y))
    ax.invert_yaxis()
    ax.axis("off")

    vals = [v for v in soc_map.values() if pd.notna(v)]
    if vals:
        vmin = max(0.0, min(vals))
        vmax = min(100.0, max(vals))
        if vmin == vmax:
            vmin = max(0.0, vmin - 1.0)
            vmax = min(100.0, vmax + 1.0)
    else:
        vmin, vmax = 0.0, 100.0
    norm = mcolors.Normalize(vmin=vmin, vmax=vmax)
    cmap = plt.get_cmap("viridis", 256)

    for ci, col in enumerate(cols):
        for ri, cell_id in enumerate(col):
            x = ci * (cell_w + pad_x)
            y = ri * (cell_h + pad_y)
            val = soc_map.get(cell_id, float("nan"))
            if valid_cells is not None and cell_id not in valid_cells:
                val = float("nan")
            color = cmap(norm(val)) if pd.notna(val) else (0.9, 0.9, 0.9, 1.0)
            rect = plt.Rectangle((x, y), cell_w, cell_h, facecolor=color, edgecolor="black", linewidth=0.8)
            ax.add_patch(rect)
            label = f"#{cell_id}\n{val:.1f}%" if pd.notna(val) else f"#{cell_id}\n--"
            ax.text(x + cell_w / 2, y + cell_h / 2, label, ha="center", va="center", fontsize=8)

    mappable = plt.cm.ScalarMappable(norm=norm, cmap=cmap)
    cbar = plt.colorbar(mappable, ax=ax, fraction=0.025, pad=0.04)
    cbar.set_label("SOC (%)", rotation=90)
    plt.title(title)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fig.tight_layout()
        fig.savefig(out_path, dpi=160, bbox_inches="tight")
        plt.close(fig)
        return out_path
    except Exception:
        plt.close(fig)
        return None


def _plot_soc_hist(values: List[float], title: str, out_path: Path) -> Optional[Path]:
    """Plot SOC histogram with a normal curve overlay."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
        from scipy.stats import norm
    except Exception:
        return None
    if not values:
        return None
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(6, 3.2), dpi=150)
    bins = min(30, max(12, int(np.ceil(np.sqrt(arr.size) * 1.5))))
    ax.hist(arr, bins=bins, density=True, alpha=0.65, color="#1f77b4", edgecolor="white")
    mu = float(np.mean(arr))
    sigma = float(np.std(arr)) if arr.size > 1 else 0.0
    if sigma > 0:
        x_min = min(arr.min(), mu - 3 * sigma)
        x_max = max(arr.max(), mu + 3 * sigma)
        x = np.linspace(x_min, x_max, 200)
        ax.plot(x, norm.pdf(x, mu, sigma), color="#d62728", linewidth=1.5, label="Normal fit")
        ax.legend(loc="upper right", fontsize=8)
    ax.set_title(title)
    ax.set_xlabel("SOC (%)")
    ax.set_ylabel("Density")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    try:
        fig.savefig(out_path, bbox_inches="tight")
        plt.close(fig)
        return out_path
    except Exception:
        plt.close(fig)
        return None


def run_hybrid_section(
    logs_root: Path,
    out_dir: Path,
    cell_list: Optional[str] = None,
    max_preview: int = 1,
    events: Optional[pd.DataFrame] = None,
    time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None,
) -> Optional[Dict[str, object]]:
    return run_hybrid_section_with_opts(logs_root, out_dir, cell_list, max_preview, events, cleanup=False, time_window=time_window)


def run_hybrid_section_with_opts(
    logs_root: Path,
    out_dir: Path,
    cell_list: Optional[str] = None,
    max_preview: int = 1,
    events: Optional[pd.DataFrame] = None,
    cleanup: bool = False,
    time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None,
    lite: bool = False,
    with_cache: bool = False,
) -> Optional[Dict[str, object]]:
    """
    Execute dvdqaigo's hybrid SOC pipeline and return an HTML section dict.

    Returns a dict with keys: styles (list[str]), body (str).
    On failure, returns a minimal note section instead of raising.
    """
    logs_root = Path(logs_root)
    out_dir = Path(out_dir)
    tmp_dir: Optional[Path] = None
    if cleanup:
        tmp_dir = Path(tempfile.mkdtemp(prefix="hybrid_soc_", dir=out_dir.parent))
        out_dir = tmp_dir
    else:
        out_dir.mkdir(parents=True, exist_ok=True)

    try:
        dvdq_root = _locate_dvdq_algo()
        if dvdq_root is None:
            return {
                "styles": [],
                "body": "<div class='card'><h2>Hybrid SOC</h2><p class='note'>未找到 dvdqAlgo 目录，跳过 Hybrid SOC 分析。</p></div>",
            }

        try:
            hso = _import_hybrid_module(dvdq_root)
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "styles": [],
                "body": f"<div class='card'><h2>Hybrid SOC</h2><p class='note'>导入 hybrid_soc_optimizer 失败：{exc}</p></div>",
            }

        lookup_path = dvdq_root / "dVdQ_SOC_lookup.csv"
        try:
            lookup_curve = hso.load_soc_lookup_table(lookup_path)
        except Exception as exc:  # pragma: no cover - defensive
            return {
                "styles": [],
                "body": f"<div class='card'><h2>Hybrid SOC</h2><p class='note'>无法加载 dVdQ→SOC 查表：{exc}</p></div>",
            }

        # Resolve optional cell list
        cell_indices: Optional[List[int]] = None
        if cell_list and cell_list.strip().lower() != "auto":
            try:
                cell_indices = hso.parse_cell_indices(cell_list)
            except Exception:
                cell_indices = None

        base_cfg = hso.DVdQConfig(
            Q_rated_Ah=133.0,
            t_record_sec=0.0,
            t_win_min=2.0,
            dVdQ_tolerance=0.0,
        )
        base_cfg_dvdq = hso.DVdQConfig(
            Q_rated_Ah=133.0,
            t_record_sec=0.0,
            t_win_min=2.0,  # 恢复平滑窗口，避免 dV/dQ 过于杂乱
            dVdQ_tolerance=0.0,
        )
        params = hso.HybridSOCParams()

        # Lite 模式：跳过大批量图/Excel/CSV，仅为报告内生成所需内容
        plots_dir = None if lite else out_dir / "hybrid_plots"
        hybrid_csv = None if lite else out_dir / f"{logs_root.name}_hybrid_soc.csv"
        hybrid_excel = None if lite else out_dir / f"{logs_root.name}_hybrid_soc.xlsx"
        overlay_path = None if lite else out_dir / f"{logs_root.name}_hybrid_overlay.png"
        soc_layout_path = out_dir / f"{logs_root.name}_hybrid_soc_layout.png"
        soc_hist_path = out_dir / f"{logs_root.name}_hybrid_soc_hist.png"

        raw_source_obj: object = logs_root
        if time_window is not None:
            try:
                df_pack = hso.build_pack_dataframe_from_logs(logs_root)
                start_ts, end_ts = time_window
                if ("Timestamp" in df_pack.columns or "_Time" in df_pack.columns) and (start_ts is not None or end_ts is not None):
                    ts_series = pd.to_datetime(df_pack["Timestamp"] if "Timestamp" in df_pack.columns else df_pack["_Time"], errors="coerce")
                    mask = pd.Series(True, index=df_pack.index)
                    if start_ts is not None:
                        mask &= ts_series >= pd.to_datetime(start_ts)
                    if end_ts is not None:
                        mask &= ts_series <= pd.to_datetime(end_ts)
                    df_pack = df_pack.loc[mask].copy()
                raw_source_obj = df_pack
            except Exception:
                raw_source_obj = logs_root

        freeze_windows = []
        if isinstance(events, pd.DataFrame) and len(events):
            ev_tmp = events.copy()
            ev_tmp["time"] = pd.to_datetime(ev_tmp.get("time"), errors="coerce")
            de_all = ev_tmp[ev_tmp["event_type"] == "discharge_end"].copy()
            de_all["time"] = pd.to_datetime(de_all["time"], errors="coerce")
            de_all = de_all.dropna(subset=["time"]).sort_values("time")
            if len(de_all):
                start_resume = ev_tmp[
                    ev_tmp["event_type"].isin(["charge_start", "discharge_start", "charge_resume", "discharge_resume"])
                ].copy()
                start_resume["time"] = pd.to_datetime(start_resume["time"], errors="coerce")
                start_resume = start_resume.dropna(subset=["time"]).sort_values("time")
                sr_times = list(start_resume["time"])
                for t_de in de_all["time"]:
                    release_t = None
                    for t_sr in sr_times:
                        if t_sr > t_de:
                            release_t = t_sr
                            break
                    freeze_windows.append((t_de, release_t))

        try:
            results = hso.process_cells_with_hybrid_soc(
                raw_source=raw_source_obj,
                cell_indices=cell_indices or [],
                step_type="Discharge",
                base_cfg=base_cfg,
                lookup_curve=lookup_curve,
                params=params,
                excel_path=hybrid_excel,
                plots_dir=plots_dir,
                plot_mode="overlay",
                hybrid_csv_path=hybrid_csv,
                voltage_scale=None,
                freeze_windows=freeze_windows or None,
            )

            # Determine eval time and per-cell eval SOC (for annotations/stats)
            t_eval: Optional[pd.Timestamp] = None
            if isinstance(events, pd.DataFrame) and len(events):
                ev_tmp = events.copy()
                ev_tmp["time"] = pd.to_datetime(ev_tmp.get("time"), errors="coerce")
                de = ev_tmp[ev_tmp["event_type"] == "discharge_end"]["time"].dropna()
                if len(de):
                    t_eval = pd.to_datetime(de.iloc[-1])
            eval_points: Dict[int, Tuple[object, float]] = {}
            soc_latest: Dict[int, float] = {}
            sample_times: Dict[int, pd.Timestamp] = {}
            for cell, res in results.items():
                try:
                    df_cell = res.data.sort_values("Time(s)")
                    soc_series = pd.to_numeric(df_cell["SOC_hybrid(%)"], errors="coerce")
                    ts_series = pd.to_datetime(df_cell["Timestamp"], errors="coerce") if "Timestamp" in df_cell.columns else None
                    ts_sel = None
                    if t_eval is not None and ts_series is not None and ts_series.notna().any():
                        idx = (ts_series - t_eval).abs().idxmin()
                        y_val = float(soc_series.loc[idx])
                        ts_sel = ts_series.loc[idx]
                        x_val = ts_sel
                    else:
                        y_val = float(soc_series.dropna().iloc[-1])
                        if ts_series is not None and ts_series.notna().any():
                            ts_sel = ts_series.dropna().iloc[-1]
                            x_val = ts_sel
                        else:
                            x_val = df_cell["Time(s)"].iloc[-1] / 3600.0
                    eval_points[cell] = (x_val, y_val)
                    soc_latest[cell] = y_val
                    if ts_sel is None and t_eval is not None:
                        ts_sel = t_eval
                    ts_parsed = pd.to_datetime(ts_sel, errors="coerce")
                    if ts_parsed is not None and not pd.isna(ts_parsed):
                        sample_times[cell] = ts_parsed
                except Exception:
                    continue
            max_cell = max(soc_latest, key=soc_latest.get) if soc_latest else None
            min_cell = min(soc_latest, key=soc_latest.get) if soc_latest else None

            # Also generate legacy dV/dQ artifacts (includes <base>.cells_dvdq.png)
            try:
                dvdq_cells: List[int] = sorted(results.keys())
                if not dvdq_cells and cell_indices:
                    dvdq_cells = cell_indices
                raw_for_export = raw_source_obj
                if isinstance(raw_source_obj, (str, Path)) and Path(raw_source_obj).is_dir():
                    try:
                        raw_for_export = hso.build_pack_dataframe_from_logs(raw_source_obj)
                    except Exception:
                        raw_for_export = raw_source_obj
                hso.export_legacy_dvdq_artifacts(
                    raw_source=raw_for_export,
                    cell_indices=dvdq_cells or [],
                    step_type="Discharge",
                    base_cfg=base_cfg_dvdq,
                    lookup_path=lookup_path,
                    result_dir=out_dir,
                    base_name=logs_root.name,
                    voltage_scale=None,
                    compare_sliding=False,
                    events=events,
                )
            except Exception:
                pass
            # Backup overlay built from hybrid SOC if dvdq plot fails later
            if overlay_path is not None:
                _save_hybrid_overlay(
                    results,
                    params,
                    overlay_path,
                    events=events,
                    eval_points=eval_points,
                    max_cell=max_cell,
                    min_cell=min_cell,
                )
            active_cells = set(soc_latest.keys())
            _plot_soc_layout(soc_latest, "Hybrid SOC 分布（末尾样本）", soc_layout_path, valid_cells=active_cells)
            _plot_soc_hist(list(soc_latest.values()), "Hybrid SOC 分布直方图（末尾样本）", soc_hist_path)
        except Exception as exc:
            return {
                "styles": [],
                "body": f"<div class='card'><h2>Hybrid SOC</h2><p class='note'>Hybrid SOC 计算失败：{exc}</p></div>",
            }

        # Build a compact summary table
        rows: List[str] = []
        for cell, res in sorted(results.items(), key=lambda kv: kv[0]):
            df = res.data
            try:
                final_hybrid = float(df["SOC_hybrid(%)"].dropna().iloc[-1])
            except Exception:
                final_hybrid = float("nan")
            final_sys = float("nan")
            for sys_col in ("SystemSOC_raw(%)", "SystemSOC_avg(%)", "SystemSOC_initial(%)"):
                if sys_col in df.columns:
                    series = df[sys_col].dropna()
                    if len(series):
                        try:
                            final_sys = float(series.iloc[-1])
                            break
                        except Exception:
                            continue
            rows.append(
                "<tr>"
                f"<td>{cell}</td>"
                f"<td>{len(res.activation_indices)}</td>"
                f"<td>{final_hybrid:.2f}</td>"
                f"<td>{final_sys:.2f}</td>"
                "</tr>"
            )

        table_html = """
        <table class='simple'>
          <thead><tr><th>Cell</th><th>激活次数</th><th>最终 Hybrid SOC(%)</th><th>末尾系统 SOC(%)</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>
        """.format(rows="".join(rows))

        # Preview a handful of overlay plots
        previews: List[str] = []
        if plots_dir is not None:
            try:
                for idx, img_path in enumerate(sorted(plots_dir.glob("cell*_hybrid_soc.png"))):
                    if idx >= max_preview:
                        break
                    b64 = _read_b64(img_path)
                    if not b64:
                        continue
                    previews.append(
                        f"<div class='hyb-preview'><div class='caption'>{img_path.stem}</div>"
                        f"<img class='hyb-img' src='data:image/png;base64,{b64}' alt='{img_path.stem}'/></div>"
                    )
            except Exception:
                previews = []

        note = (
            "混合 SOC：以系统 SOC 初始化，默认 2 分钟平滑窗口，dV/dQ 检测滑窗 5 点，"
            "未触发 dV/dQ 时跟随系统 SOC 的增减（不再单独库伦积分），满足持续下降且 SOC_lookup<40% 时切换 dV/dQ 估计，"
            "若放电结束附近 dV/dQ 跳变停止下降，则锁定当下 Hybrid SOC，等待后续放电/充电开始或继续事件后再恢复系统 SOC 跟随；"
            "其他时间依旧按系统 SOC 跟随。"
        )
        body_parts = [
            "<div class='card'><h2>Hybrid SOC（dV/dQ + 系统 SOC 跟随）</h2>",
            f"<p class='note'>{note}</p>",
            table_html,
        ]
        if previews:
            body_parts.append("<div class='hyb-grid'>" + "".join(previews) + "</div>")

        # Legacy dV/dQ overlay (from dvdqaigo exports)
        # Always展示 dV/dQ 叠加图，即便是 lite 模式（计算已在前面完成，可直接复用）
        dvdq_plot = out_dir / f"{logs_root.name}.cells_dvdq.png"
        if not dvdq_plot.exists():
            # best effort retry with auto-detected cells
            try:
                raw_for_export = raw_source_obj
                if isinstance(raw_source_obj, (str, Path)) and Path(raw_source_obj).is_dir():
                    try:
                        raw_for_export = hso.build_pack_dataframe_from_logs(raw_source_obj)
                    except Exception:
                        raw_for_export = raw_source_obj
                hso.export_legacy_dvdq_artifacts(
                    raw_source=raw_for_export,
                    cell_indices=[],
                    step_type="Discharge",
                    base_cfg=base_cfg_dvdq,
                    lookup_path=lookup_path,
                    result_dir=out_dir,
                    base_name=logs_root.name,
                    voltage_scale=None,
                    compare_sliding=False,
                    events=events,
                )
            except Exception:
                pass
        dvdq_img_b64 = _read_b64(dvdq_plot)
        if dvdq_img_b64:
            body_parts.append(
                "<div class='card'><h3>dV/dQ 叠加示意</h3>"
                f"<p class='note'>来自 dvdqaigo 导出（{dvdq_plot.name}）。</p>"
                f"<img src='data:image/png;base64,{dvdq_img_b64}' alt='dVdQ overlay' style='max-width:960px'>"
                "</div>"
            )

        # 代表电芯的 dV/dQ 随时间曲线（若存在）
        dvdq_time_plot = out_dir / f"{logs_root.name}.cell1.dvdq_time.png"
        if not dvdq_time_plot.exists():
            # 若遗漏，则尝试再导出一次
            try:
                raw_for_export = raw_source_obj
                if isinstance(raw_source_obj, (str, Path)) and Path(raw_source_obj).is_dir():
                    try:
                        raw_for_export = hso.build_pack_dataframe_from_logs(raw_source_obj)
                    except Exception:
                        raw_for_export = raw_source_obj
                hso.export_legacy_dvdq_artifacts(
                    raw_source=raw_for_export,
                    cell_indices=[],
                    step_type="Discharge",
                    base_cfg=base_cfg_dvdq,
                    lookup_path=lookup_path,
                    result_dir=out_dir,
                    base_name=logs_root.name,
                    voltage_scale=None,
                    compare_sliding=False,
                    events=events,
                )
            except Exception:
                pass
        dvdq_time_b64 = _read_b64(dvdq_time_plot)
        if dvdq_time_b64:
            body_parts.append(
                "<div class='card'><h3>dV/dQ 随时间曲线（代表电芯）</h3>"
                f"<p class='note'>代表电芯 dV/dQ 及 SOC 覆盖，反映充放电过程中的导数变化。</p>"
                f"<img src='data:image/png;base64,{dvdq_time_b64}' alt='dVdQ vs time' style='max-width:960px'>"
                "</div>"
            )

        overlay_b64 = _read_b64(overlay_path) if overlay_path is not None else None
        if not overlay_b64:
            overlay_b64 = _build_hybrid_overlay_b64(
                results,
                params,
                events=events,
                eval_points=eval_points,
                max_cell=max_cell,
                min_cell=min_cell,
            )
        if overlay_b64:
            body_parts.append(
                "<div class='card'><h3>Hybrid SOC 叠加示意</h3>"
                f"<p class='note'>无论 dV/dQ 是否生成，均提供 Hybrid SOC 叠加（若 dV/dQ 缺失则作为替代）。</p>"
                f"<img src='data:image/png;base64,{overlay_b64}' alt='Hybrid SOC overlay' style='max-width:960px'>"
                "</div>"
            )
        soc_layout_b64 = _read_b64(soc_layout_path)
        if soc_layout_b64:
            body_parts.append(
                "<div class='card'><h3>Hybrid SOC 分布（末尾样本）</h3>"
                "<p class='note'>沿用温度报告的电芯布置，展示末尾 Hybrid SOC，灰色代表缺失。</p>"
                f"<img src='data:image/png;base64,{soc_layout_b64}' alt='Hybrid SOC layout' style='max-width:960px'>"
                "</div>"
            )
        soc_hist_b64 = _read_b64(soc_hist_path)
        if soc_hist_b64:
            body_parts.append(
                "<div class='card'><h3>Hybrid SOC 分布直方图（末尾样本）</h3>"
                "<p class='note'>柱状分布叠加正态拟合曲线。</p>"
                f"<img src='data:image/png;base64,{soc_hist_b64}' alt='Hybrid SOC histogram' style='max-width:700px'>"
                "</div>"
            )
        if soc_latest:
            import numpy as np

            vals_arr = np.array(list(soc_latest.values()), dtype=float)
            vals_arr = vals_arr[np.isfinite(vals_arr)]
            avg_soc = float(np.mean(vals_arr)) if vals_arr.size else float("nan")
            spread = float(np.ptp(vals_arr)) if vals_arr.size else float("nan")
            bins = min(30, max(12, int(math.ceil(math.sqrt(len(vals_arr)) * 1.5)))) if vals_arr.size else 0
            rows_stats: List[str] = []
            if bins > 0:
                counts, edges = np.histogram(vals_arr, bins=bins, range=(vals_arr.min(), vals_arr.max()))
                for i in range(len(edges) - 1):
                    lo, hi = edges[i], edges[i + 1]
                    # include right edge on last bin
                    cells_in = [
                        c
                        for c, v in soc_latest.items()
                        if (v >= lo) and (v < hi or (i == len(edges) - 2 and v <= hi))
                    ]
                    rows_stats.append(
                        f"<tr><td>{lo:.1f}–{hi:.1f}%</td><td>{len(cells_in)}</td><td>{', '.join(str(c) for c in sorted(cells_in))}</td></tr>"
                    )
            stats_rows_html = "".join(rows_stats)
            std_soc = float(np.std(vals_arr)) if vals_arr.size else float("nan")
            note_stats = f"平均：{avg_soc:.2f}%，最高-最低差：{spread:.2f}%，标准差：{std_soc:.2f}%。"
            body_parts.append(
                "<div class='card'><h3>Hybrid SOC 统计（基于直方图区间，末尾样本）</h3>"
                f"<p class='note'>{note_stats}</p>"
                "<table class='simple'><thead><tr><th>区间</th><th>数量</th><th>电芯</th></tr></thead>"
                f"<tbody>{stats_rows_html}</tbody></table></div>"
            )

        if not lite and hybrid_excel is not None and hybrid_csv is not None and plots_dir is not None:
            body_parts.append(
                f"<p class='note'>详见导出的文件：{hybrid_excel.name} / {hybrid_csv.name}，图像目录：{plots_dir.name}/</p>"
            )
        else:
            body_parts.append(
                "<p class='note'>已精简 Hybrid SOC 输出：报告内包含 Hybrid SOC 与 dV/dQ 叠加图，未额外导出 Hybrid SOC Excel / CSV / 每电芯单独图。</p>"
            )
        body_parts.append("</div>")

        styles = [
            """
            .hyb-grid{display:flex;flex-wrap:wrap;gap:12px;}
            .hyb-preview{flex:1 1 320px;max-width:520px;}
            .hyb-preview img.hyb-img{max-width:500px;width:100%;height:auto;border:1px solid #ddd;padding:6px;background:#fafafa;}
            .hyb-preview .caption{font-weight:bold;margin-bottom:4px;}
            table.simple{border-collapse:collapse;}
            table.simple th,table.simple td{border:1px solid #ddd;padding:4px 8px;text-align:center;}
            table.simple thead{background:#f5f5f5;}
            """
        ]

        result: Dict[str, object] = {"styles": styles, "body": "".join(body_parts)}
        if soc_latest:
            import numpy as _np

            meta: Dict[str, object] = {}
            snapshot_vals: Dict[str, Optional[float]] = {}
            for cell, val in soc_latest.items():
                try:
                    v = float(val)
                except Exception:
                    continue
                key = str(cell)
                snapshot_vals[key] = round(v, 3) if math.isfinite(v) else None

            if snapshot_vals:
                sample_iso: Dict[str, str] = {}
                for cell, ts in sample_times.items():
                    ts_parsed = pd.to_datetime(ts, errors="coerce")
                    if ts_parsed is not None and not pd.isna(ts_parsed):
                        sample_iso[str(cell)] = ts_parsed.isoformat()
                eval_time_iso = None
                if t_eval is not None:
                    t_eval_dt = pd.to_datetime(t_eval, errors="coerce")
                    if t_eval_dt is not None and not pd.isna(t_eval_dt):
                        eval_time_iso = t_eval_dt.isoformat()
                snapshot_payload: Dict[str, object] = {"values": snapshot_vals}
                if eval_time_iso:
                    snapshot_payload["time"] = eval_time_iso
                if sample_iso:
                    snapshot_payload["sample_times"] = sample_iso
                meta["hybrid_soc_snapshot"] = snapshot_payload

            vals_arr = _np.array(list(soc_latest.values()), dtype=float)
            vals_arr = vals_arr[_np.isfinite(vals_arr)]
            if vals_arr.size:
                stats = {
                    "avg_pct": float(_np.mean(vals_arr)),
                    "std_pct": float(_np.std(vals_arr)),
                    "spread_pct": float(float(vals_arr.max() - vals_arr.min())),
                    "max_cell": int(max_cell) if max_cell is not None else None,
                    "max_pct": float(soc_latest.get(max_cell)) if max_cell in soc_latest else None,
                    "min_cell": int(min_cell) if min_cell is not None else None,
                    "min_pct": float(soc_latest.get(min_cell)) if min_cell in soc_latest else None,
                }
                meta["hybrid_soc_stats"] = stats

            if meta:
                result["meta"] = meta
        if with_cache:
            try:
                result["cache"] = {"results": results, "params": params}
            except Exception:
                pass

        return result
    finally:
        if cleanup and tmp_dir is not None:
            try:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass


def run_hybrid_section_from_cache(
    results_cache: Dict[str, object],
    out_dir: Path,
    events: Optional[pd.DataFrame] = None,
    time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None,
    lite: bool = False,
) -> Optional[Dict[str, object]]:
    """
    Build a Hybrid SOC section from cached full-run results (avoids rerunning hybrid SOC).
    Cache should come from run_hybrid_section_with_opts(..., with_cache=True).
    """
    try:
        results = results_cache.get("results") if isinstance(results_cache, dict) else None
        params = results_cache.get("params") if isinstance(results_cache, dict) else None
        if results is None or params is None:
            return None
        results = _filter_results_by_window(results, time_window)
        if not results:
            return None
    except Exception:
        return None

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    overlay_path = None if lite else out_dir / "hybrid_overlay.png"
    soc_layout_path = out_dir / "hybrid_soc_layout.png"
    soc_hist_path = out_dir / "hybrid_soc_hist.png"

    # Recompute stats/plots from sliced results
    t_eval: Optional[pd.Timestamp] = None
    if isinstance(events, pd.DataFrame) and len(events):
        try:
            ev_tmp = events.copy()
            ev_tmp["time"] = pd.to_datetime(ev_tmp.get("time"), errors="coerce")
            de = ev_tmp[ev_tmp["event_type"] == "discharge_end"]["time"].dropna()
            if len(de):
                t_eval = pd.to_datetime(de.iloc[-1])
        except Exception:
            t_eval = None
    eval_points: Dict[int, Tuple[object, float]] = {}
    soc_latest: Dict[int, float] = {}
    sample_times: Dict[int, pd.Timestamp] = {}
    for cell, res in results.items():
        try:
            df_cell = res.data.sort_values("Time(s)")
            soc_series = pd.to_numeric(df_cell["SOC_hybrid(%)"], errors="coerce")
            ts_series = pd.to_datetime(df_cell["Timestamp"], errors="coerce") if "Timestamp" in df_cell.columns else None
            ts_sel = None
            if t_eval is not None and ts_series is not None and ts_series.notna().any():
                idx = (ts_series - t_eval).abs().idxmin()
                y_val = float(soc_series.loc[idx])
                ts_sel = ts_series.loc[idx]
                x_val = ts_sel
            else:
                y_val = float(soc_series.dropna().iloc[-1])
                if ts_series is not None and ts_series.notna().any():
                    ts_sel = ts_series.dropna().iloc[-1]
                    x_val = ts_sel
                else:
                    x_val = df_cell["Time(s)"].iloc[-1] / 3600.0
            eval_points[cell] = (x_val, y_val)
            soc_latest[cell] = y_val
            if ts_sel is None and t_eval is not None:
                ts_sel = t_eval
            ts_parsed = pd.to_datetime(ts_sel, errors="coerce")
            if ts_parsed is not None and not pd.isna(ts_parsed):
                sample_times[cell] = ts_parsed
        except Exception:
            continue
    if not soc_latest:
        return None
    max_cell = max(soc_latest, key=soc_latest.get)
    min_cell = min(soc_latest, key=soc_latest.get)

    _save_hybrid_overlay(
        results,
        params,
        overlay_path,
        events=events,
        eval_points=eval_points,
        max_cell=max_cell,
        min_cell=min_cell,
    ) if overlay_path is not None else None
    active_cells = set(soc_latest.keys())
    _plot_soc_layout(soc_latest, "Hybrid SOC 分布（末尾样本）", soc_layout_path, valid_cells=active_cells)
    _plot_soc_hist(list(soc_latest.values()), "Hybrid SOC 分布直方图（末尾样本）", soc_hist_path)

    rows: List[str] = []
    for cell, res in sorted(results.items(), key=lambda kv: kv[0]):
        df = res.data
        try:
            final_hybrid = float(df["SOC_hybrid(%)"].dropna().iloc[-1])
        except Exception:
            final_hybrid = float("nan")
        final_sys = float("nan")
        for sys_col in ("SystemSOC_raw(%)", "SystemSOC_avg(%)", "SystemSOC_initial(%)"):
            if sys_col in df.columns:
                series = df[sys_col].dropna()
                if len(series):
                    try:
                        final_sys = float(series.iloc[-1])
                        break
                    except Exception:
                        continue
        rows.append(
            "<tr>"
            f"<td>{cell}</td>"
            f"<td>{len(getattr(res, 'activation_indices', []) or [])}</td>"
            f"<td>{final_hybrid:.2f}</td>"
            f"<td>{final_sys:.2f}</td>"
            "</tr>"
        )

    table_html = """
    <table class='simple'>
      <thead><tr><th>Cell</th><th>激活次数</th><th>最终 Hybrid SOC(%)</th><th>末尾系统 SOC(%)</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
    """.format(rows="".join(rows))

    body_parts = [
        "<div class='card'><h2>Hybrid SOC（缓存复用）</h2>",
        "<p class='note'>基于全程 Hybrid SOC 结果裁剪时间窗生成，避免重复计算。</p>",
        table_html,
    ]

    overlay_b64 = _read_b64(overlay_path) if overlay_path is not None else None
    if not overlay_b64:
        overlay_b64 = _build_hybrid_overlay_b64(
            results,
            params,
            events=events,
            eval_points=eval_points,
            max_cell=max_cell,
            min_cell=min_cell,
        )
    if overlay_b64:
        body_parts.append(
            "<div class='card'><h3>Hybrid SOC 叠加示意</h3>"
            "<p class='note'>由全程 Hybrid 结果裁剪时间窗生成。</p>"
            f"<img src='data:image/png;base64,{overlay_b64}' alt='Hybrid SOC overlay' style='max-width:960px'>"
            "</div>"
        )
    soc_layout_b64 = _read_b64(soc_layout_path)
    if soc_layout_b64:
        body_parts.append(
            "<div class='card'><h3>Hybrid SOC 分布（末尾样本）</h3>"
            "<p class='note'>沿用温度报告的布置，灰色代表缺失。</p>"
            f"<img src='data:image/png;base64,{soc_layout_b64}' alt='Hybrid SOC layout' style='max-width:960px'>"
            "</div>"
        )
    soc_hist_b64 = _read_b64(soc_hist_path)
    if soc_hist_b64:
        body_parts.append(
            "<div class='card'><h3>Hybrid SOC 分布直方图（末尾样本）</h3>"
            "<p class='note'>裁剪时间窗后计算直方图。</p>"
            f"<img src='data:image/png;base64,{soc_hist_b64}' alt='Hybrid SOC histogram' style='max-width:700px'>"
            "</div>"
        )
    if soc_latest:
        import numpy as np
        vals_arr = np.array(list(soc_latest.values()), dtype=float)
        vals_arr = vals_arr[np.isfinite(vals_arr)]
        avg_soc = float(np.mean(vals_arr)) if vals_arr.size else float("nan")
        spread = float(np.ptp(vals_arr)) if vals_arr.size else float("nan")
        bins = min(30, max(12, int(math.ceil(math.sqrt(len(vals_arr)) * 1.5)))) if vals_arr.size else 0
        rows_stats = []
        if bins > 0:
            counts, edges = np.histogram(vals_arr, bins=bins, range=(vals_arr.min(), vals_arr.max()))
            for i in range(len(edges) - 1):
                lo, hi = edges[i], edges[i + 1]
                cells_in = [
                    c
                    for c, v in soc_latest.items()
                    if (v >= lo) and (v < hi or (i == len(edges) - 2 and v <= hi))
                ]
                rows_stats.append(
                    f"<tr><td>{lo:.1f}–{hi:.1f}%</td><td>{len(cells_in)}</td><td>{', '.join(str(c) for c in sorted(cells_in))}</td></tr>"
                )
        std_soc = float(np.std(vals_arr)) if vals_arr.size else float("nan")
        body_parts.append(
            "<div class='card'><h3>Hybrid SOC 统计（末尾样本）</h3>"
            f"<p class='note'>平均：{avg_soc:.2f}%，最高-最低差：{spread:.2f}%，标准差：{std_soc:.2f}%。</p>"
            "<table class='simple'><thead><tr><th>区间</th><th>数量</th><th>电芯</th></tr></thead>"
            f"<tbody>{''.join(rows_stats)}</tbody></table></div>"
        )
    body_parts.append("<p class='note'>本段基于全程 Hybrid 结果复用生成，未单独导出文件。</p>")
    body_parts.append("</div>")

    styles = [
        """
        .hyb-grid{display:flex;flex-wrap:wrap;gap:12px;}
        .hyb-preview{flex:1 1 320px;max-width:520px;}
        .hyb-preview img.hyb-img{max-width:500px;width:100%;height:auto;border:1px solid #ddd;padding:6px;background:#fafafa;}
        .hyb-preview .caption{font-weight:bold;margin-bottom:4px;}
        table.simple{border-collapse:collapse;}
        table.simple th,table.simple td{border:1px solid #ddd;padding:4px 8px;text-align:center;}
        table.simple thead{background:#f5f5f5;}
        """
    ]
    return {"styles": styles, "body": "".join(body_parts)}
