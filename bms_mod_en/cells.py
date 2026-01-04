# :
#   img_deltaV_b64 = _plot_deltaV(data)
# 
#   img_deltaV_b64 = _plot_deltaV(data, res.get("deltaV_t"))

from typing import Dict, Optional, List, Tuple
import pandas as pd
import numpy as np
import re

# Import legacy implementation
from .legacy_cells_aux import (
    analyze_cell_folder,
    analyze_aux_folder_v3_style,
    _plot_cells_and_events,
)
from .legacy_cells_aux import _setup_font
from .timewarp import (
    compute_time_warp_segments,
    apply_time_warp,
    annotate_compressed_regions,
    setup_warped_time_axis,
)
import io, base64
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from .common import cell_color
from .common import cell_color


def rebuild_images_from_res(res: Dict[str, object],
                            unit_scale: float = 1e-3,
                            first_only: bool = False,
                            annotate_abnormal: bool = False) -> Dict[str, object]:
    """
    Rebuild image fields (base64) for an existing cells_res dict without re-reading CSVs.
    This is used to render an English report when the core analysis was done elsewhere.
    """
    data = res.get("data")
    cells_df = res.get("cells_df")
    cell_cols = res.get("cell_cols", [])
    events_df = res.get("events")
    abnormal = res.get("abnormal_cells", [])
    extremes = res.get("extremes", {})
    deltaV_t = res.get("deltaV_t")

    out = dict(res)
    img_cells_b64 = _plot_cells_and_events(
        data,
        cells_df,
        cell_cols,
        events_df,
        abnormal,
        extremes,
        first_only=first_only,
        annotate_abnormal=annotate_abnormal,
    )
    img_deltaV_b64 = _plot_deltaV(data, deltaV_t, events_df)
    img_cell_dev_b64 = _plot_cell_deviation(
        data, cells_df, cell_cols, events_df, baseline="median"
    )
    img_cell_dev_extremes_b64 = _plot_cell_deviation_extremes(
        data, cells_df, cell_cols, events_df, baseline="median"
    )
    img_cell_voltage_extremes_b64 = _plot_cell_voltage_extremes(
        data, cells_df, cell_cols, events_df
    )
    img_cell_dev_abs_extremes_b64 = _plot_cell_deviation_abs_extremes(
        data, cells_df, cell_cols, events_df, baseline="median"
    )
    out.update({
        "img_cells_b64": img_cells_b64,
        "img_deltaV_b64": img_deltaV_b64,
        "img_cell_dev_b64": img_cell_dev_b64,
        "cell_dev_baseline": "median",
        "img_cell_dev_extremes_b64": img_cell_dev_extremes_b64,
        "img_cell_voltage_extremes_b64": img_cell_voltage_extremes_b64,
        "img_cell_dev_abs_extremes_b64": img_cell_dev_abs_extremes_b64,
    })
    return out

