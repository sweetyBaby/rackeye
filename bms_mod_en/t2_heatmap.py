import os, io, base64, sys
from typing import Dict, List, Tuple, Optional
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from pathlib import Path
from matplotlib import colors as mcolors

from . import legacy_temps as _helper

def _fig_to_b64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format='png', bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode('ascii')


def ensure_chinese_font(preferred: str | None = None) -> None:
    from matplotlib import font_manager
    candidates: List[str] = []
    if preferred:
        candidates.append(preferred)
    candidates += [
        'Microsoft YaHei', 'SimHei', 'Noto Sans CJK SC',
        'Source Han Sans SC', 'PingFang SC', 'WenQuanYi Zen Hei'
    ]
    for name in candidates:
        try:
            prop = font_manager.FontProperties(family=name)
            path = font_manager.findfont(prop, fallback_to_default=False)
            if os.path.exists(path):
                matplotlib.rcParams['font.sans-serif'] = [name] + matplotlib.rcParams.get('font.sans-serif', [])
                break
        except Exception:
            continue
    matplotlib.rcParams['axes.unicode_minus'] = False


def _read_all_temp2(root: str,
                    time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None) -> pd.DataFrame:
    root_p = Path(root)
    files = _helper._glob_candidates(str(root_p), 'Temp2')
    files = [f for f in files if os.path.isfile(f)]
    if not files:
        raise FileNotFoundError('Not found any Temp2 CSV:File ./data/Temp2Logs/')
    dfs = []
    for fp in files:
        try:
            df = _helper._read_csv(fp)
            df['_src'] = os.path.basename(fp)
            dfs.append(df)
        except Exception as e:  # pragma: no cover
            print(f'[WARN] Read failed: {fp} -> {e}', file=sys.stderr)
    raw = pd.concat(dfs, axis=0, ignore_index=True)
    raw, _ = _helper._maybe_shift_header_left(raw, manual_left=1, group_name='Temp2')
    dfc, _ = _helper._clean_dataframe_columns(raw)
    ts, src, title_ts, is_infile = _helper._build_time_series(dfc, files, dt_sec=1.0)
    dfc['_Time'] = ts
    dfc = dfc.sort_values('_Time').reset_index(drop=True)
    if time_window is not None:
        start_ts, end_ts = time_window
        try:
            start_ts = pd.to_datetime(start_ts) if start_ts is not None else None
        except Exception:
            start_ts = None
        try:
            end_ts = pd.to_datetime(end_ts) if end_ts is not None else None
        except Exception:
            end_ts = None
        if start_ts is not None or end_ts is not None:
            times_all = pd.to_datetime(dfc['_Time'], errors='coerce')
            mask = pd.Series(True, index=dfc.index)
            if start_ts is not None:
                mask &= times_all >= start_ts
            if end_ts is not None:
                mask &= times_all < end_ts
            dfc = dfc.loc[mask].reset_index(drop=True)
            if dfc.empty:
                raise RuntimeError('No Temp2 data in the specified window')
    dfT = _helper._canonize_temperature_columns(dfc)
    for c in [c for c in dfT.columns if c.startswith('T')]:
        dfT[c] = pd.to_numeric(dfT[c], errors='coerce') / 10.0
    keep = ['_Time'] + [f'T{i}' for i in range(1, 51)]
    for k in keep:
        if k not in dfT.columns:
            dfT[k] = np.nan
    dfT = dfT[keep]
    valid_ids = []
    for i in range(1, 51):
        col = dfT[f"T{i}"]
        finite = col[np.isfinite(col)]
        if finite.empty:
            continue
        nonzero = (finite.abs() > 1e-3)
        nonzero_ratio = nonzero.sum() / len(finite)
        if nonzero_ratio >= 0.05 and nonzero.sum() >= 5:
            valid_ids.append(i)
    if not valid_ids:
        raise RuntimeError("No valid temperature channels (all missing or zero).")
    return dfT, set(valid_ids)


def _layout_columns() -> List[List[int]]:
    left_even  = [50, 48, 46, 44, 42, 40, 38, 36]
    left_odd   = [49, 47, 45, 43, 41, 39, 37, 35]
    center_even = [18, 20, 22, 24, 26, 28, 30, 32, 34]
    center_odd  = [17, 19, 21, 23, 25, 27, 29, 31, 33]
    right_even  = [16, 14, 12, 10, 8, 6, 4, 2]
    right_odd   = [15, 13, 11, 9, 7, 5, 3, 1]
    return [left_even, left_odd, center_even, center_odd, right_even, right_odd]


