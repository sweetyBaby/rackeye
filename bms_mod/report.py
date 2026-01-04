import os, io, base64, sys, tempfile
from typing import Dict, Optional, List, Tuple
import pandas as pd
import numpy as np

from .legacy_cells_aux import _make_html, _setup_font
from .common import extract_styles_and_body, merge_css
from .cycles import render_cycles_card, compute_cycle_metrics  # NEW: 容量/能量与效率卡片集成
from .timewarp import (
    compute_time_warp_segments,
    apply_time_warp,
    annotate_compressed_regions,
    setup_warped_time_axis,
)


def _cell_color(cell_id: object, palette: str = "tab20") -> object:
    """保持同一电芯在不同图中的颜色一致。"""
    try:
        idx = int(cell_id) - 1
    except Exception:
        idx = hash(str(cell_id)) if cell_id is not None else 0
    import matplotlib.pyplot as plt  # 延迟导入避免模块级依赖
    cmap = plt.get_cmap(palette, 20)
    return cmap(idx % cmap.N)


def _avg_voltage_img_b64(cells_res: Dict[str, object]) -> Optional[str]:
    """Plot average cell voltage vs time with event markers. Return base64 PNG or None."""
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import numpy as _np
    except Exception:
        return None
    data = cells_res.get("data")
    cells_df = cells_res.get("cells_df")
    if data is None or cells_df is None:
        return None
    try:
        _setup_font()
        t = pd.to_datetime(data.get("_Time")) if hasattr(data, 'get') else pd.to_datetime(data["_Time"])  
        data_start = t.min() if len(t) else None
        data_end = t.max() if len(t) else None
        segments = compute_time_warp_segments(
            cells_res.get("events"),
            data_start=data_start,
            data_end=data_end,
        )
        t_plot = apply_time_warp(t, segments)
        avg = pd.DataFrame(cells_df).mean(axis=1)
        fig, ax = plt.subplots(figsize=(14, 6), dpi=160)
        ax.plot(t_plot, avg, lw=1.2, color="#2f7ed8")
        # mark four key events
        ev = cells_res.get("events")
        try:
            if ev is not None and len(ev):
                ev = ev.copy()
                ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
                sel = ev[ev['event_type'].isin([
                    'charge_start','charge_end','charge_interrupt','charge_resume',
                    'discharge_start','discharge_end','discharge_interrupt','discharge_resume',
                    'power_on_failure'
                ])]
                sel_sorted = sel.sort_values('time')
                sel_times = apply_time_warp(sel_sorted['time'], segments)
                level_cycle = [1, 0, -1, 1, 0, -1]
                li = 0
                prev_t = None
                prev_t_disp: Optional[pd.Timestamp] = None
                total_span_disp = (t_plot.iloc[-1] - t_plot.iloc[0]).total_seconds() if len(t_plot) > 1 else 0
                min_gap_sec = max(5, int(total_span_disp * 0.01)) if total_span_disp > 0 else 5
                import numpy as _np
                y = avg.to_numpy()
                y_min = float(_np.nanmin(y)) if len(y) else 0.0
                y_max = float(_np.nanmax(y)) if len(y) else 1.0
                yrange = max(1e-6, y_max - y_min)
                label_map = {
                    'charge_start': '充电开始', 'charge_end': '充电结束',
                    'charge_interrupt': '充电中断', 'charge_resume': '充电继续',
                    'discharge_start': '放电开始', 'discharge_end': '放电结束',
                    'discharge_interrupt': '放电中断', 'discharge_resume': '放电继续',
                    'power_on_failure': '上电失败',
                }
                for (_, r), tt_disp in zip(sel_sorted.iterrows(), sel_times):
                    tt = r['time']
                    et = str(r['event_type'])
                    if pd.isna(tt):
                        continue
                    time_str = ''
                    try:
                        tt_fmt = pd.to_datetime(tt)
                        if pd.notna(tt_fmt):
                            time_str = tt_fmt.strftime('%H:%M')
                    except Exception:
                        time_str = ''
                    if prev_t_disp is not None and (tt_disp - prev_t_disp).total_seconds() < min_gap_sec:
                        li = (li + 1) % len(level_cycle)
                    else:
                        li = 0
                    prev_t = tt
                    prev_t_disp = tt_disp
                    ax.axvline(tt_disp, linestyle='--', linewidth=1.0, color='#666666')
                    va = 'bottom' if level_cycle[li] >= 0 else 'top'
                    ha = 'right' if (li % 2 == 0) else 'left'
                    y_text = y_max + 0.08*yrange*level_cycle[li]
                    try:
                        label_txt = label_map.get(et, et)
                        if time_str:
                            label_txt = f"{label_txt}\n{time_str}"
                        ax.text(tt_disp, y_text, label_txt, rotation=90, va=va, ha=ha, fontsize=9)
                    except Exception:
                        pass
        except Exception:
            pass
        annotate_compressed_regions(ax, segments)
        setup_warped_time_axis(ax, segments)
        ax.set_title("平均单体电压 (V)")
        ax.set_ylabel("电压 (V)")
        buf = io.BytesIO(); fig.tight_layout(); fig.savefig(buf, format='png', bbox_inches='tight'); plt.close(fig); buf.seek(0)
        return base64.b64encode(buf.read()).decode('ascii')
    except Exception:
        return None