def analyze_cells(cells_dir: str,
                  unit_scale: float = 1e-3,
                  first_only: bool = False,
                  annotate_abnormal: bool = False,
                  time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None) -> Dict[str, object]:
    """
    Wrap legacy `analyze_cell_folder` and also render images used in reports.

    Returns a dict with everything from analyze_cell_folder plus:
      - img_cells_b64
      - img_deltaV_b64
      - img_cell_dev_b64
    """
    res = analyze_cell_folder(cells_dir, unit_scale=unit_scale, out_csv=None, time_window=time_window)
    data        = res.get("data")
    cells_df    = res.get("cells_df")
    cell_cols   = res.get("cell_cols", [])
    events_df   = res.get("events")
    abnormal    = res.get("abnormal_cells", [])
    extremes    = res.get("extremes", {})

    img_cells_b64 = _plot_cells_and_events(data, cells_df, cell_cols, events_df, abnormal,
                                           extremes, first_only=first_only,
                                           annotate_abnormal=annotate_abnormal)
    img_deltaV_b64 = _plot_deltaV(data, res.get("deltaV_t"), events_df)
    img_cell_dev_b64 = _plot_cell_deviation(
        data, cells_df, cell_cols, events_df, baseline="median"
    )
    img_cell_dev_extremes_b64 = _plot_cell_deviation_extremes(
        data, cells_df, cell_cols, events_df, baseline="median"
    )
    img_cell_voltage_extremes_b64 = _plot_cell_voltage_extremes(
        data, cells_df, cell_cols, events_df
    )
    img_cell_dev_abs_extremes_b64 = _plot_cell_deviation_abs_extremes(
        data, cells_df, cell_cols, events_df, baseline="median"
    )

    out = dict(res)
    out["img_cells_b64"] = img_cells_b64
    out["img_deltaV_b64"] = img_deltaV_b64
    out["img_cell_dev_b64"] = img_cell_dev_b64
    out["cell_dev_baseline"] = "median"
    out["img_cell_dev_extremes_b64"] = img_cell_dev_extremes_b64
    out["img_cell_voltage_extremes_b64"] = img_cell_voltage_extremes_b64
    out["img_cell_dev_abs_extremes_b64"] = img_cell_dev_abs_extremes_b64
    # Enrich events with Top5/Bottom5 and peak/valley at charge_end/discharge_end
    try:
        ev = out.get("events")
        cells_df = out.get("cells_df")
        data_df = out.get("data")
        if isinstance(ev, pd.DataFrame) and cells_df is not None and data_df is not None and len(ev):
            ev = ev.copy()
            ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
            times = pd.to_datetime(data_df.get("_Time"), errors='coerce')
            def _cell_index(colname: str) -> int:
                m = re.search(r"(\d+)", str(colname))
                return int(m.group(1)) if m else -1
            def _nearest_idx(ts):
                if ts is None or pd.isna(ts) or times is None or len(times)==0:
                    return None
                try:
                    return int((times - ts).abs().argmin())
                except Exception:
                    return None
            for i, r in ev.iterrows():
                et = str(r.get('event_type',''))
                if et not in ('charge_end','charge_start','discharge_end','discharge_start'):
                    continue
                idx = _nearest_idx(r['time'])
                if idx is None: 
                    continue
                row = pd.to_numeric(cells_df.iloc[int(idx)], errors='coerce')
                vals = [(c, float(row.get(c))) for c in cells_df.columns]
                vals = [(c,v) for c,v in vals if np.isfinite(v)]
                if not vals:
                    continue
                vals_sorted = sorted(vals, key=lambda x: x[1], reverse=True)
                top5_ids = [str(_cell_index(c)) for c,_ in vals_sorted[:5] if _cell_index(c)>0]
                bot5_ids = [str(_cell_index(c)) for c,_ in sorted(vals, key=lambda x: x[1])[:5] if _cell_index(c)>0]
                ev.at[i, 'top5_cells'] = "|".join(top5_ids)
                ev.at[i, 'bottom5_cells'] = "|".join(bot5_ids)
                if et == 'charge_end':
                    cmax, vmax = max(vals, key=lambda x: x[1])
                    ev.at[i, 'peak_cell_id'] = _cell_index(cmax)
                    ev.at[i, 'peak_voltage'] = float(vmax)
                    out['charge_end_peak'] = {'cell': cmax, 'id': _cell_index(cmax), 'value': float(vmax), 'time': pd.to_datetime(r['time'])}
                if et == 'discharge_end':
                    cmin, vmin = min(vals, key=lambda x: x[1])
                    ev.at[i, 'valley_cell_id'] = _cell_index(cmin)
                    ev.at[i, 'valley_voltage'] = float(vmin)
                    out['discharge_end_valley'] = {'cell': cmin, 'id': _cell_index(cmin), 'value': float(vmin), 'time': pd.to_datetime(r['time'])}
            out['events'] = ev
    except Exception:
        pass
    return out