def _plot_layout(
    temps: Dict[int, float],
    title: str,
    show_values: bool,
    vmin: float,
    vmax: float,
    vcenter: float | None = None,
    cmap: str = "turbo",
    highlight_red: List[int] | None = None,
    highlight_green: List[int] | None = None,
):
    columns = _layout_columns()
    col_heights = [len(col) for col in columns]
    max_rows = max(col_heights)

    cell_w, cell_h = 1.0, 1.0
    pad_x, pad_y = 0.2, 0.2
    fig_w = 6 * (cell_w + pad_x) + 1.2
    fig_h = max_rows * (cell_h + pad_y) + 1.0

    fig = plt.figure(figsize=(fig_w, fig_h), dpi=160)
    ax = plt.gca()
    ax.set_aspect('equal')
    ax.set_xlim(0, 6 * (cell_w + pad_x))
    ax.set_ylim(0, max_rows * (cell_h + pad_y))
    ax.invert_yaxis()
    ax.axis('off')

    # use a dense colormap to provide a smooth gradient so mid-range
    # temperatures are visually distinguishable instead of appearing as
    # just two colors at the extremes
    cmap_obj = plt.get_cmap(cmap, 512)
    if vcenter is None:
        norm = plt.Normalize(vmin=vmin, vmax=vmax)
    else:
        norm = mcolors.TwoSlopeNorm(vmin=vmin, vcenter=vcenter, vmax=vmax)

    hi_red = set(highlight_red or [])
    hi_green = set(highlight_green or [])
    for ci, col in enumerate(columns):
        for ri, cell_id in enumerate(col):
            x = ci * (cell_w + pad_x)
            y = ri * (cell_h + pad_y)
            val = temps.get(cell_id, np.nan)
            color = cmap_obj(norm(val)) if np.isfinite(val) else (0.9, 0.9, 0.9, 1.0)
            if cell_id in hi_red:
                edge = 'red'; lw = 2.2
            elif cell_id in hi_green:
                edge = 'limegreen'; lw = 2.0
            else:
                edge = 'black'; lw = 0.8
            rect = plt.Rectangle((x, y), cell_w, cell_h, facecolor=color, edgecolor=edge, linewidth=lw)
            ax.add_patch(rect)
            if show_values:
                label = f"#{cell_id}\n{val:.1f}°C" if np.isfinite(val) else f"#{cell_id}\n--"
            else:
                label = f"#{cell_id}"
            ax.text(x + cell_w/2, y + cell_h/2, label, ha='center', va='center', fontsize=8)

    mappable = plt.cm.ScalarMappable(norm=norm, cmap=cmap_obj)
    cbar = plt.colorbar(mappable, ax=ax, fraction=0.025, pad=0.04)
    cbar.set_label(f"Temperature (°C) - T2", rotation=90)
    plt.title(title)
    return fig


def _nearest_row(df: pd.DataFrame, ts: pd.Timestamp) -> pd.Series | None:
    if df.empty:
        return None
    t = pd.to_datetime(df['_Time'])
    idx = (t - ts).abs().argmin()
    return df.iloc[int(idx)]


def _hi_for(events_df: pd.DataFrame | None, t: pd.Timestamp) -> List[int]:
    try:
        if events_df is None or not len(events_df) or pd.isna(t):
            return []
        ev = events_df.copy()
        ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
        row = ev.loc[ev['time'] == pd.to_datetime(t)]
        if not len(row):
            return []
        et = str(row.iloc[0].get('event_type',''))
        if et == 'charge_end' and 'peak_cell_id' in row.columns and pd.notna(row.iloc[0]['peak_cell_id']):
            return [int(row.iloc[0]['peak_cell_id'])]
        if et == 'discharge_end' and 'valley_cell_id' in row.columns and pd.notna(row.iloc[0]['valley_cell_id']):
            return [int(row.iloc[0]['valley_cell_id'])]
    except Exception:
        return []
    return []