def _avg_voltage_rack_img_b64(cells_res: Dict[str, object]) -> Optional[str]:
    """Render rack layout colored by per-cell average voltage."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as _np
        import re
    except Exception:
        return None
    try:
        cells_df = cells_res.get("cells_df") if isinstance(cells_res, dict) else None
        if cells_df is None or not isinstance(cells_df, pd.DataFrame) or cells_df.empty:
            return None
        def _cell_id_from_col(col_name: object) -> Optional[int]:
            try:
                return int(col_name)
            except Exception:
                pass
            try:
                m = re.search(r"(\\d+)$", str(col_name))
                if m:
                    return int(m.group(1))
            except Exception:
                return None
            return None
        mean_map = {}
        for col in cells_df.columns:
            cid = _cell_id_from_col(col)
            if cid is None:
                continue
            mean_val = pd.to_numeric(cells_df[col], errors="coerce").mean()
            if pd.notna(mean_val):
                mean_map[cid] = float(mean_val)
        if not mean_map:
            for idx, col in enumerate(cells_df.columns, start=1):
                mean_val = pd.to_numeric(cells_df[col], errors="coerce").mean()
                if pd.notna(mean_val):
                    mean_map[idx] = float(mean_val)
        if not mean_map:
            return None
        vals = list(mean_map.values())
        vmin, vmax = float(_np.nanmin(vals)), float(_np.nanmax(vals))
        if not _np.isfinite(vmin) or not _np.isfinite(vmax):
            return None

        right_odd  = [15,13,11,9,7,5,3,1]
        right_even = [16,14,12,10,8,6,4,2]
        center_odd = [17,19,21,23,25,27,29,31,33]
        center_even= [18,20,22,24,26,28,30,32,34]
        left_odd   = [49,47,45,43,41,39,37,35]
        left_even  = [50,48,46,44,42,40,38,36]
        cols = [left_even, left_odd, center_even, center_odd, right_even, right_odd]

        cmap = plt.get_cmap("coolwarm")
        norm = plt.Normalize(vmin=vmin, vmax=vmax if vmax > vmin else vmin + 1e-3)
        fig_w = 7.2; fig_h = 10.0
        plt.figure(figsize=(fig_w, fig_h)); ax = plt.gca(); ax.set_aspect('equal'); ax.axis('off')
        cell_w = 1.1; cell_h = 0.55; pad_x = 0.25; pad_y = 0.25

        for ci, col_list in enumerate(cols):
            for ri, cell_id in enumerate(col_list):
                x = ci*(cell_w+pad_x); y = ri*(cell_h+pad_y)
                val = mean_map.get(cell_id, _np.nan)
                face_color = cmap(norm(val)) if _np.isfinite(val) else (0.9,0.9,0.9,1.0)
                rect = plt.Rectangle((x,y), cell_w, cell_h, facecolor=face_color, edgecolor='white', linewidth=1.0)
                ax.add_patch(rect)
                if _np.isfinite(val):
                    label_txt = f"V{cell_id}-{val:.2f}V"
                else:
                    label_txt = f"V{cell_id}"
                ax.text(x+cell_w/2, y+cell_h/2, label_txt, ha='center', va='center', fontsize=8, color='black')
        ax.set_xlim(0, len(cols)*(cell_w+pad_x)); ax.set_ylim(0, max(len(c) for c in cols)*(cell_h+pad_y)); ax.invert_yaxis()
        plt.title("平均单体电压（三列机架示意）", fontsize=12)
        sm = plt.cm.ScalarMappable(cmap=cmap, norm=norm); sm.set_array([])
        cbar = plt.colorbar(sm, ax=ax, fraction=0.035, pad=0.02)
        cbar.set_label("平均电压 (V)")
        fig = plt.gcf(); fig.tight_layout()
        buf = io.BytesIO(); fig.savefig(buf, format='png', bbox_inches='tight'); plt.close(fig); buf.seek(0)
        return base64.b64encode(buf.read()).decode('ascii')
    except Exception:
        return None


def _cell_phase_ui_plot_combined(cells_res: Dict[str, object],
                                 aux_res: Optional[Dict[str, object]],
                                 phase: str,
                                 *,
                                 margin_seconds: float = 5.0,
                                 min_current_a: float = 1.0,
                                 max_points: int = 2000) -> Optional[dict]:
    """Generate a combined plot of per-cell (U/I) ratio during charge/discharge phases."""
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import numpy as _np
    except Exception:
        return []

    data = cells_res.get("data")
    cells_df = cells_res.get("cells_df")
    events_df = cells_res.get("events")
    if data is None or cells_df is None or events_df is None:
        return []

    try:
        time_series = pd.to_datetime(data.get("_Time"), errors='coerce') if hasattr(data, 'get') else pd.to_datetime(data["_Time"], errors='coerce')  # type: ignore
    except Exception:
        return []
    valid_time_mask = time_series.notna()
    if not valid_time_mask.any():
        return []
    time_series = time_series[valid_time_mask]
    cells_df = cells_df.loc[valid_time_mask]

    segments: List[Tuple[pd.Timestamp, pd.Timestamp]] = []
    start_tokens = {
        "charge": ("charge_start", "charge_resume"),
        "discharge": ("discharge_start", "discharge_resume"),
    }
    end_tokens = {
        "charge": ("charge_end", "charge_interrupt"),
        "discharge": ("discharge_end", "discharge_interrupt"),
    }
    if phase not in start_tokens:
        return None

    try:
        ev_sorted = events_df.copy()
        ev_sorted["time"] = pd.to_datetime(ev_sorted.get("time"), errors='coerce')
        ev_sorted = ev_sorted.sort_values("time")
        current_start: Optional[pd.Timestamp] = None
        for _, row in ev_sorted.iterrows():
            ts = row.get("time")
            if pd.isna(ts):
                continue
            et = str(row.get("event_type"))
            if et in start_tokens[phase]:
                current_start = ts
            elif et in end_tokens[phase]:
                if current_start is not None and ts > current_start:
                    segments.append((current_start, ts))
                current_start = None
    except Exception:
        segments = []
    if not segments:
        return []

    margin = pd.Timedelta(seconds=float(max(0.0, margin_seconds)))
    mask = pd.Series(False, index=time_series.index)
    for start_ts, end_ts in segments:
        if pd.isna(start_ts) or pd.isna(end_ts):
            continue
        start_adj = start_ts + margin
        end_adj = end_ts - margin
        if end_adj <= start_adj:
            continue
        mask |= ((time_series >= start_adj) & (time_series <= end_adj))
    if not mask.any():
        return []

    current_series: Optional[pd.Series] = None
    if isinstance(aux_res, dict):
        aux_df = aux_res.get("aux_data")
        meta = aux_res.get("aux_meta") if isinstance(aux_res.get("aux_meta"), dict) else {}
        if isinstance(aux_df, pd.DataFrame) and len(aux_df):
            current_col = None
            if isinstance(meta, dict):
                cand = meta.get("current_col")
                if isinstance(cand, str) and cand in aux_df.columns:
                    current_col = cand
            if current_col is None:
                for col in aux_df.columns:
                    col_norm = str(col).replace(' ', '').lower()
                    if '_time' in col_norm:
                        continue
                    if 'current' in col_norm and 'percent' not in col_norm:
                        current_col = col
                        break
            if current_col and current_col in aux_df.columns:
                aux_times = pd.to_datetime(aux_df.get("_Time"), errors='coerce')
                aux_curr = pd.to_numeric(aux_df[current_col], errors='coerce')
                aux_clean = pd.DataFrame({"_Time": aux_times, "current_A": aux_curr}).dropna(subset=["_Time"])
                if len(aux_clean):
                    aux_clean = aux_clean.sort_values("_Time")
                    time_df = pd.DataFrame({"_Time": time_series})
                    time_df["_order"] = time_df.index
                    try:
                        merged = pd.merge_asof(
                            time_df.sort_values("_Time"),
                            aux_clean,
                            on="_Time",
                            direction="nearest",
                            tolerance=pd.Timedelta(seconds=3)
                        )
                        merged = merged.sort_values("_order")
                        current_series = pd.Series(merged["current_A"].to_numpy(), index=time_series.index)
                    except Exception:
                        current_series = None
    if current_series is None:
        return []

    current_series = current_series.interpolate(limit_direction='both')
    if phase == "charge":
        mask_phase = current_series >= float(min_current_a)
    else:
        mask_phase = current_series <= -float(min_current_a)
    phase_mask = mask & current_series.notna() & mask_phase
    if not phase_mask.any():
        return []

    time_phase = time_series[phase_mask]
    current_phase = current_series[phase_mask]
    cells_phase = cells_df.loc[phase_mask]

    if cells_phase.empty or len(time_phase) < 10:
        return None

    current_abs = current_phase.abs()
    ratio_df = cells_phase.apply(pd.to_numeric, errors='coerce').div(current_abs, axis=0)
    ratio_df = ratio_df.replace([_np.inf, -_np.inf], _np.nan)
    ratio_df = ratio_df.dropna(how='all')
    if ratio_df.empty:
        return None

    ratio_df = ratio_df.rolling(window=5, min_periods=1, center=True).median()
    # downsample uniformly
    if len(ratio_df) > max_points:
        stride = int(_np.ceil(len(ratio_df) / max_points))
        ratio_df = ratio_df.iloc[::max(stride, 1)]
        time_phase = time_phase.loc[ratio_df.index]

    try:
        _setup_font()
    except Exception:
        pass

    try:
        import matplotlib.pyplot as plt
        import numpy as _np
    except Exception:
        return None

    fig, ax = plt.subplots(figsize=(12, 5), dpi=150)
    time_vals = pd.to_datetime(time_phase.loc[ratio_df.index])
    for idx, col in enumerate(ratio_df.columns):
        series = ratio_df[col].dropna()
        if series.empty:
            continue
        color = _cell_color(col)
        ax.plot(time_vals.loc[series.index], series.values, linewidth=1.0, color=color, alpha=0.8, label=str(col))
    ax.set_ylabel("U / I (Ω)")
    ax.set_xlabel("Time")
    title_map = {
        "charge": "电芯充电阶段 U/I (全体电芯)",
        "discharge": "电芯放电阶段 U/I (全体电芯)",
    }
    ax.set_title(title_map.get(phase, "电芯 U/I"))
    if ratio_df.shape[1] <= 20:
        ax.legend(loc="upper right", ncol=2, fontsize=8)
    else:
        ax.legend().remove()
    fig.autofmt_xdate()
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return {
        "img_b64": base64.b64encode(buf.read()).decode("ascii"),
        "cell_count": ratio_df.shape[1],
    }


def _derived_voltage_metrics_plot(
    cells_res: Dict[str, object],
    aux_res: Optional[Dict[str, object]],
    *,
    window_seconds: float = 1.0,
    power_rel_epsilon: float = 0.02,
    max_abs_du_dt: float = 0.01,
    min_current_a: float = 5.0,
    min_power_w: float = 50.0,
    tolerance_seconds: float = 3.0,
) -> Optional[dict]:
    """Compute dv/dq and dR/dt trajectories with smoothed voltage and power stability gating."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return None

    data = cells_res.get("data")
    pack_v = cells_res.get("packV")
    if data is None or pack_v is None:
        return None

    try:
        time_series = pd.to_datetime(data.get("_Time"), errors="coerce") if hasattr(data, "get") else pd.to_datetime(data["_Time"], errors="coerce")
    except Exception:
        return None
    if time_series.isna().all():
        return None

    voltage_series = pd.Series(pack_v, index=getattr(pack_v, "index", data.index))
    voltage_series = pd.to_numeric(voltage_series, errors="coerce")
    if len(voltage_series) != len(time_series):
        try:
            voltage_series = voltage_series.reindex(data.index)
        except Exception:
            pass

    current_series: Optional[pd.Series] = None
    if isinstance(aux_res, dict):
        aux_df = aux_res.get("aux_data")
        meta = aux_res.get("aux_meta") if isinstance(aux_res.get("aux_meta"), dict) else {}
        if isinstance(aux_df, pd.DataFrame) and len(aux_df):
            current_col: Optional[str] = None
            if isinstance(meta, dict):
                cand = meta.get("current_col")
                if isinstance(cand, str) and cand in aux_df.columns:
                    current_col = cand
            if current_col is None:
                for col in aux_df.columns:
                    col_norm = str(col).replace(" ", "").lower()
                    if "_time" in col_norm or "percent" in col_norm:
                        continue
                    if "current" in col_norm:
                        current_col = col
                        break
            if current_col and current_col in aux_df.columns:
                aux_times = pd.to_datetime(aux_df.get("_Time"), errors="coerce")
                aux_curr = pd.to_numeric(aux_df[current_col], errors="coerce")
                aux_clean = pd.DataFrame({"_Time": aux_times, "current_A": aux_curr}).dropna(subset=["_Time"])
                if len(aux_clean):
                    aux_clean = aux_clean.sort_values("_Time")
                    time_df = pd.DataFrame({"_Time": time_series})
                    time_df["_order"] = time_df.index
                    try:
                        merged = pd.merge_asof(
                            time_df.sort_values("_Time"),
                            aux_clean,
                            on="_Time",
                            direction="nearest",
                            tolerance=pd.Timedelta(seconds=float(tolerance_seconds)),
                        )
                        merged = merged.sort_values("_order")
                        current_series = pd.Series(merged["current_A"].to_numpy(), index=time_series.index)
                    except Exception:
                        current_series = None
    if current_series is None:
        return None

    df = pd.DataFrame({
        "time": time_series,
        "U": voltage_series,
        "I": current_series,
    })
    df = df.dropna(subset=["time", "U", "I"])
    if len(df) < 5:
        return None
    df = df.sort_values("time")
    df = df[~df["time"].duplicated()]

    def _window_from_seconds(times: pd.Series, seconds: float) -> int:
        if len(times) < 2 or seconds <= 0:
            return 3
        diffs = np.diff(times.astype("int64").to_numpy(dtype=np.float64))
        if len(diffs) == 0:
            return 3
        step_ns = float(np.nanmedian(diffs))
        if not np.isfinite(step_ns) or step_ns <= 0:
            return max(3, int(round(seconds)))
        step_s = step_ns / 1e9
        if step_s <= 0:
            return max(3, int(round(seconds)))
        win = int(round(seconds / step_s))
        win = max(3, win)
        if win % 2 == 0:
            win += 1
        return win

    window = _window_from_seconds(df["time"], float(window_seconds))
    smoothed_U = df["U"].rolling(window=window, center=True, min_periods=max(1, window // 2)).median()
    smoothed_U = smoothed_U.bfill().ffill()
    smoothed_U = smoothed_U.fillna(df["U"])

    I_interp = df["I"].interpolate(limit_direction="both")
    time_sec = df["time"].astype("int64").to_numpy(dtype=np.float64) / 1e9
    U_vals = smoothed_U.to_numpy(dtype=np.float64)
    I_vals = I_interp.to_numpy(dtype=np.float64)

    if len(U_vals) < 3:
        return None
    try:
        dU_dt = np.gradient(U_vals, time_sec)
    except Exception:
        return None

    power_raw = U_vals * I_vals
    power_series = pd.Series(power_raw, index=df.index)
    smoothed_P = power_series.rolling(window=window, center=True, min_periods=max(1, window // 2)).median()
    smoothed_P = smoothed_P.bfill().ffill()
    smoothed_P = smoothed_P.fillna(power_series)
    P_vals = smoothed_P.to_numpy(dtype=np.float64)

    try:
        dP_dt = np.gradient(P_vals, time_sec)
    except Exception:
        dP_dt = np.zeros_like(P_vals)

    denom = np.copy(P_vals)
    denom[np.abs(denom) < float(min_power_w)] = np.nan
    with np.errstate(divide="ignore", invalid="ignore"):
        rel_change = np.abs(dP_dt / denom)

    mask_power = np.isfinite(rel_change) & (rel_change < float(power_rel_epsilon))
    mask_du = np.abs(dU_dt) <= float(max_abs_du_dt)
    mask_current = np.isfinite(I_vals) & (np.abs(I_vals) >= float(min_current_a))
    valid_mask = mask_power & mask_du & mask_current

    dv_dq = np.full_like(dU_dt, np.nan, dtype=np.float64)
    dR_dt = np.full_like(dU_dt, np.nan, dtype=np.float64)
    ratio = np.zeros_like(P_vals, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(np.isfinite(P_vals) & (np.abs(P_vals) >= float(min_power_w)), U_vals / P_vals, np.nan)
    dv_dq[valid_mask] = ratio[valid_mask] * dU_dt[valid_mask]
    dR_dt[valid_mask] = 2.0 * ratio[valid_mask] * dU_dt[valid_mask]

    segments = compute_time_warp_segments(
        cells_res.get("events"),
        data_start=df["time"].iloc[0],
        data_end=df["time"].iloc[-1],
    )
    time_display = apply_time_warp(df["time"], segments)

    highlight_du = np.where(valid_mask, dU_dt, np.nan)
    highlight_dv_dq = np.where(valid_mask, dv_dq, np.nan)
    highlight_dR_dt = np.where(valid_mask, dR_dt, np.nan)

    try:
        _setup_font()
    except Exception:
        pass

    fig, axes = plt.subplots(2, 1, figsize=(12, 6.5), dpi=150, sharex=True)
    axes[0].plot(time_display, dU_dt, color="#1f77b4", linewidth=1.1, label="dU/dt (全量)")
    axes[0].plot(time_display, highlight_du, color="#d62728", linewidth=1.3, label="dU/dt (稳定区)")
    axes[0].axhline(0.0, color="#555555", linewidth=0.8, linestyle="--")
    axes[0].set_ylabel("dU/dt (V/s)")
    axes[0].legend(loc="upper right", fontsize=8)
    annotate_compressed_regions(axes[0], segments)

    axes[1].plot(time_display, highlight_dv_dq, color="#2ca02c", linewidth=1.2, label="dv/dq (稳定)")
    axes[1].plot(time_display, highlight_dR_dt, color="#9467bd", linewidth=1.2, label="dR/dt (稳定)")
    axes[1].set_ylabel("派生量 (Ω/s)")
    axes[1].legend(loc="upper right", fontsize=8)
    annotate_compressed_regions(axes[1], segments)

    setup_warped_time_axis(axes[1], segments)
    axes[0].set_title("平滑电压导数与派生量")
    axes[1].set_xlabel("时间")
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)

    stable_points = int(np.sum(valid_mask))
    dv_median = float(np.nanmedian(dv_dq[valid_mask])) if stable_points else float("nan")
    dR_median = float(np.nanmedian(dR_dt[valid_mask])) if stable_points else float("nan")

    return {
        "img_b64": base64.b64encode(buf.read()).decode("ascii"),
        "stable_points": stable_points,
        "window_seconds": float(window_seconds),
        "power_rel_epsilon": float(power_rel_epsilon),
        "max_abs_du_dt": float(max_abs_du_dt),
        "dv_dq_median": dv_median,
        "dR_dt_median": dR_median,
    }


def _soc_curve_plot(aux_res: Optional[Dict[str, object]],
                    *,
                    title: str,
                    ylabel: str,
                    event_label_map: Dict[str, str]) -> Optional[dict]:
    """Render SOC vs time using aux data with event markers and jump annotations."""
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import numpy as _np
    except Exception:
        return None

    if not isinstance(aux_res, dict):
        return None

    data = aux_res.get("aux_data")
    if not isinstance(data, pd.DataFrame) or data.empty:
        return None

    try:
        _setup_font()
    except Exception:
        pass

    try:
        t = pd.to_datetime(data.get("_Time"), errors='coerce')
    except Exception:
        return None
    if t.isna().all():
        return None

    soc_col: Optional[str] = None
    meta = aux_res.get("aux_meta")
    if isinstance(meta, dict):
        cand = meta.get("soc_col")
        if isinstance(cand, str) and cand in data.columns:
            soc_col = cand
    if soc_col is None:
        for col in data.columns:
            col_str = str(col)
            col_norm = col_str.replace(' ', '').lower()
            if '_time' in col_norm:
                continue
            if 'soc' in col_norm and 'temp' not in col_norm and 'deriv' not in col_norm:
                soc_col = col
                break
    if soc_col is None:
        return None

    soc_raw = pd.to_numeric(data[soc_col], errors='coerce')
    if soc_raw.notna().sum() < 5:
        return None

    finite_soc = soc_raw[soc_raw.notna()]
    if finite_soc.empty:
        return None

    scale_factor = 100.0 if float(finite_soc.max()) <= 1.5 else 1.0
    soc_vals = soc_raw * scale_factor

    events_df = aux_res.get("aux_events")
    data_start = t.min() if len(t) else None
    data_end = t.max() if len(t) else None
    segments = compute_time_warp_segments(
        events_df if isinstance(events_df, pd.DataFrame) else None,
        data_start=data_start,
        data_end=data_end,
    )
    t_plot = apply_time_warp(t, segments)

    fig, ax = plt.subplots(figsize=(14, 6), dpi=160)
    ax.plot(t_plot, soc_vals, lw=1.2, color="#ff7f0e")
    ax.set_title(title)
    ax.set_ylabel(ylabel)
    ax.grid(True, linestyle='--', linewidth=0.6, alpha=0.35)

    total_span_disp = (t_plot.iloc[-1] - t_plot.iloc[0]).total_seconds() if len(t_plot) > 1 else 0.0
    min_gap_sec = max(5, int(total_span_disp * 0.01)) if total_span_disp > 0 else 5

    y_arr = soc_vals.to_numpy()
    mask_finite = _np.isfinite(y_arr)
    if mask_finite.any():
        y_min = float(_np.nanmin(y_arr[mask_finite]))
        y_max = float(_np.nanmax(y_arr[mask_finite]))
    else:
        y_min, y_max = 0.0, 1.0
    yrange = max(1e-6, y_max - y_min)

    if isinstance(events_df, pd.DataFrame) and len(events_df):
        try:
            ev = events_df.copy()
            ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
            sel = ev[ev['event_type'].isin(event_label_map.keys())]
            sel = sel.dropna(subset=['time']).sort_values('time')
            if len(sel):
                sel_times = apply_time_warp(sel['time'], segments)
                level_cycle = [-3, -2, -1, 0, 1, 2, 3]
                li = 0
                prev_t_disp: Optional[pd.Timestamp] = None
                for (_, row), tt_disp in zip(sel.iterrows(), sel_times):
                    if pd.isna(tt_disp):
                        continue
                    if prev_t_disp is not None and (tt_disp - prev_t_disp).total_seconds() < min_gap_sec:
                        li = (li + 1) % len(level_cycle)
                    else:
                        li = 0
                    prev_t_disp = tt_disp
                    ax.axvline(tt_disp, linestyle='--', linewidth=1.0, color='#666666', alpha=0.9)
                    et = str(row.get('event_type', ''))
                    label = event_label_map.get(et, et)
                    time_str = ''
                    tt_real = row.get('time')
                    try:
                        tt_fmt = pd.to_datetime(tt_real)
                        if pd.notna(tt_fmt):
                            time_str = tt_fmt.strftime('%H:%M')
                    except Exception:
                        time_str = ''
                    if time_str:
                        label = f"{label}\n{time_str}"
                    lev = level_cycle[li]
                    va = 'bottom' if lev >= 0 else 'top'
                    ha = 'right' if (li % 2 == 0) else 'left'
                    y_text = y_max + 0.08 * yrange * lev
                    try:
                        ax.text(tt_disp, y_text, label, rotation=90, va=va, ha=ha, fontsize=9)
                    except Exception:
                        pass
        except Exception:
            pass

    diff = soc_vals.diff()
    valid_mask = (~soc_vals.isna()) & (~soc_vals.shift(1).isna())
    diff = diff.where(valid_mask)
    diff_abs = diff.abs()
    finite_diff = diff_abs.dropna()
    threshold = 2.0
    if len(finite_diff):
        try:
            med = float(finite_diff.median())
        except Exception:
            med = 0.0
        try:
            mad = float(_np.nanmedian(_np.abs(finite_diff - med)))
        except Exception:
            mad = 0.0
        try:
            p95 = float(_np.nanpercentile(finite_diff, 95))
        except Exception:
            p95 = 0.0
        try:
            p99 = float(_np.nanpercentile(finite_diff, 99))
        except Exception:
            p99 = 0.0
        candidates = [c for c in (2.0, med + 6 * mad, p95, p99) if _np.isfinite(c) and c > 0]
        if candidates:
            threshold = max(candidates)
    threshold = float(threshold)

    jump_records: List[dict] = []
    if diff_abs.notna().any():
        jump_idx = diff_abs[diff_abs >= threshold].index
        for idx in jump_idx:
            delta = diff.iloc[idx]
            val = soc_vals.iloc[idx]
            if pd.isna(delta) or pd.isna(val):
                continue
            tt_real = t.iloc[idx]
            tt_disp = t_plot.iloc[idx]
            if pd.isna(tt_real) or pd.isna(tt_disp):
                continue
            jump_records.append({
                'idx': idx,
                'time': pd.to_datetime(tt_real),
                'time_disp': pd.to_datetime(tt_disp),
                'value': float(val),
                'delta': float(delta),
            })

    if jump_records:
        times_disp = [rec['time_disp'] for rec in jump_records]
        values = [rec['value'] for rec in jump_records]
        try:
            ax.scatter(times_disp, values, color='#d62728', s=38, zorder=4,
                       edgecolors='#ffffff', linewidths=0.7)
        except Exception:
            ax.scatter(times_disp, values, color='#d62728', s=38, zorder=4)
        annotate_candidates = sorted(jump_records, key=lambda r: abs(r['delta']), reverse=True)
        annotate_limit = 12
        annotate_set = {rec['idx'] for rec in annotate_candidates[:annotate_limit]}
        level_cycle_jump = [1, 2, -1, -2, 3, -3]
        lj = 0
        prev_t_jump: Optional[pd.Timestamp] = None
        for rec in sorted(jump_records, key=lambda r: (r['time'] if pd.notna(r['time']) else pd.Timestamp.max)):
            tt_disp = rec['time_disp']
            if prev_t_jump is not None and (tt_disp - prev_t_jump).total_seconds() < min_gap_sec:
                lj = (lj + 1) % len(level_cycle_jump)
            else:
                lj = 0
            prev_t_jump = tt_disp
            if rec['idx'] not in annotate_set:
                continue
            delta = rec['delta']
            sign = '+' if delta >= 0 else '-'
            label = f"Δ{sign}{abs(delta):.1f}%"
            lev = level_cycle_jump[lj]
            va = 'bottom' if lev >= 0 else 'top'
            y_offset = 0.06 * yrange * lev
            try:
                ax.text(tt_disp, rec['value'] + y_offset, label,
                        color='#d62728', fontsize=9, ha='center', va=va)
            except Exception:
                pass

    annotate_compressed_regions(ax, segments)
    setup_warped_time_axis(ax, segments)

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format='png', bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    img_b64 = base64.b64encode(buf.read()).decode('ascii')

    return {
        'img_b64': img_b64,
        'threshold': threshold,
        'jump_points': jump_records,
        'scale_factor': scale_factor,
    }


def _format_event_time(ts) -> str:
    try:
        dt = pd.to_datetime(ts)
        if pd.isna(dt):
            return ''
        return dt.strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        return ''


def _collect_event_pairs(events_df: pd.DataFrame,
                         start_type: str,
                         end_type: str) -> List[tuple[pd.Series, pd.Series]]:
    if events_df is None or not len(events_df):
        return []
    ev = events_df.copy()
    try:
        ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
    except Exception:
        return []
    ev = ev.dropna(subset=['time']).sort_values('time')
    if ev.empty:
        return []
    starts = ev[ev['event_type'] == start_type]
    ends = ev[ev['event_type'] == end_type]
    if starts.empty or ends.empty:
        return []
    pairs: List[tuple[pd.Series, pd.Series]] = []
    remaining_ends = ends.copy()
    for _, start_row in starts.iterrows():
        candidate = remaining_ends[remaining_ends['time'] >= start_row['time']]
        if candidate.empty:
            continue
        end_idx = candidate.index[0]
        end_row = remaining_ends.loc[end_idx]
        pairs.append((start_row, end_row))
        remaining_ends = remaining_ends.drop(end_idx)
        if remaining_ends.empty:
            break
    return pairs


def _voltage_transition_items(cells_res: Dict[str, object],
                              start_event: str,
                              end_event: str,
                              *,
                              start_label: str,
                              end_label: str,
                              x_label: str,
                              y_label: str,
                              title_builder,
                              max_cycles: int = 6) -> dict:
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import numpy as _np
    except Exception:
        return {'items': [], 'total': 0, 'shown': 0}

    data = cells_res.get('data')
    cells_df = cells_res.get('cells_df')
    events_df = cells_res.get('events')
    if data is None or cells_df is None or events_df is None:
        return {'items': [], 'total': 0, 'shown': 0}

    try:
        tseries = pd.to_datetime(data.get('_Time')) if hasattr(data, 'get') else pd.to_datetime(data['_Time'])  # type: ignore
    except Exception:
        tseries = None
    if tseries is None or not len(tseries):
        return {'items': [], 'total': 0, 'shown': 0}

    pairs = _collect_event_pairs(events_df, start_event, end_event)
    total_pairs = len(pairs)
    if total_pairs == 0:
        return {'items': [], 'total': 0, 'shown': 0}

    def _nearest_idx(ts: pd.Timestamp) -> Optional[int]:
        if ts is None or pd.isna(ts) or tseries is None or not len(tseries):
            return None
        try:
            deltas = (tseries - ts).abs()
            idx = int(deltas.argmin())
            if pd.isna(deltas.iloc[idx]):
                return None
            return idx
        except Exception:
            return None

    results: List[dict] = []
    shown = 0
    for cycle_idx, (start_row, end_row) in enumerate(pairs[:max_cycles], start=1):
        start_time = pd.to_datetime(start_row.get('time'))
        end_time = pd.to_datetime(end_row.get('time'))
        start_idx = _nearest_idx(start_time)
        end_idx = _nearest_idx(end_time)
        if start_idx is None or end_idx is None:
            continue
        try:
            start_series = pd.to_numeric(cells_df.iloc[int(start_idx)], errors='coerce')
            end_series = pd.to_numeric(cells_df.iloc[int(end_idx)], errors='coerce')
        except Exception:
            continue
        combined = pd.DataFrame({'start': start_series, 'end': end_series})
        ordered_cols = [col for col in cells_df.columns if col in combined.index]
        combined = combined.loc[ordered_cols]
        combined = combined.dropna(how='all')
        if combined.empty:
            continue
        start_vals = combined['start'].astype(float).to_numpy()
        end_vals = combined['end'].astype(float).to_numpy()
        cols = list(combined.index)
        if len(cols) == 0:
            continue
        try:
            _setup_font()
        except Exception:
            pass
        x = _np.arange(1, len(cols) + 1)
        fig_width = max(6.0, min(18.0, len(cols) * 0.12))
        fig, ax = plt.subplots(figsize=(fig_width, 4.5), dpi=160)
        ax.plot(x, start_vals, marker='o', color='#1f77b4', label=start_label, linewidth=1.2)
        ax.plot(x, end_vals, marker='o', color='#d62728', label=end_label, linewidth=1.2)
        try:
            ax.fill_between(x, start_vals, end_vals, color='#1f77b4', alpha=0.08)
        except Exception:
            pass
        ax.set_xlabel(x_label)
        ax.set_ylabel(y_label)
        ax.grid(True, linestyle='--', linewidth=0.6, alpha=0.4)
        ax.legend(loc='best')
        labels = []
        try:
            import re as _re
            for col in cols:
                text = str(col)
                m = _re.search(r"(\d+)", text)
                labels.append(f"V{m.group(1)}" if m else text)
        except Exception:
            labels = [str(col) for col in cols]
        if len(cols) <= 40:
            ax.set_xticks(x)
            ax.set_xticklabels(labels, rotation=90, fontsize=8)
        else:
            step = max(1, len(cols) // 40)
            ax.set_xticks(x[::step])
            ax.set_xticklabels(labels[::step], rotation=90, fontsize=8)

        start_str = _format_event_time(start_time)
        end_str = _format_event_time(end_time)
        chart_title = title_builder(cycle_idx, start_str, end_str)
        ax.set_title(chart_title)
        buf = io.BytesIO()
        fig.tight_layout()
        fig.savefig(buf, format='png', bbox_inches='tight')
        plt.close(fig)
        buf.seek(0)
        img_b64 = base64.b64encode(buf.read()).decode('ascii')
        results.append({
            'title': chart_title,
            'image': img_b64,
            'start_time': start_time,
            'end_time': end_time,
            'event': start_event,
            'cycle_index': cycle_idx
        })
        shown += 1

    return {'items': results, 'total': total_pairs, 'shown': shown}


def _voltage_transition_card_cn(cells_res: Dict[str, object],
                                *,
                                start_event: str,
                                end_event: str,
                                card_title: str,
                                cycle_prefix: str,
                                start_label: str,
                                end_label: str,
                                max_cycles: int = 6) -> Optional[str]:

    def _title_builder(idx: int, start_str: str, end_str: str) -> str:
        suffix = ''
        if start_str and end_str:
            suffix = f'（{start_str} → {end_str}）'
        elif start_str:
            suffix = f'（{start_str}）'
        elif end_str:
            suffix = f'（→ {end_str}）'
        return f"{cycle_prefix} {idx}{suffix}"

    items_info = _voltage_transition_items(
        cells_res,
        start_event,
        end_event,
        start_label=start_label,
        end_label=end_label,
        x_label='电芯编号',
        y_label='电压 (V)',
        title_builder=_title_builder,
        max_cycles=max_cycles,
    )

    items = items_info['items']
    if not items:
        return None
    first_time = None
    for item in items:
        ts = item.get('start_time')
        if ts is not None and (first_time is None or (pd.notna(ts) and ts < first_time)):
            first_time = ts

    note_color = f"颜色说明：蓝色为{start_label}，红色为{end_label}。"
    html_parts = [f"<div class='card voltage-transition'><h2>{card_title}</h2>",
                  f"<p class='note'>{note_color}</p>"]
    total = items_info.get('total', len(items))
    shown = items_info.get('shown', len(items))
    if total > shown:
        html_parts.append(f"<p class='note'>仅展示前 {shown} 个周期（共 {total} 个）。</p>")
    for item in items:
        title = item['title']
        img = item['image']
        html_parts.append(f"<h3>{title}</h3><img src='data:image/png;base64,{img}' alt='{title}'/>")
    html_parts.append("</div>")
    return {
        'html': ''.join(html_parts),
        'first_time': first_time,
        'total': total,
        'shown': shown
    }

def _event_top_bottom_table_html(cells_res: Dict[str, object]) -> Optional[str]:
    """Build an HTML table listing Top5 and Bottom5 cell voltages at
    charge/discharge start/end event times.
    """
    try:
        data = cells_res.get('data')
        cells_df = cells_res.get('cells_df')
        ev = cells_res.get('events')
        if data is None or cells_df is None or ev is None or len(ev) == 0:
            return None
        tseries = pd.to_datetime(data.get('_Time')) if hasattr(data, 'get') else pd.to_datetime(data['_Time'])
        ev = ev.copy()
        ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
        label_map = {
            'charge_start': '充电开始', 'charge_end': '充电结束',
            'discharge_start': '放电开始', 'discharge_end': '放电结束',
            'power_on_failure': '上电失败',
        }
        from typing import Optional as _Opt
        def _nearest_idx(ts: pd.Timestamp) -> _Opt[int]:
            if ts is None or pd.isna(ts) or tseries is None or len(tseries) == 0:
                return None
            try:
                return int((tseries - ts).abs().argmin())
            except Exception:
                return None
        import numpy as _np, re as _re
        def _cell_label(col: str, val: float) -> str:
            m = _re.search(r"(\d+)", str(col))
            cid = m.group(1) if m else str(col)
            return f"V{cid} — {val:.3f}V"

        def _format_cells(pairs: List[tuple[str, float]], highlight_idx: int = 0) -> str:
            items = []
            for idx, (c, v) in enumerate(pairs):
                label = _cell_label(c, v)
                if idx == highlight_idx:
                    label = f"<span style='color:#d62728;font-weight:600'>{label}</span>"
                items.append(label)
            return '<br/>'.join(items)

        rows_charge: List[Dict[str, str]] = []
        rows_discharge: List[Dict[str, str]] = []

        charge_events = ev[ev['event_type'] == 'charge_end'].sort_values('time')
        for _, r in charge_events.iterrows():
            t = r['time']
            idx = _nearest_idx(t)
            if idx is None:
                continue
            row_vals = pd.to_numeric(cells_df.iloc[int(idx)], errors='coerce')
            arr = [(c, float(row_vals.get(c))) for c in cells_df.columns]
            arr = [(c, v) for c, v in arr if _np.isfinite(v)]
            if not arr:
                continue
            arr_sorted = sorted(arr, key=lambda x: x[1], reverse=True)[:5]
            t_display = pd.to_datetime(t)
            if pd.isna(t_display):
                t_str = str(t)
            else:
                t_str = t_display.strftime('%Y-%m-%d %H:%M:%S')
            rows_charge.append({
                '时刻': t_str,
                'Top5 电芯电压': _format_cells(arr_sorted),
            })

        discharge_events = ev[ev['event_type'] == 'discharge_end'].sort_values('time')
        for _, r in discharge_events.iterrows():
            t = r['time']
            idx = _nearest_idx(t)
            if idx is None:
                continue
            row_vals = pd.to_numeric(cells_df.iloc[int(idx)], errors='coerce')
            arr = [(c, float(row_vals.get(c))) for c in cells_df.columns]
            arr = [(c, v) for c, v in arr if _np.isfinite(v)]
            if not arr:
                continue
            arr_sorted = sorted(arr, key=lambda x: x[1])[:5]
            t_display = pd.to_datetime(t)
            if pd.isna(t_display):
                t_str = str(t)
            else:
                t_str = t_display.strftime('%Y-%m-%d %H:%M:%S')
            rows_discharge.append({
                '时刻': t_str,
                '最低5 电芯电压': _format_cells(arr_sorted),
            })

        if not rows_charge and not rows_discharge:
            return None

        html_parts: List[str] = []
        if rows_charge:
            df_charge = pd.DataFrame(rows_charge, columns=['时刻', 'Top5 电芯电压'])
            html_parts.append("<h3>充电结束 — Top5 电芯电压</h3>" + df_charge.to_html(index=False, escape=False))
        if rows_discharge:
            df_discharge = pd.DataFrame(rows_discharge, columns=['时刻', '最低5 电芯电压'])
            html_parts.append("<h3>放电结束 — 最低5 电芯电压</h3>" + df_discharge.to_html(index=False, escape=False))

        note = "<p class='note'>每次充/放电结束时列出前五名电芯电压，并用红色标注最大或最小的电芯。</p>"
        card = "<div class='card'><h2>充放电结束电压统计</h2>" + note + ''.join(html_parts) + "</div>"
        return card
    except Exception:
        return None


def _event_top_bottom_table_html_all_cn(cells_res: Dict[str, object]) -> Optional[str]:
    """中文报告：按每次充/放电结束列出 Top5 / Bottom5 电芯电压。"""
    try:
        data = cells_res.get('data')
        cells_df = cells_res.get('cells_df')
        ev = cells_res.get('events')
        if data is None or cells_df is None or ev is None or len(ev) == 0:
            return None
        tseries = pd.to_datetime(data.get('_Time')) if hasattr(data, 'get') else pd.to_datetime(data['_Time'])
        ev = ev.copy(); ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
        from typing import Optional as _Opt
        def _nearest_idx(ts: pd.Timestamp) -> _Opt[int]:
            if ts is None or pd.isna(ts) or tseries is None or len(tseries) == 0:
                return None
            try:
                return int((tseries - ts).abs().argmin())
            except Exception:
                return None
        import numpy as _np, re as _re
        def _cell_label(col: str, val: float) -> str:
            m = _re.search(r"(\d+)", str(col))
            cid = m.group(1) if m else str(col)
            return f"V{cid} — {val:.3f}V"
        def _format_cells(pairs: List[tuple[str, float]]) -> str:
            items = []
            for idx, (c, v) in enumerate(pairs):
                label = _cell_label(c, v)
                if idx == 0:
                    label = f"<span style='color:#d62728;font-weight:600'>{label}</span>"
                items.append(label)
            return '<br/>'.join(items)

        rows_charge: List[Dict[str, str]] = []
        rows_discharge: List[Dict[str, str]] = []

        charge_events = ev[ev['event_type'] == 'charge_end'].sort_values('time')
        for _, r in charge_events.iterrows():
            t = r['time']
            idx = _nearest_idx(t)
            if idx is None:
                continue
            row_vals = pd.to_numeric(cells_df.iloc[int(idx)], errors='coerce')
            arr = [(c, float(row_vals.get(c))) for c in cells_df.columns]
            arr = [(c, v) for c, v in arr if _np.isfinite(v)]
            if not arr:
                continue
            arr_sorted = sorted(arr, key=lambda x: x[1], reverse=True)[:5]
            t_display = pd.to_datetime(t)
            t_str = t_display.strftime('%Y-%m-%d %H:%M:%S') if pd.notna(t_display) else str(t)
            rows_charge.append({
                '时刻': t_str,
                'Top5 电芯电压': _format_cells(arr_sorted),
            })

        discharge_events = ev[ev['event_type'] == 'discharge_end'].sort_values('time')
        for _, r in discharge_events.iterrows():
            t = r['time']
            idx = _nearest_idx(t)
            if idx is None:
                continue
            row_vals = pd.to_numeric(cells_df.iloc[int(idx)], errors='coerce')
            arr = [(c, float(row_vals.get(c))) for c in cells_df.columns]
            arr = [(c, v) for c, v in arr if _np.isfinite(v)]
            if not arr:
                continue
            arr_sorted = sorted(arr, key=lambda x: x[1])[:5]
            t_display = pd.to_datetime(t)
            t_str = t_display.strftime('%Y-%m-%d %H:%M:%S') if pd.notna(t_display) else str(t)
            rows_discharge.append({
                '时刻': t_str,
                '最低5 电芯电压': _format_cells(arr_sorted),
            })

        if not rows_charge and not rows_discharge:
            return None

        html_parts: List[str] = []
        if rows_charge:
            df_charge = pd.DataFrame(rows_charge, columns=['时刻', 'Top5 电芯电压'])
            html_parts.append("<h3>充电结束 — Top5 电芯电压</h3>" + df_charge.to_html(index=False, escape=False))
        if rows_discharge:
            df_discharge = pd.DataFrame(rows_discharge, columns=['时刻', '最低5 电芯电压'])
            html_parts.append("<h3>放电结束 — 最低5 电芯电压</h3>" + df_discharge.to_html(index=False, escape=False))

        note = "<p class='note'>每次充/放电结束时列出前五名电芯电压，并用红色标注最大或最小的电芯。</p>"
        card = "<div class='card'><h2>充放电结束电压统计</h2>" + note + ''.join(html_parts) + "</div>"
        return card
    except Exception:
        return None


def _guess_dataset_root(cells_res: Dict[str, object], aux_res: Optional[Dict[str, object]] = None) -> Optional[str]:
    root = None
    try:
        if isinstance(cells_res, dict):
            root = cells_res.get("dataset_root")
            if not root:
                folder = cells_res.get("cells_folder")
                if isinstance(folder, str) and folder:
                    root = os.path.abspath(os.path.join(folder, os.pardir))
        if not root and isinstance(aux_res, dict):
            root = aux_res.get("dataset_root")
            if not root:
                folder = aux_res.get("aux_folder")
                if isinstance(folder, str) and folder:
                    root = os.path.abspath(os.path.join(folder, os.pardir))
    except Exception:
        root = None
    return root

def _cells_aux_section(cells_res: Dict[str, object], aux_res: Optional[Dict[str, object]] = None):
    """Use legacy _make_html to create a temp HTML, then extract styles/body."""
    data         = cells_res.get("data")
    events_df    = cells_res.get("events")
    stats        = cells_res.get("stats", {})
    charge_tables= cells_res.get("charge_tables", [])
    discharge_tables = cells_res.get("discharge_tables", [])
    extremes     = cells_res.get("extremes", {})
    img_cells_b64= cells_res.get("img_cells_b64", "")
    img_deltaV_b64 = cells_res.get("img_deltaV_b64", "")
    img_cell_dev_b64 = cells_res.get("img_cell_dev_b64", "")
    cell_dev_baseline = cells_res.get("cell_dev_baseline", "median")
    img_cell_dev_extremes_b64 = cells_res.get("img_cell_dev_extremes_b64", "")
    img_cell_voltage_extremes_b64 = cells_res.get("img_cell_voltage_extremes_b64", "")
    img_cell_dev_abs_extremes_b64 = cells_res.get("img_cell_dev_abs_extremes_b64", "")

    aux_img_b64, aux_events, aux_meta = None, None, None
    if aux_res:
        aux_img_b64 = aux_res.get("aux_img_b64")
        aux_events  = aux_res.get("aux_events")
        aux_meta    = aux_res.get("aux_meta")

    tmp_fd, tmp = tempfile.mkstemp(prefix="_tmp_cells_aux_", suffix=".html", dir=os.getcwd())
    os.close(tmp_fd)
    try:
        try:
            date_str = ""
            if data is not None:
                tser = pd.to_datetime(data.get("_Time")) if hasattr(data, 'get') else pd.to_datetime(data["_Time"])  # type: ignore
                ts_min = pd.to_datetime(tser, errors='coerce').min()
                if pd.notna(ts_min):
                    date_str = ts_min.strftime('%Y-%m-%d')
            title_cn = f"BMS充放电测试报告（{date_str}）" if date_str else "BMS充放电测试报告"
        except Exception:
            title_cn = "BMS充放电测试报告"
        dataset_root = _guess_dataset_root(cells_res, aux_res)
        seg_df_summary = _seg_df_for_summary(cells_res, aux_res)
        _make_html(
            tmp,
            img_cells_b64,
            img_deltaV_b64,
            img_cell_dev_b64=img_cell_dev_b64,
            img_cell_dev_extremes_b64=img_cell_dev_extremes_b64,
            img_cell_voltage_extremes_b64=img_cell_voltage_extremes_b64,
            img_cell_dev_abs_extremes_b64=img_cell_dev_abs_extremes_b64,
            events_df=events_df,
            stats=stats,
            charge_tables=charge_tables,
            discharge_tables=discharge_tables,
            extremes=extremes,
            aux_img_b64=aux_img_b64,
            aux_events=aux_events,
            aux_meta=aux_meta,
            title=title_cn,
            seg_df_for_summary=seg_df_summary,
            dataset_root=dataset_root,
            cell_dev_baseline=cell_dev_baseline,
            aux_res=aux_res,
        )
        with open(tmp, "r", encoding="utf-8") as f:
            html = f.read()
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass
    styles, body = extract_styles_and_body(html)
    return {"styles": styles, "body": body}


def _cells_aux_section_avg(cells_res: Dict[str, object], aux_res: Optional[Dict[str, object]] = None):
    """Like _cells_aux_section, plus append Avg Voltage chart, Top/Bottom table, and efficiency card."""
    data         = cells_res.get("data")
    events_df    = cells_res.get("events")
    stats        = cells_res.get("stats", {})
    charge_tables= cells_res.get("charge_tables", [])
    discharge_tables = cells_res.get("discharge_tables", [])
    extremes     = cells_res.get("extremes", {})
    img_cells_b64= cells_res.get("img_cells_b64", "")
    img_deltaV_b64 = cells_res.get("img_deltaV_b64", "")
    img_cell_dev_b64 = cells_res.get("img_cell_dev_b64", "")
    cell_dev_baseline = cells_res.get("cell_dev_baseline", "median")
    img_cell_dev_extremes_b64 = cells_res.get("img_cell_dev_extremes_b64", "")
    img_cell_voltage_extremes_b64 = cells_res.get("img_cell_voltage_extremes_b64", "")
    img_cell_dev_abs_extremes_b64 = cells_res.get("img_cell_dev_abs_extremes_b64", "")

    aux_img_b64, aux_events, aux_meta = None, None, None
    if aux_res:
        aux_img_b64 = aux_res.get("aux_img_b64")
        aux_events  = aux_res.get("aux_events")
        aux_meta    = aux_res.get("aux_meta")

    tmp_fd, tmp = tempfile.mkstemp(prefix="_tmp_cells_aux_", suffix=".html", dir=os.getcwd())
    os.close(tmp_fd)
    try:
        try:
            date_str = ""
            if data is not None:
                tser = pd.to_datetime(data.get("_Time")) if hasattr(data, 'get') else pd.to_datetime(data["_Time"])  # type: ignore
                ts_min = pd.to_datetime(tser, errors='coerce').min()
                if pd.notna(ts_min):
                    date_str = ts_min.strftime('%Y-%m-%d')
            title_cn = f"BMS充放电测试报告（{date_str}）" if date_str else "BMS充放电测试报告"
        except Exception:
            title_cn = "BMS充放电测试报告"
        dataset_root = _guess_dataset_root(cells_res, aux_res)
        seg_df_summary = _seg_df_for_summary(cells_res, aux_res)
        _make_html(
            tmp,
            img_cells_b64,
            img_deltaV_b64,
            img_cell_dev_b64=img_cell_dev_b64,
            img_cell_dev_extremes_b64=img_cell_dev_extremes_b64,
            img_cell_voltage_extremes_b64=img_cell_voltage_extremes_b64,
            img_cell_dev_abs_extremes_b64=img_cell_dev_abs_extremes_b64,
            events_df=events_df,
            stats=stats,
            charge_tables=charge_tables,
            discharge_tables=discharge_tables,
            extremes=extremes,
            aux_img_b64=aux_img_b64,
            aux_events=aux_events,
            aux_meta=aux_meta,
            title=title_cn,
            seg_df_for_summary=seg_df_summary,
            dataset_root=dataset_root,
            cell_dev_baseline=cell_dev_baseline,
            aux_res=aux_res,
        )
        with open(tmp, "r", encoding="utf-8") as f:
            html = f.read()
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass

    # Insert/append extra cards
    try:
        # 能量效率卡片 & 表计效率卡片：插在“极值标注（开始/末端）”之前（位于数据总结之后）
        try:
            cyc_html = render_cycles_card(cells_res, aux_res, current_threshold_A=0.5)
        except Exception:
            cyc_html = None
        try:
            from . import efficiency_embed as _eff_embed
            eff_card = _eff_embed.render_efficiency_card(cells_res, aux_res)
        except Exception:
            eff_card = None
        if isinstance(cyc_html, str) and cyc_html.strip():
            merged_block = cyc_html + (eff_card or "")
            insert_pos = -1
            for key in ['极值标注（开始/末端）', '极值标注', '<h2>极值标注']:
                p = html.find(key)
                if p != -1:
                    insert_pos = p; break
            if insert_pos != -1:
                html = html[:insert_pos] + merged_block + html[insert_pos:]
            else:
                body_pos = html.find('<body>')
                if body_pos != -1:
                    body_pos_end = html.find('>', body_pos)
                    if body_pos_end != -1:
                        html = html[:body_pos_end+1] + merged_block + html[body_pos_end+1:]
                else:
                    html = merged_block + html
        elif eff_card:
            insert_pos = -1
            for key in ['极值标注（开始/末端）', '极值标注', '<h2>极值标注']:
                p = html.find(key)
                if p != -1:
                    insert_pos = p; break
            if insert_pos != -1:
                html = html[:insert_pos] + eff_card + html[insert_pos:]
            else:
                body_pos = html.find('<body>')
                if body_pos != -1:
                    body_pos_end = html.find('>', body_pos)
                    if body_pos_end != -1:
                        html = html[:body_pos_end+1] + eff_card + html[body_pos_end+1:]
                else:
                    html = eff_card + html

        # 1.5) 充放电统计（总览）卡片：同样插在“极值标注”之前
        try:
            from .cycles import render_cd_overview_card as _render_cd_overview_card
            cd_html = _render_cd_overview_card(cells_res, aux_res)
        except Exception:
            cd_html = None
        if isinstance(cd_html, str) and cd_html.strip():
            insert_pos = -1
            for key in ['极值标注（开始/末端）', '极值标注', '<h2>极值标注']:
                p = html.find(key)
                if p != -1:
                    insert_pos = p; break
            if insert_pos != -1:
                html = html[:insert_pos] + cd_html + html[insert_pos:]
            else:
                body_pos = html.find('<body>')
                if body_pos != -1:
                    body_pos_end = html.find('>', body_pos)
                    if body_pos_end != -1:
                        html = html[:body_pos_end+1] + cd_html + html[body_pos_end+1:]
                else:
                    html = cd_html + html

        # 2) 其他卡片（平均电压、Top/Bottom）仍放在末尾
        parts_end: List[str] = []
        cards_info: List[dict] = []
        discharge_info = _voltage_transition_card_cn(
            cells_res,
            start_event='discharge_start',
            end_event='discharge_end',
            card_title='放电过程电芯电压变化',
            cycle_prefix='放电周期',
            start_label='放电开始',
            end_label='放电结束'
        )
        if discharge_info:
            cards_info.append(discharge_info)
        charge_info = _voltage_transition_card_cn(
            cells_res,
            start_event='charge_start',
            end_event='charge_end',
            card_title='充电过程电芯电压变化',
            cycle_prefix='充电周期',
            start_label='充电开始',
            end_label='充电结束'
        )
        if charge_info:
            cards_info.append(charge_info)
        if cards_info:
            def _card_key(item):
                ts = item.get('first_time')
                if ts is None or (isinstance(ts, pd.Timestamp) and pd.isna(ts)):
                    return pd.Timestamp.max
                return ts
            cards_info.sort(key=_card_key)
            parts_end.extend(card['html'] for card in cards_info)
        soc_plot = _soc_curve_plot(
            aux_res,
            title="SOC 演化曲线",
            ylabel="SOC (%)",
            event_label_map={
                'charge_start': '充电开始',
                'charge_end': '充电结束',
                'discharge_start': '放电开始',
                'discharge_end': '放电结束',
                'charge_interrupt': '充电中断',
                'charge_resume': '充电继续',
                'discharge_interrupt': '放电中断',
                'discharge_resume': '放电继续',
                'power_on_failure': '上电失败',
            }
        )
        if soc_plot:
            threshold = soc_plot.get('threshold')
            jump_points = soc_plot.get('jump_points') or []
            if threshold is not None and pd.notna(threshold):
                thr_str = f"{threshold:.1f}%"
            else:
                thr_str = "N/A"
            if jump_points:
                note_soc = (
                    f"红色圆点标记 SOC 跳变（ΔSOC ≥ {thr_str}，共 {len(jump_points)} 处），"
                    "并以文本显示瞬时ΔSOC；灰色虚线对应充/放电开始/结束、上电失败及中断/继续等事件。"
                    "时间轴沿用压缩处理，对长时间搁置段自动折叠。"
                )
            else:
                note_soc = (
                    f"本次未检测到 SOC 跳变（阈值 ΔSOC ≥ {thr_str}）。灰色虚线对应充/放电开始/结束、"
                    "上电失败及中断/继续等事件，时间轴沿用压缩处理。"
                )
            parts_end.append(
                "<div class='card'><h2>SOC 演化曲线</h2>"
                f"<p class='note'>{note_soc}</p>"
                f"<img src='data:image/png;base64,{soc_plot['img_b64']}' alt='SOC 曲线'/></div>"
            )
        avg_img = _avg_voltage_img_b64(cells_res)
        if avg_img:
            parts_end.append(f"<div class=\"card\"><h2>平均单体电压</h2><img src='data:image/png;base64,{avg_img}'/></div>")
        rack_avg_img = _avg_voltage_rack_img_b64(cells_res)
        if rack_avg_img:
            parts_end.append("<div class='card'><h2>平均单体电压（三列机架示意）</h2>"
                             "<p class='note'>以全程单体电压均值填充机架示意，颜色越暖电压越高。</p>"
                             f"<img src='data:image/png;base64,{rack_avg_img}' style='max-width:960px'/>"
                             "</div>")
        tbl = _event_top_bottom_table_html_all_cn(cells_res)
        if tbl:
            parts_end.append(tbl)
        ui_plots = []
        charge_plot = _cell_phase_ui_plot_combined(cells_res, aux_res, "charge")
        if charge_plot and charge_plot.get("img_b64"):
            ui_plots.append(("充电阶段", charge_plot["img_b64"]))
        discharge_plot = _cell_phase_ui_plot_combined(cells_res, aux_res, "discharge")
        if discharge_plot and discharge_plot.get("img_b64"):
            ui_plots.append(("放电阶段", discharge_plot["img_b64"]))
        if ui_plots:
            note = (
                "仅保留对应阶段，并过滤停充/停放引起的瞬时跳变，展示单体电压除以包电流(U/I)的随时间变化，"
                "辅助观察等效内阻趋势。"
            )
            parts = ["<div class='card'><h2>电芯 U/I 曲线</h2>", f"<p class='note'>{note}</p>"]
            for phase_label, img_b64 in ui_plots:
                parts.append(
                    f"<h3>{phase_label}</h3><img src='data:image/png;base64,{img_b64}' "
                    f"alt='Cells {phase_label} U/I' style='max-width:960px'>"
                )
            parts.append("</div>")
            parts_end.append("".join(parts))
        dv_plot = _derived_voltage_metrics_plot(cells_res, aux_res)
        if dv_plot and dv_plot.get("img_b64"):
            def _fmt_val(val: float, unit: str) -> str:
                try:
                    if val is None or not np.isfinite(val):
                        return "N/A"
                    return f"{val:.4f}{unit}"
                except Exception:
                    return "N/A"
            note = (
                f"基于 {dv_plot.get('window_seconds', 1.0):.1f}s 中值平滑与功率稳定阈值 ε={dv_plot.get('power_rel_epsilon', 0.02):.2%}，"
                f"仅在 |dU/dt| ≤ {dv_plot.get('max_abs_du_dt', 0.01):.4f}V/s 且 |I| ≥ 5A、功率变化满足阈值时更新派生量。"
                f" 稳定点数：{dv_plot.get('stable_points', 0)}，dv/dq 中位值：{_fmt_val(dv_plot.get('dv_dq_median'), ' Ω/s')}，"
                f"dR/dt 中位值：{_fmt_val(dv_plot.get('dR_dt_median'), ' Ω/s')}。"
            )
            parts_end.append(
                "<div class='card'><h2>电压导数派生量（dv/dq, dR/dt）</h2>"
                f"<p class='note'>{note}</p>"
                f"<img src='data:image/png;base64,{dv_plot['img_b64']}' alt='dv/dq & dR/dt' style='max-width:960px'></div>"
            )
        if parts_end:
            html = html.replace('</body></html>', "".join(parts_end) + '</body></html>')
    except Exception:
        pass

    styles, body = extract_styles_and_body(html)
    return {"styles": styles, "body": body}


def compose_merged_html(cells_res: Dict[str,object],
                        aux_res: Optional[Dict[str,object]],
                        temps_section: Optional[Dict[str,str]],
                        faults_section: Optional[Dict[str,str]],
                        hybrid_section: Optional[Dict[str,str]],
                        out_path: str,
                        export_pdf: bool = False,
                        export_png: bool = False) -> str:
    """Write a single merged HTML (Cells+Aux+Temps+Faults）。"""
    sec1 = _cells_aux_section_avg(cells_res, aux_res)
    css_list = list(sec1["styles"])
    body_parts = [f"<section id='cells-aux'>{sec1['body']}</section>"]

    if hybrid_section is not None:
        css_list += hybrid_section.get("styles", [])
        body_parts.append(f"<section id='hybrid'>{hybrid_section.get('body','')}</section>")

    if temps_section is not None:
        css_list += temps_section.get("styles", [])
        body_parts.append(f"<section id='temps'>{temps_section.get('body','')}</section>")
        
    if faults_section is not None:
        css_list += faults_section.get("styles", [])
        body_parts.append(f"<section id='faults'>{faults_section.get('body','')}</section>")

    css = merge_css(css_list)
    # 总结说明（汇总）
    summary = """
    <div class='card'>
      <details><summary>📘 指标说明（汇总）</summary>
        <h4>温度报告（T1/T2/T3）</h4>
        <ul>
          <li><b>ΔT（温差）</b>：同一时刻“最热−最冷”。ΔT越小越好；报告含 ΔT最大/ΔT P95/开始ΔT/末尾ΔT 与 ΔT>3℃、>5℃占比。</li>
          <li><b>平均温度(°C)</b>、<b>波动STD(°C)</b>、<b>范围(max−min,°C)</b>、<b>Top3热电芯驻留(%)</b>、<b>峰值升降温率(°C/h)</b>、<b>包级 |dT/dt| P95(°C/h)</b> 等见温度卡片。</li>
          <li><b>Cells + Aux（按窗口）</b>：slope_Vps/ΔV/var 等排名指标用于定位异常窗口。</li>
          <li><b>容量/能量与效率</b>：按“充→放”周期统计容量(Ah)、能量(Wh)及效率，详见相应卡片。</li>
        </ul>
      </details>
    </div>
    """
    html = f"<!doctype html><html><head><meta charset='utf-8'><title>BMS 综合报告（Cells+Aux+Temps+Faults）</title><style>{css}</style></head><body>" + \
           "\n<hr/>\n".join(body_parts + [summary]) + \
           "</body></html>"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    abs_html = os.path.abspath(out_path)

    # Best-effort: also render a PDF and long PNG next to the HTML
    try:
        from . import export as _export
        base, _ = os.path.splitext(abs_html)
        pdf_p = (base + ".pdf") if export_pdf else None
        png_p = (base + ".png") if export_png else None
        if pdf_p or png_p:
            _export.export_html(abs_html, pdf_path=pdf_p, png_path=png_p)
    except Exception:
        pass
    # Update summary workbook (Summary.xlsx / Summary-sum.xlsx) (best-effort)
    try:
        from .summary import update_summary_excel as _update_summary_excel
        hybrid_meta = hybrid_section.get("meta") if isinstance(hybrid_section, dict) else None
        excel_path = _update_summary_excel(report_path=abs_html, cells_res=cells_res, aux_res=aux_res, hybrid_meta=hybrid_meta)
        print("[SUMMARY]", excel_path, "exists?", os.path.exists(excel_path) if excel_path else None)
    except Exception as exc:
        import traceback
        print("[SUMMARY] failed:", exc)
        traceback.print_exc()


    return abs_html


def compose_cells_aux_html(cells_res: Dict[str, object],
                           aux_res: Optional[Dict[str, object]],
                           out_path: str,
                           export_pdf: bool = False,
                           export_png: bool = False) -> str:
    """写出单一 Cells+Aux HTML（含平均电压图/TopBottom表/容量效率卡片），用于 CLI run-cells-aux。"""
    sec = _cells_aux_section_avg(cells_res, aux_res)
    css = merge_css(sec.get("styles", []))
    # 页面 <title> 也沿用“BMS充放电测试报告（YYYY-MM-DD）”格式
    try:
        data = cells_res.get("data") if isinstance(cells_res, dict) else None
        date_str = ""
        if data is not None:
            tser = pd.to_datetime(data.get("_Time")) if hasattr(data, 'get') else pd.to_datetime(data["_Time"])  # type: ignore
            ts_min = pd.to_datetime(tser, errors='coerce').min()
            if pd.notna(ts_min):
                date_str = ts_min.strftime('%Y-%m-%d')
        page_title = f"BMS充放电测试报告（{date_str}）" if date_str else "BMS充放电测试报告"
    except Exception:
        page_title = "BMS充放电测试报告"
    html = f"<!doctype html><html><head><meta charset='utf-8'><title>{page_title}</title><style>{css}</style></head><body>{sec.get('body','')}</body></html>"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    # 顺带导出 PDF/PNG（尽力而为）
    try:
        from . import export as _export
        base, _ = os.path.splitext(os.path.abspath(out_path))
        pdf_p = (base + '.pdf') if export_pdf else None
        png_p = (base + '.png') if export_png else None
        if pdf_p or png_p:
            _export.export_html(out_path, pdf_path=pdf_p, png_path=png_p)
    except Exception:
        pass
    # Update summary workbook (Summary.xlsx / Summary-sum.xlsx) (best-effort)
    try:
        from .summary import update_summary_excel as _update_summary_excel
        _update_summary_excel(report_path=os.path.abspath(out_path), cells_res=cells_res, aux_res=aux_res)
    except Exception:
        pass
    return os.path.abspath(out_path)

def _seg_df_for_summary(cells_res: Dict[str, object],
                        aux_res: Optional[Dict[str, object]]) -> Optional[pd.DataFrame]:
    """Best-effort helper to fetch per-segment 积分结果 for summary power display."""
    if not aux_res:
        return None
    try:
        metrics = compute_cycle_metrics(cells_res, aux_res)
        seg_df = metrics.get("seg_df") if isinstance(metrics, dict) else None
        if isinstance(seg_df, pd.DataFrame) and len(seg_df):
            return seg_df
    except Exception:
        return None
    return None