def _plot_deltaV(data: pd.DataFrame, deltaV_t: pd.Series, events_df: Optional[pd.DataFrame] = None) -> str:
    """Render ΔV(t) on the warped timeline with key event markers."""
    _setup_font()
    X_raw = pd.to_datetime(data["_Time"]) if "_Time" in data else pd.to_datetime(data.index)
    data_start = pd.to_datetime(X_raw).min() if len(X_raw) else None
    data_end = pd.to_datetime(X_raw).max() if len(X_raw) else None
    segments = compute_time_warp_segments(
        events_df if isinstance(events_df, pd.DataFrame) else None,
        data_start=data_start,
        data_end=data_end,
    )
    X_plot = apply_time_warp(X_raw, segments)
    fig = plt.figure(figsize=(14, 6), dpi=160)
    ax = plt.gca()
    y = pd.to_numeric(deltaV_t, errors="coerce") if deltaV_t is not None else pd.Series(dtype=float)
    ax.plot(X_plot, y.to_numpy(), linewidth=1.2, color="#2f7ed8")

    try:
        if events_df is not None and len(events_df):
            ev = events_df.copy()
            ev["time"] = pd.to_datetime(ev["time"], errors="coerce")
            sel = ev[ev["event_type"].isin([
                "charge_start",
                "charge_end",
                "discharge_start",
                "discharge_end",
                "charge_interrupt",
                "charge_resume",
                "discharge_interrupt",
                "discharge_resume",
                "power_on_failure",
            ])]
            sel = sel.sort_values("time")
            sel["time_display"] = apply_time_warp(sel["time"], segments)
            level_cycle = [1, -1, 1, -1]
            li = 0
            prev_t_display: Optional[pd.Timestamp] = None
            min_gap_sec = 60
            yy = y.to_numpy()
            yy = yy[np.isfinite(yy)]
            y_min = float(np.nanmin(yy)) if len(yy) else 0.0
            y_max = float(np.nanmax(yy)) if len(yy) else 1.0
            yrange = max(1e-6, y_max - y_min)
            label_map = {
                "charge_start": "Charge Start",
                "charge_end": "Charge End",
                "discharge_start": "Discharge Start",
                "discharge_end": "Discharge End",
                "charge_interrupt": "Charge Interrupt",
                "charge_resume": "Charge Resume",
                "discharge_interrupt": "Discharge Interrupt",
                "discharge_resume": "Discharge Resume",
                "power_on_failure": "Power-On Failure",
            }
            for (_, row), t_disp in zip(sel.iterrows(), sel["time_display"]):
                t = row["time"]
                et = str(row["event_type"])
                if pd.isna(t):
                    continue
                time_str = ''
                try:
                    t_fmt = pd.to_datetime(t)
                    if pd.notna(t_fmt):
                        time_str = t_fmt.strftime('%H:%M')
                except Exception:
                    time_str = ''
                if prev_t_display is not None and (t_disp - prev_t_display).total_seconds() < min_gap_sec:
                    li = (li + 1) % len(level_cycle)
                else:
                    li = 0
                prev_t_display = t_disp
                ax.axvline(t_disp, linestyle="--", linewidth=1.0, color="#666666")
                va = "bottom" if level_cycle[li] >= 0 else "top"
                ha = "right" if (li % 2 == 0) else "left"
                y_text = y_max + 0.08 * yrange * level_cycle[li]
                try:
                    label_txt = label_map.get(et, et)
                    if time_str:
                        label_txt = f"{label_txt}\n{time_str}"
                    ax.text(t_disp, y_text, label_txt, rotation=90, va=va, ha=ha, fontsize=9)
                except Exception:
                    pass
    except Exception:
        pass

    ax.set_title("ΔV(t) = max(cell) - min(cell)")
    ax.set_ylabel("ΔV (V)")
    annotate_compressed_regions(ax, segments)
    setup_warped_time_axis(ax, segments)

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format='png', bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode('ascii')