def render_section(root: str = './data',
                   events_df: pd.DataFrame | None = None,
                   start_time: Optional[pd.Timestamp] = None,
                   end_time: Optional[pd.Timestamp] = None) -> Dict[str, str]:
    """Return dict with styles/body containing T2 heatmaps for charge/discharge end and final."""
    try:
        dfT, valid_ids = _read_all_temp2(root, time_window=(start_time, end_time))
    except Exception:
        return {'styles': [], 'body': ''}
    ensure_chinese_font(None)
    entries: List[Tuple[str, pd.Timestamp, Dict[int, float]]] = []
    if events_df is not None and len(events_df):
        ev = events_df.copy()
        ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
        sel = ev[ev['event_type'].isin(['charge_end', 'discharge_end'])]
        # Build per type (to retain per-type numbering), then sort globally by time
        for etype in ['charge_end', 'discharge_end']:
            sub = sel[sel['event_type'] == etype].sort_values('time')
            for j, t in enumerate(sub['time'], 1):
                row = _nearest_row(dfT, t)
                if row is None:
                    continue
                temps = {i: float(row.get(f'T{i}', np.nan)) for i in valid_ids if pd.notna(row.get(f"T{i}", np.nan))}
                label = ('Charge End' if etype == 'charge_end' else 'Discharge End') + (f'#{j}' if len(sub) > 1 else '')
                entries.append((label, pd.to_datetime(t), temps))
    last = dfT.iloc[-1]
    temps_last = {i: float(last.get(f'T{i}', np.nan)) for i in valid_ids if pd.notna(last.get(f"T{i}", np.nan))}
    entries.append(('data_end', pd.to_datetime(last['_Time']), temps_last))

    # Ensure snapshots are displayed in chronological order
    try:
        entries.sort(key=lambda x: pd.to_datetime(x[1]))
    except Exception:
        pass

    all_vals: List[float] = []
    for _, _, temps in entries:
        all_vals += [v for v in temps.values() if np.isfinite(v)]
    if all_vals:
        vals = np.array(all_vals)
        vmin = float(np.nanpercentile(vals, 5))
        vmax = float(np.nanpercentile(vals, 95))
        if not np.isfinite(vmin) or not np.isfinite(vmax) or vmin >= vmax:
            vmin, vmax = float(np.nanmin(vals)), float(np.nanmax(vals))
        # use linear normalization across the full range instead of
        # centering, which previously collapsed the colors into just
        # red and blue and made mid-range values hard to distinguish
        vcenter = None
    else:
        vmin, vmax = 20.0, 60.0
        vcenter = None

    html_parts: List[str] = [
        "<h1>T2 Temperature</h1>",
        "<p class='note'>Legend: red border = voltage markers (Charge End peak voltage / Discharge End lowest voltage); green border = hottest at that snapshot. Valid temp channels: {}.</p>".format(len(valid_ids)),
    ]
    for label, t, temps in entries:
        title = f"{label} - {t}" if pd.notna(t) else label
        # compute red/green highlights
        red_ids: List[int] = []
        green_ids: List[int] = []
        try:
            if events_df is not None and len(events_df) and pd.notna(t):
                ev = events_df.copy(); ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
                row = ev.loc[ev['time'] == pd.to_datetime(t)]
                if len(row):
                    et = str(row.iloc[0].get('event_type',''))
                    if et == 'charge_end' and 'peak_cell_id' in row.columns and pd.notna(row.iloc[0]['peak_cell_id']):
                        red_ids = [int(row.iloc[0]['peak_cell_id'])]
                    if et == 'discharge_end' and 'valley_cell_id' in row.columns and pd.notna(row.iloc[0]['valley_cell_id']):
                        red_ids = [int(row.iloc[0]['valley_cell_id'])]
            valid = [(i, v) for i, v in temps.items() if np.isfinite(v)]
            if valid:
                green_ids = [max(valid, key=lambda x: x[1])[0]]
        except Exception:
            red_ids, green_ids = [], []
        fig = _plot_layout(temps, title, show_values=True, vmin=vmin, vmax=vmax, vcenter=vcenter, highlight_red=red_ids, highlight_green=green_ids)
        b64 = _fig_to_b64(fig)
        html_parts.append(
            f"<div class='card'><h2>{title}</h2><img src='data:image/png;base64,{b64}'/></div>"
        )
    body = "\n".join(html_parts)
    return {'styles': [], 'body': body}