def _plot_cell_deviation(
    data: pd.DataFrame,
    cells_df: pd.DataFrame,
    cell_cols: List[str],
    events_df: Optional[pd.DataFrame] = None,
    baseline: str = "median",
) -> str:
    """Plot per-cell voltage deviation relative to the chosen center line (median/mean)."""
    _setup_font()
    if cells_df is None or data is None or not len(cells_df) or not cell_cols:
        return ""
    X_raw = pd.to_datetime(data["_Time"]) if "_Time" in data else pd.to_datetime(data.index)
    data_start = pd.to_datetime(X_raw).min() if len(X_raw) else None
    data_end = pd.to_datetime(X_raw).max() if len(X_raw) else None
    segments = compute_time_warp_segments(
        events_df if isinstance(events_df, pd.DataFrame) else None,
        data_start=data_start,
        data_end=data_end,
    )
    X_plot = apply_time_warp(X_raw, segments)

    mode = str(baseline or "median").lower()
    if mode not in ("median", "mean"):
        mode = "median"
    center = cells_df.median(axis=1) if mode == "median" else cells_df.mean(axis=1)
    center = pd.to_numeric(center, errors="coerce")
    dev_df = cells_df.subtract(center, axis=0)

    # Light smoothing and downsampling for plotting only (data remains intact)
    dev_plot = dev_df
    X_plot_full = apply_time_warp(X_raw, segments)
    try:
        win = max(3, min(51, len(dev_df) // 200))
        if win % 2 == 0:
            win += 1
        dev_plot = dev_df.rolling(win, center=True, min_periods=1).median()
    except Exception:
        dev_plot = dev_df
    try:
        step = max(1, len(dev_plot) // 2000)
        dev_plot = dev_plot.iloc[::step]
        X_plot = X_plot_full.iloc[::step]
    except Exception:
        X_plot = X_plot_full

    fig = plt.figure(figsize=(14, 6), dpi=160)
    ax = plt.gca()
    label_offsets = [-0.004, -0.002, 0.0, 0.002, 0.004]
    # Highlight top 5 cells by overall |deviation| max
    try:
        dev_max = dev_df.abs().max().sort_values(ascending=False)
        top_cells = [c for c in dev_max.index.tolist() if c in cell_cols][:5]
    except Exception:
        top_cells = []

    for i, c in enumerate(cell_cols):
        y = pd.to_numeric(dev_plot.get(c), errors="coerce")
        is_top = c in top_cells
        lw = 0.35 if not is_top else 1.1
        alpha = 0.55 if not is_top else 0.9
        color = cell_color(c)
        ax.plot(X_plot, y.to_numpy(), linewidth=lw, alpha=alpha, solid_capstyle="butt", antialiased=True, color=color)
        try:
            y_last = float(pd.to_numeric(y, errors="coerce").iloc[-1])
            x_last = X_plot.iloc[-1]
            offset = label_offsets[i % len(label_offsets)]
            cell_id = re.search(r"(\d+)", str(c))
            label_txt = cell_id.group(1) if cell_id else str(c)
            ax.text(
                x_last,
                y_last + offset,
                label_txt,
                fontsize=7.5 if is_top else 7,
                fontweight="bold" if is_top else "normal",
                ha="left",
                va="center",
                color=color,
            )
        except Exception:
            pass
    ax.axhline(0, color="#444444", linestyle="--", linewidth=0.9, alpha=0.85)

    try:
        if events_df is not None and len(events_df):
            ev = events_df.copy()
            ev["time"] = pd.to_datetime(ev["time"], errors="coerce")
            sel = ev[ev["event_type"].isin([
                "charge_start",
                "charge_end",
                "discharge_start",
                "discharge_end",
                "charge_interrupt",
                "charge_resume",
                "discharge_interrupt",
                "discharge_resume",
                "power_on_failure",
            ])]
            sel = sel.sort_values("time")
            sel["time_display"] = apply_time_warp(sel["time"], segments)
            level_cycle = [1, -1, 1, -1]
            li = 0
            prev_t_display: Optional[pd.Timestamp] = None
            min_gap_sec = 60
            y_vals = dev_df.to_numpy().astype(float)
            y_vals = y_vals[np.isfinite(y_vals)]
            y_min = float(np.nanmin(y_vals)) if len(y_vals) else -0.1
            y_max = float(np.nanmax(y_vals)) if len(y_vals) else 0.1
            yrange = max(1e-6, y_max - y_min)
            label_map = {
                "charge_start": "Charge Start",
                "charge_end": "Charge End",
                "discharge_start": "Discharge Start",
                "discharge_end": "Discharge End",
                "charge_interrupt": "Charge Interrupt",
                "charge_resume": "Charge Resume",
                "discharge_interrupt": "Discharge Interrupt",
                "discharge_resume": "Discharge Resume",
                "power_on_failure": "Power-On Failure",
            }
            for (_, row), t_disp in zip(sel.iterrows(), sel["time_display"]):
                t = row["time"]
                et = str(row["event_type"])
                if pd.isna(t):
                    continue
                time_str = ""
                try:
                    t_fmt = pd.to_datetime(t)
                    if pd.notna(t_fmt):
                        time_str = t_fmt.strftime("%H:%M")
                except Exception:
                    time_str = ""
                if prev_t_display is not None and (t_disp - prev_t_display).total_seconds() < min_gap_sec:
                    li = (li + 1) % len(level_cycle)
                else:
                    li = 0
                prev_t_display = t_disp
                ax.axvline(t_disp, linestyle="--", linewidth=1.0, color="#666666")
                va = "bottom" if level_cycle[li] >= 0 else "top"
                ha = "right" if (li % 2 == 0) else "left"
                y_text = y_max + 0.08 * yrange * level_cycle[li]
                try:
                    label_txt = label_map.get(et, et)
                    if time_str:
                        label_txt = f"{label_txt}\n{time_str}"
                    ax.text(t_disp, y_text, label_txt, rotation=90, va=va, ha=ha, fontsize=9)
                except Exception:
                    pass
    except Exception:
        pass

    base_label = "median" if mode == "median" else "mean"
    ax.set_title(f"Cell Voltage Deviation (vs {base_label})")
    ax.set_ylabel("Voltage Deviation (V)")
    annotate_compressed_regions(ax, segments)
    setup_warped_time_axis(ax, segments)

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")


def _select_deviation_sets(
    dev_df: pd.DataFrame,
    cell_cols: List[str],
    pos_n: int = 3,
    neg_n: int = 3,
    mild_n: int = 1,
) -> Tuple[List[str], List[str], List[str]]:
    """Return (pos_pick, neg_pick, mild_pick) using deviation max/min and smallest absolute deviation."""
    try:
        pos_cols = dev_df.max().sort_values(ascending=False).index.tolist()
        neg_cols = dev_df.min().sort_values(ascending=True).index.tolist()
        pos_pick = [c for c in pos_cols if c in cell_cols][:pos_n]
        neg_pick = [c for c in neg_cols if c in cell_cols][:neg_n]
        abs_cols = dev_df.abs().max().sort_values(ascending=True).index.tolist()
        mild_pick = [c for c in abs_cols if c in cell_cols and c not in pos_pick and c not in neg_pick][:mild_n]
    except Exception:
        pos_pick = cell_cols[:pos_n]
        neg_pick = cell_cols[pos_n:pos_n+neg_n]
        mild_pick = cell_cols[pos_n+neg_n:pos_n+neg_n+mild_n]
    return pos_pick, neg_pick, mild_pick


def _plot_cell_deviation_extremes(
    data: pd.DataFrame,
    cells_df: pd.DataFrame,
    cell_cols: List[str],
    events_df: Optional[pd.DataFrame] = None,
    baseline: str = "median",
) -> str:
    """Plot only most positive/negative deviation cells (top4 / bottom4) on one chart."""
    _setup_font()
    if cells_df is None or data is None or not len(cells_df) or not cell_cols:
        return ""
    X_raw = pd.to_datetime(data["_Time"]) if "_Time" in data else pd.to_datetime(data.index)
    data_start = pd.to_datetime(X_raw).min() if len(X_raw) else None
    data_end = pd.to_datetime(X_raw).max() if len(X_raw) else None
    segments = compute_time_warp_segments(
        events_df if isinstance(events_df, pd.DataFrame) else None,
        data_start=data_start,
        data_end=data_end,
    )
    X_plot_full = apply_time_warp(X_raw, segments)

    mode = str(baseline or "median").lower()
    if mode not in ("median", "mean"):
        mode = "median"
    center = cells_df.median(axis=1) if mode == "median" else cells_df.mean(axis=1)
    center = pd.to_numeric(center, errors="coerce")
    dev_df = cells_df.subtract(center, axis=0)

    try:
        pos_pick, neg_pick, mild_pick = _select_deviation_sets(dev_df, cell_cols, pos_n=3, neg_n=3, mild_n=1)
        pick_cols = list(dict.fromkeys(pos_pick + neg_pick + mild_pick))
    except Exception:
        pick_cols = cell_cols[:7]
        pos_pick = pick_cols[:3]
        neg_pick = pick_cols[3:6] if len(pick_cols) > 6 else pick_cols[:3]
        mild_pick = pick_cols[6:] if len(pick_cols) > 6 else []

    dev_plot = dev_df
    try:
        win = max(3, min(51, len(dev_df) // 200))
        if win % 2 == 0:
            win += 1
        dev_plot = dev_df.rolling(win, center=True, min_periods=1).median()
    except Exception:
        dev_plot = dev_df
    try:
        step = max(1, len(dev_plot) // 1500)
        dev_plot = dev_plot.iloc[::step]
        X_plot = X_plot_full.iloc[::step]
    except Exception:
        X_plot = X_plot_full

    fig = plt.figure(figsize=(10, 8.6), dpi=170)
    ax = plt.gca()
    for i, c in enumerate(pick_cols):
        y = pd.to_numeric(dev_plot.get(c), errors="coerce")
        cat = "pos" if c in pos_pick else ("neg" if c in neg_pick else "mild")
        color = cell_color(c)
        lw = 1.35 if cat != "mild" else 1.0
        alpha = 0.95 if cat != "mild" else 0.8
        ax.plot(X_plot, y.to_numpy(), linewidth=lw, alpha=alpha, solid_capstyle="butt", color=color, label=f"{c} ({'+' if cat=='pos' else '-' if cat=='neg' else 'mild'})")
        try:
            y_last = float(pd.to_numeric(y, errors="coerce").iloc[-1])
            x_last = X_plot.iloc[-1]
            cell_id = re.search(r"(\d+)", str(c))
            label_txt = cell_id.group(1) if cell_id else str(c)
            offset = 0.005 * (1 + (i % 4))
            ax.text(x_last, y_last + offset, label_txt, fontsize=8, ha="left", va="center", color=color, fontweight="bold")
        except Exception:
            pass
    ax.axhline(0, color="#666666", linestyle="--", linewidth=1.0, alpha=0.8)
    base_label = "median" if mode == "median" else "mean"
    ax.set_title(f"Extreme Deviations (+/- Top3 + mild 1) vs {base_label}")
    ax.set_ylabel("Voltage Deviation (V)")
    annotate_compressed_regions(ax, segments)
    setup_warped_time_axis(ax, segments)
    ax.legend(fontsize=8, ncol=3, frameon=False)

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")


def _plot_cell_deviation_abs_extremes(
    data: pd.DataFrame,
    cells_df: pd.DataFrame,
    cell_cols: List[str],
    events_df: Optional[pd.DataFrame] = None,
    baseline: str = "median",
) -> str:
    """Plot absolute deviation Top4 plus the most stable (smallest absolute deviation) 1."""
    _setup_font()
    if cells_df is None or data is None or not len(cells_df) or not cell_cols:
        return ""
    X_raw = pd.to_datetime(data["_Time"]) if "_Time" in data else pd.to_datetime(data.index)
    segments = compute_time_warp_segments(
        events_df if isinstance(events_df, pd.DataFrame) else None,
        data_start=pd.to_datetime(X_raw).min() if len(X_raw) else None,
        data_end=pd.to_datetime(X_raw).max() if len(X_raw) else None,
    )
    X_plot_full = apply_time_warp(X_raw, segments)

    mode = str(baseline or "median").lower()
    if mode not in ("median", "mean"):
        mode = "median"
    center = cells_df.median(axis=1) if mode == "median" else cells_df.mean(axis=1)
    center = pd.to_numeric(center, errors="coerce")
    dev_df = cells_df.subtract(center, axis=0)

    try:
        abs_cols = dev_df.abs().max().sort_values(ascending=False).index.tolist()
        top_pick = [c for c in abs_cols if c in cell_cols][:4]
        mild_list = dev_df.abs().max().sort_values(ascending=True).index.tolist()
        mild_pick = [c for c in mild_list if c in cell_cols and c not in top_pick][:1]
        pick_cols: List[str] = []
        for c in top_pick + mild_pick:
            if c not in pick_cols:
                pick_cols.append(c)
    except Exception:
        pick_cols = cell_cols[:5]
        top_pick = pick_cols[:4]
        mild_pick = pick_cols[4:]

    dev_plot = dev_df
    try:
        win = max(3, min(51, len(dev_df) // 200))
        if win % 2 == 0:
            win += 1
        dev_plot = dev_df.rolling(win, center=True, min_periods=1).median()
    except Exception:
        dev_plot = dev_df
    try:
        step = max(1, len(dev_plot) // 1500)
        dev_plot = dev_plot.iloc[::step]
        X_plot = X_plot_full.iloc[::step]
    except Exception:
        X_plot = X_plot_full

    fig = plt.figure(figsize=(10, 7.8), dpi=170)
    ax = plt.gca()
    for i, c in enumerate(pick_cols):
        y = pd.to_numeric(dev_plot.get(c), errors="coerce")
        cat = "top" if c in top_pick else "mild"
        color = cell_color(c)
        lw = 1.35 if cat == "top" else 1.0
        alpha = 0.95 if cat == "top" else 0.8
        ax.plot(X_plot, y.to_numpy(), linewidth=lw, alpha=alpha, solid_capstyle="butt", color=color, label=f"{c} ({'Top' if cat=='top' else 'mild'})")
        try:
            y_last = float(pd.to_numeric(y, errors="coerce").iloc[-1])
            x_last = X_plot.iloc[-1]
            cell_id = re.search(r"(\d+)", str(c))
            label_txt = cell_id.group(1) if cell_id else str(c)
            offset = 0.005 * (1 + (i % 4))
            ax.text(x_last, y_last + offset, label_txt, fontsize=8, ha="left", va="center", color=color, fontweight="bold")
        except Exception:
            pass

    ax.axhline(0, color="#666666", linestyle="--", linewidth=1.0, alpha=0.8)
    base_label = "median" if mode == "median" else "mean"
    ax.set_title(f"Absolute Deviation (Top4 + mild1) vs {base_label}")
    ax.set_ylabel("Voltage Deviation (V)")
    annotate_compressed_regions(ax, segments)
    setup_warped_time_axis(ax, segments)
    ax.legend(fontsize=8, ncol=3, frameon=False)

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")


def _plot_cell_voltage_extremes(
    data: pd.DataFrame,
    cells_df: pd.DataFrame,
    cell_cols: List[str],
    events_df: Optional[pd.DataFrame] = None,
) -> str:
    """Plot voltage curves for deviation-selected cells: stable + posTop3 / stable + negTop3 / posTop3 vs negTop3."""
    _setup_font()
    if cells_df is None or data is None or not len(cells_df) or not cell_cols:
        return ""
    X_raw = pd.to_datetime(data["_Time"]) if "_Time" in data else pd.to_datetime(data.index)
    segments = compute_time_warp_segments(
        events_df if isinstance(events_df, pd.DataFrame) else None,
        data_start=pd.to_datetime(X_raw).min() if len(X_raw) else None,
        data_end=pd.to_datetime(X_raw).max() if len(X_raw) else None,
    )
    X_plot_full = apply_time_warp(X_raw, segments)

    # Deviation-based selection: posTop3, negTop3, stable1 (same as deviation extremes)
    try:
        med = pd.to_numeric(cells_df.median(axis=1), errors="coerce")
        dev_df = cells_df.sub(med, axis=0)
        pick_hi, pick_lo, pick_stable = _select_deviation_sets(dev_df, cell_cols, pos_n=3, neg_n=3, mild_n=1)
        pick_cols = list(dict.fromkeys(pick_stable + pick_hi + pick_lo))
    except Exception:
        pick_stable = cell_cols[:1]
        pick_hi = cell_cols[1:4] if len(cell_cols) > 4 else cell_cols[:3]
        pick_lo = cell_cols[4:7] if len(cell_cols) > 7 else cell_cols[:3]
        pick_cols = list(dict.fromkeys(pick_stable + pick_hi + pick_lo))

    cells_plot = cells_df
    try:
        win = max(3, min(51, len(cells_df) // 200))
        if win % 2 == 0:
            win += 1
        cells_plot = cells_df.rolling(win, center=True, min_periods=1).median()
    except Exception:
        cells_plot = cells_df
    try:
        step = max(1, len(cells_plot) // 1500)
        cells_plot = cells_plot.iloc[::step]
        X_plot = X_plot_full.iloc[::step]
    except Exception:
        X_plot = X_plot_full

    fig, axes = plt.subplots(3, 1, figsize=(12, 9.5), dpi=170, sharex=True)
    def _plot_set(ax, cols, title):
        for i, c in enumerate(cols):
            y = pd.to_numeric(cells_plot.get(c), errors="coerce")
            color = cell_color(c)
            ax.plot(X_plot, y.to_numpy(), linewidth=1.3, alpha=0.95, color=color, solid_capstyle="butt", label=c)
            try:
                y_last = float(pd.to_numeric(y, errors="coerce").iloc[-1])
                x_last = X_plot.iloc[-1]
                cell_id = re.search(r"(\d+)", str(c))
                label_txt = cell_id.group(1) if cell_id else str(c)
                offset = 0.005 * (1 + (i % 4))
                ax.text(x_last, y_last + offset, label_txt, fontsize=8, ha="left", va="center", color=color, fontweight="bold")
            except Exception:
                pass
        ax.set_title(title)
        ax.set_ylabel("Cell Voltage (V)")
        ax.grid(True, linestyle="--", alpha=0.25)

    cols1 = pick_stable + pick_hi
    cols2 = pick_stable + pick_lo
    cols3 = pick_hi + pick_lo

    _plot_set(axes[0], cols1, "Stable + Highest Top3")
    _plot_set(axes[1], cols2, "Stable + Lowest Top3")
    _plot_set(axes[2], cols3, "Highest Top3 vs Lowest Top3")

    annotate_compressed_regions(axes[-1], segments)
    setup_warped_time_axis(axes[-1], segments)
    for ax in axes:
        ax.legend(fontsize=8, ncol=3, frameon=False)
        ax.margins(x=0.015)
        try:
            y_min = float(pd.to_numeric(cells_plot[cols3], errors="coerce").min().min())
            y_max = float(pd.to_numeric(cells_plot[cols3], errors="coerce").max().max())
            if np.isfinite(y_min) and np.isfinite(y_max):
                pad = max(1e-4, 0.02 * max(1e-6, y_max - y_min))
                ax.set_ylim(y_min - pad, y_max + pad)
        except Exception:
            pass

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")
