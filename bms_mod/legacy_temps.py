# -*- coding: utf-8 -*-
"""
BMS 单电芯温度报告 — pro v3.6.12  (稳定版)
- 三组(Temp1/2/3)默认表头左移 1 列；可通过 --header-left-TempX 修改
- 统一的绘图保存助手 _fig_to_b64()，避免 tight_layout 偶发报错
- TOP1（均温/波动/范围/升温/降温）曲线：轻微加粗(lw=1.4) + 箭头必现
- 升温/降温峰值：箭头标注（高 zorder，白底，不裁剪）
- 报告里已去掉：数据完整性/覆盖率、列规范化映射
"""

import os, re, io, base64, argparse, datetime as _dt
from typing import List, Dict, Tuple, Optional
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.dates import AutoDateLocator, DateFormatter
from .timewarp import (
    compute_time_warp_segments,
    apply_time_warp,
    annotate_compressed_regions,
    setup_warped_time_axis,
)

def _print_first_row_groups(groups, stage='初始'):
    import re as _re
    if not isinstance(groups, dict):
        return
    # 仅对传入的有效组逐一打印，不再输出“未找到 …”提示
    keys = [k for k in ['Temp1','Temp2','Temp3'] if k in groups]
    for grp in keys:
        g = groups.get(grp, {})
        gdf = g.get("df", None) if isinstance(g, dict) else None
        if gdf is None or getattr(gdf, "empty", True):
            continue
        temp_cols = [c for c in gdf.columns if c != "_Time"]
        def _idxnum(c):
            m = _re.search(r"(\d+)", c)
            return int(m.group(1)) if m else 10**6
        cols_sorted = sorted(temp_cols, key=_idxnum)[:50]
        row = gdf.iloc[0]
        parts = []
        for c in cols_sorted:
            v = row.get(c, float('nan'))
            try:
                v = float(v)
            except Exception:
                v = float('nan')
            parts.append(f"{c}={v if not (v!=v) else 'NaN'}")
        print(f"[检查-{stage}] {grp} 第一行前50个电芯：", flush=True)
        print(", ".join(parts), flush=True)

# ----------------- 视觉/保存辅助 -----------------
def _ensure_chinese_font():
    try:
        from matplotlib import font_manager
        for name in ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC"]:
            if any(f.name == name for f in font_manager.fontManager.ttflist):
                plt.rcParams["font.family"] = name
                break
        plt.rcParams["axes.unicode_minus"] = False
    except Exception:
        pass

def _fig_to_b64(fig):
    buf = io.BytesIO()
    try:
        fig.tight_layout()
        fig.savefig(buf, format='png', bbox_inches='tight')
    except Exception as e:
        print('[WARN] tight_layout/savefig tight bbox failed:', repr(e))
        plt.subplots_adjust(left=0.08, right=0.98, top=0.92, bottom=0.14)
        fig.savefig(buf, format='png')
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode('ascii')

# ----------------- 解析/预处理 -----------------
TIME_CANDS = ["Timestamp","Time","DateTime","Date Time","LogTime","UTC","LocalTime","_Time","time","timestamp","datetime"]
FN_TS_RE = re.compile(r".*?(\d{4})-(\d{1,2})-(\d{1,2})--(\d{1,2})-(\d{1,2})-(\d{1,2}).*")
MINUTE_ONLY_RE = re.compile(r"^\s*\d{4}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}\s*$")
SECOND_INCLUDED_RE = re.compile(r"^\s*\d{4}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}:\d{2}\s*$")
TEMP_NAME_RE = re.compile(r"^(T|Temp|Cell|C)\s*0*(\d{1,3})\b", re.IGNORECASE)
_num_extract_re = re.compile(r"[-+]?\d+(?:\.\d+)?")

def _read_csv(path: str) -> pd.DataFrame:
    """
    更稳健的读取：
    - 强制 index_col=False，避免 pandas 误把首列时间当成索引
    - on_bad_lines='skip' 容忍脏行
    - 读取后删除整列为空/空白字符串的尾部“幽灵列”（行尾多逗号造成）
    """
    def _drop_all_empty_cols(df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            return df
        to_drop = []
        for c in df.columns:
            s = df[c]
            # 判定：全 NaN 或 转为字符串后全空白
            if (s.isna().all()) or (s.astype(str).str.strip().eq("").all()):
                to_drop.append(c)
        return df.drop(columns=to_drop) if to_drop else df

    for enc in ("utf-8-sig","utf-8","gbk","gb2312","latin-1"):
        try:
            df = pd.read_csv(path, engine="python", sep=None, encoding=enc,
                             index_col=False, on_bad_lines="skip")
            return _drop_all_empty_cols(df)
        except Exception:
            continue
    df = pd.read_csv(path, engine="python", sep=None,
                     index_col=False, on_bad_lines="skip")
    return _drop_all_empty_cols(df)

def _glob_candidates(root: str, which: str) -> list:
    out = []
    dname = which+"Logs"
    fdir = os.path.join(root, dname)
    if os.path.isdir(fdir):
        out += [os.path.join(fdir, f) for f in os.listdir(fdir) if f.lower().endswith(".csv")]
    for base in [root, "."]:
        if os.path.isdir(base):
            for f in os.listdir(base):
                name = f.lower()
                if name.startswith(which.lower()+"log") and name.endswith(".csv"):
                    out.append(os.path.join(base, f))
    return sorted(list(dict.fromkeys(out)))

def _normalize_colname(name: str) -> str:
    if name is None: return ""
    s = str(name).replace("\ufeff","").strip()
    s = s.replace("（","(").replace("）",")")
    s = s.replace("℃","").replace("°C","")
    s = s.replace(" ", "").replace("\t","").replace(".","").replace("-","").replace("/","")
    return s

def _clean_dataframe_columns(df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str,str]]:
    mapping = {}; new_cols=[]; seen={}
    for c in df.columns:
        nc = _normalize_colname(c)
        if nc in seen:
            seen[nc]+=1; nc=f"{nc}_{seen[nc]}"
        else:
            seen[nc]=1
        mapping[str(c)] = nc; new_cols.append(nc)
    df2 = df.copy(); df2.columns = new_cols
    return df2, mapping

def _to_numeric_series(s: pd.Series) -> pd.Series:
    out = pd.to_numeric(s, errors="coerce")
    if out.notna().any(): return out
    def _extract(v):
        if pd.isna(v): return np.nan
        m = _num_extract_re.search(str(v)); return float(m.group(0)) if m else np.nan
    return s.map(_extract)

def _find_time_col(df: pd.DataFrame) -> Optional[str]:
    low = {c: str(c).strip().lower() for c in df.columns}
    for can in TIME_CANDS:
        for c in df.columns:
            if low[c] == can.lower():
                return c
    if len(df.columns):
        first = df.columns[0]
        sample = df[first].astype(str).str.strip().head(10)
        if (sample.str.match(MINUTE_ONLY_RE) | sample.str.match(SECOND_INCLUDED_RE)).mean() > 0.6:
            return first
    return None

def _parse_time_column(series: pd.Series) -> Tuple[Optional[pd.Series], str]:
    s = series.astype(str).str.strip()
    if (s.str.match(SECOND_INCLUDED_RE).mean() > 0.6):
        try:
            return pd.to_datetime(s, format="%Y/%m/%d %H:%M:%S"), "fmt:%Y/%m/%d %H:%M:%S"
        except Exception: pass
    if (s.str.match(MINUTE_ONLY_RE).mean() > 0.6):
        try:
            return pd.to_datetime(s, format="%Y/%m/%d %H:%M"), "fmt:%Y/%m/%d %H:%M"
        except Exception: pass
    parsed = pd.to_datetime(s, errors="coerce")
    if parsed.notna().sum() >= max(3, int(0.5*len(parsed))):
        return parsed, "generic"
    return None, "invalid"

def _spread_within_minute(t: pd.Series) -> pd.Series:
    t = pd.to_datetime(t, errors="coerce").copy()
    minute_bucket = t.dt.floor("min")
    new_t = t.copy()
    groups = minute_bucket.groupby(minute_bucket).groups
    for minute, idxs in groups.items():
        idxs = list(idxs); m = len(idxs)
        if m == 1:
            new_t.iloc[idxs[0]] = minute
        else:
            step = 1.0 if m <= 60 else 60.0 / m
            for j, i in enumerate(idxs):
                seconds = j * step
                td = pd.to_timedelta(seconds, unit="s")
                new_t.iloc[i] = minute + td
    return new_t

def _parse_filename_ts(fname: str) -> Optional[pd.Timestamp]:
    m = FN_TS_RE.match(os.path.basename(fname))
    if not m: return None
    y,mo,d,hh,mm,ss = map(int, m.groups())
    try:
        return pd.Timestamp(_dt.datetime(y,mo,d,hh,mm,ss))
    except Exception:
        return None

def _build_time_series(df_all: pd.DataFrame, files: list, dt_sec: float) -> Tuple[pd.Series, str, Optional[pd.Timestamp], bool]:
    col = _find_time_col(df_all)
    if col is not None:
        parsed, how = _parse_time_column(df_all[col])
        if parsed is not None:
            nunq = parsed.nunique(dropna=True)
            if nunq <= max(3, int(0.1*len(parsed))):
                parsed = _spread_within_minute(parsed)
                how = how + "|spread"
            title_ts = parsed.dropna().iloc[0] if parsed.notna().any() else None
            return parsed, f"infile:{col}|{how}", title_ts, True
    t0 = None
    for fp in files:
        t0 = _parse_filename_ts(fp)
        if t0 is not None: break
    if t0 is not None:
        idx = pd.RangeIndex(len(df_all))
        secs = (idx.to_series() * float(dt_sec)).to_numpy()
        ts = pd.to_datetime(secs, unit="s", origin=t0)
        return ts, f"filename:{t0.isoformat()}+{dt_sec}s", t0, False
    idx = pd.RangeIndex(len(df_all))
    ts = pd.to_datetime(idx, unit="s", origin="unix")
    return ts, "relative:index", None, False

def _to_seconds_index(idx) -> np.ndarray:
    try:
        if hasattr(idx, "asi8"):
            return (idx.asi8 / 1e9).astype(float)
        return (idx.astype("int64") / 1e9).astype(float)
    except Exception:
        try:
            return (pd.to_datetime(idx).astype("int64") / 1e9).astype(float)
        except Exception:
            return np.arange(len(idx), dtype=float)

def _maybe_shift_header_left(df: pd.DataFrame, manual_left: int=0, group_name: str="") -> Tuple[pd.DataFrame, int]:
    cols = list(df.columns); n = len(cols)
    if n == 0: return df, 0
    def shift_left(cols, k):
        k = k % len(cols)
        new = cols[k:] + [f"EXTRA{i+1}" for i in range(k)]
        return new
    applied = 0
    
    # --- 若首列本身就是时间列，则即便传入了手动左移值，也取消左移，避免把 Time 挤走 ---
    if n > 0 and manual_left:
        first_name = str(cols[0]).strip()
        first_is_time_name = first_name.lower() in [x.lower() for x in TIME_CANDS]
        first_is_time_values = False
        try:
            sample = df[cols[0]].astype(str).str.strip().head(20)
            parsed = pd.to_datetime(sample, errors="coerce")
            first_is_time_values = (parsed.notna().mean() >= 0.6)
        except Exception:
            pass
        if first_is_time_name or first_is_time_values:
            print(f"[表头左移-取消] {group_name}: 识别首列为时间（{first_name}），已取消左移。")
            manual_left = 0

    if manual_left and n > 0:
        df2 = df.copy(); df2.columns = shift_left(cols, manual_left)
        applied = manual_left
        print(f"[表头左移-手动] {group_name}: 左移 {applied} 列。")
        return df2, applied
    low = [str(c).strip().lower() for c in cols]
    tpos = None
    for i, c in enumerate(low):
        if any(c == x.lower() for x in TIME_CANDS):
            tpos = i; break
    if tpos is not None and tpos > 0 and tpos <= 3:
        df2 = df.copy(); df2.columns = shift_left(cols, tpos)
        applied = tpos
        print(f"[表头左移-自动] {group_name}: 发现时间列在第 {tpos+1} 列，已左移 {tpos} 列。")
        return df2, applied
    return df, 0

def _canonize_temperature_columns(df2: pd.DataFrame) -> pd.DataFrame:
    cols = [c for c in df2.columns if c not in ("_Time","_src")]
    candidates: Dict[int, list] = {}
    def _prefix_priority(name: str) -> int:
        u = name.upper()
        if u.startswith("T"): return 0
        if u.startswith("TEMP"): return 1
        if u.startswith("CELL") or u.startswith("C"): return 2
        return 3
    for c in cols:
        m = TEMP_NAME_RE.match(c)
        if not m: continue
        idx = int(m.group(2))
        num = _to_numeric_series(df2[c]).replace([np.inf,-np.inf], np.nan)
        if num.notna().sum() == 0: continue
        candidates.setdefault(idx, []).append((c, _prefix_priority(c), int(num.notna().sum())))
    chosen = {}
    for idx, arr in candidates.items():
        arr = sorted(arr, key=lambda x: (x[1], -x[2], len(x[0])))
        chosen[idx] = arr[0][0]
    out = pd.DataFrame({"_Time": pd.to_datetime(df2["_Time"])})
    for idx in sorted(chosen.keys()):
        src_col = chosen[idx]
        out[f"T{idx}"] = _to_numeric_series(df2[src_col]).replace([np.inf,-np.inf], np.nan)
    out.attrs["canon_map"] = {f"T{idx}": chosen[idx] for idx in sorted(chosen.keys())}
    return out

def _uniform_resample(df: pd.DataFrame, rule: str="1min") -> pd.DataFrame:
    if df.empty or df.shape[1]<=1: return df
    t = pd.to_datetime(df["_Time"])
    g = df.set_index(t).drop(columns=["_Time"]).resample(rule).mean()
    g["_Time"] = g.index
    return g.reset_index(drop=True)

def _time_window_rate(df: pd.DataFrame, window_min: float, resample_rule: str) -> Dict[str, np.ndarray]:
    if df.empty or df.shape[1] <= 1: return {}
    t = pd.to_datetime(df["_Time"])
    g = df.set_index(t).drop(columns=["_Time"]).resample(resample_rule).mean()
    t_s = _to_seconds_index(g.index)
    step_s = float(np.nanmedian(np.diff(t_s))) if len(t_s)>=2 else 60.0
    W = max(2, int(round(window_min*60.0/step_s)))
    def slope_arr(y: np.ndarray) -> np.ndarray:
        y = np.asarray(y, dtype=float); n = len(y)
        out = np.full(n, np.nan, dtype=float)
        if n < 2: return out
        half = W//2
        for i in range(n):
            lo = max(0, i-half); hi = min(n, i+half+1)
            x = t_s[lo:hi]; yy = y[lo:hi]
            mask = np.isfinite(x) & np.isfinite(yy)
            if mask.sum() < 2: continue
            xm = x[mask]; ym = yy[mask]
            x_mean = xm.mean(); y_mean = ym.mean()
            denom = np.sum((xm - x_mean)**2)
            if denom <= 0: continue
            out[i] = np.sum((xm - x_mean)*(ym - y_mean)) / denom
        return out
    rates = {c: slope_arr(g[c].to_numpy()) for c in g.columns}
    rates["_t_resampled"] = g.index
    return rates

# ----------------- 分析/报告 -----------------
def _analyze_group(df: pd.DataFrame, rate_window_min: float, resample_rule: str="1min") -> Dict[str, pd.DataFrame]:
    if df.empty or df.shape[1] <= 1:
        return {k: pd.DataFrame() for k in ["overall","top_hot","top_unstable","top_rise","top_cool","balance","change_degree","rate_packP95","top1_meta"]}
    temp_cols = [c for c in df.columns if c != "_Time"]
    t = pd.to_datetime(df["_Time"])
    tmin, tmax = t.min(), t.max()
    temps = df[temp_cols].to_numpy(dtype=float)

    row_max = np.nanmax(temps, axis=1); row_min = np.nanmin(temps, axis=1)
    dT_series = row_max - row_min
    overall = pd.DataFrame([{
        "记录起止": f"{tmin} ~ {tmax}",
        "时长": str(tmax - tmin),
        "全程ΔT最大(°C)": round(float(np.nanmax(dT_series)),2),
        "全程ΔT P95(°C)": round(float(np.nanpercentile(dT_series,95)),2),
        "开始ΔT(°C)": round(float(np.nanmax(df.iloc[0][temp_cols]) - np.nanmin(df.iloc[0][temp_cols])),2),
        "末尾ΔT(°C)": round(float(np.nanmax(df.iloc[-1][temp_cols]) - np.nanmin(df.iloc[-1][temp_cols])),2)
    }])

    balance = pd.DataFrame([{
        "ΔT均值(°C)": float(np.nanmean(dT_series)),
        "ΔT中位数(°C)": float(np.nanmedian(dT_series)),
        "ΔT P95(°C)": float(np.nanpercentile(dT_series,95)),
        "ΔT最大(°C)": float(np.nanmax(dT_series)),
        "ΔT>3℃占比(%)": float(np.mean(dT_series>3.0)*100.0),
        "ΔT>5℃占比(%)": float(np.mean(dT_series>5.0)*100.0),
    }])

    per_cell_mean = df[temp_cols].mean(skipna=True)
    per_cell_std  = df[temp_cols].std(skipna=True)
    per_cell_rng  = df[temp_cols].max(skipna=True) - df[temp_cols].min(skipna=True)

    hottest_rank = np.argsort(-temps, axis=1)
    dwell_counts = {c:0 for c in temp_cols}
    for i in range(temps.shape[0]):
        order = hottest_rank[i,:]
        topk = [temp_cols[idx] for idx in order[:min(3, len(temp_cols))]]
        for name in topk: dwell_counts[name] += 1
    dwell_pct = {k: (v/len(df))*100.0 for k,v in dwell_counts.items()}

    top_hot = (pd.DataFrame({"电芯": per_cell_mean.index,
                             "平均温度(°C)": per_cell_mean.values,
                             "波动STD(°C)": per_cell_std.values,
                             "Top3热电芯驻留(%)": [dwell_pct[c] for c in per_cell_mean.index]})
               .sort_values(["平均温度(°C)","波动STD(°C)"], ascending=False).head(5))

    top_unstable = (pd.DataFrame({"电芯": per_cell_std.index,
                                  "波动STD(°C)": per_cell_std.values,
                                  "平均温度(°C)": per_cell_mean.values})
                    .sort_values("波动STD(°C)", ascending=False).head(5))

    rates = _time_window_rate(df, window_min=rate_window_min, resample_rule=resample_rule)
    rise_max, cool_min, pack_abs = {}, {}, None
    if rates:
        for c in [k for k in rates.keys() if k not in ("_t_resampled")]:
            r = rates[c]; r = r[np.isfinite(r)] if r is not None else np.array([])
            rise_max[c] = float(np.nanmax(r)) if len(r) else np.nan
            cool_min[c] = float(np.nanmin(r)) if len(r) else np.nan
        stack = [np.abs(rates[c]) for c in rates if c!="_t_resampled"]
        if stack: pack_abs = np.nanpercentile(np.nanmax(np.vstack(stack), axis=0), 95)
    s2h = lambda x: (float(x)*3600.0 if pd.notna(x) else np.nan)
    top_rise = (pd.DataFrame({"电芯": list(rise_max.keys()), "峰值升温率(°C/h)": [s2h(v) for v in rise_max.values()]})
                .sort_values("峰值升温率(°C/h)", ascending=False).head(5))
    top_cool = (pd.DataFrame({"电芯": list(cool_min.keys()), "峰值降温率(°C/h)": [s2h(v) for v in cool_min.values()]})
                .sort_values("峰值降温率(°C/h)", ascending=True).head(5))
    rate_packP95 = pd.DataFrame([{"包级|dT/dt| P95 (°C/h)": s2h(pack_abs) if pack_abs is not None else np.nan}])

    change_degree = (pd.DataFrame({"电芯": per_cell_rng.index,
                                   "范围(max-min,°C)": per_cell_rng.values,
                                   "波动STD(°C)": per_cell_std.values})
                     .sort_values(["范围(max-min,°C)","波动STD(°C)"], ascending=False).head(10))

    top1 = {
        "均温Top1": str(per_cell_mean.idxmax()) if len(per_cell_mean)>0 else "-",
        "波动Top1": str(per_cell_std.idxmax()) if len(per_cell_std)>0 else "-",
        "范围Top1": str(per_cell_rng.idxmax()) if len(per_cell_rng)>0 else "-",
        "升温率Top1": (top_rise.iloc[0]["电芯"] if not top_rise.empty else "-"),
        "降温率Top1": (top_cool.iloc[0]["电芯"] if not top_cool.empty else "-"),
        "升温率Top1值(°C/h)": float(top_rise.iloc[0]["峰值升温率(°C/h)"]) if not top_rise.empty else np.nan,
        "降温率Top1值(°C/h)": float(top_cool.iloc[0]["峰值降温率(°C/h)"]) if not top_cool.empty else np.nan,
    }
    top1_meta = pd.DataFrame([top1])

    return {"overall": overall, "top_hot": top_hot, "top_unstable": top_unstable,
            "top_rise": top_rise, "top_cool": top_cool, "balance": balance,
            "change_degree": change_degree, "rate_packP95": rate_packP95,
            "top1_meta": top1_meta}

def _df_to_html_table(df: pd.DataFrame, round_n=3) -> str:
    if df is None or len(df)==0: return "<p><em>无数据。</em></p>"
    return df.round(round_n).to_html(index=False, border=0)

def _render_html(sections: list, title: str, meta: str, cross_summary: Optional[pd.DataFrame]):
    css = """
    <style>
      body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, 'Noto Sans', 'PingFang SC', 'Microsoft YaHei', sans-serif; margin: 16px; }
      h1 { font-size: 22px; } h2 { font-size: 18px; margin-top: 14px; }
      .card { border: 1px solid #e5e5e5; border-radius: 12px; padding: 12px 14px; margin: 12px 0; box-shadow: 0 1px 4px rgba(0,0,0,.04); }
      .meta { color:#666; font-size: 12px; margin-bottom: 6px; }
      .note { color:#555; font-size: 12px; }
      img { max-width: 100%; height: auto; border-radius: 8px; }
      table { border-collapse: collapse; width: 100%; } th, td { text-align: left; padding: 6px 8px; }
      tr:nth-child(even) { background: #fafafa; }
      h3 { margin-top: 10px; }
    </style>"""
    import os as _os
    _en = str(_os.environ.get("BMS_LANG", "")).lower().startswith("en")
    html = [f"<!doctype html><html><head><meta charset='utf-8'>{css}</head><body>",
            f"<h1>{title}</h1>",
            f"<div class='meta'>{meta}</div>"]
    if cross_summary is not None and not cross_summary.empty:
        html += ["<div class='card'><h2>跨点位概览（包平均与前后梯度）</h2>",
                 cross_summary.to_html(index=False, border=0), "</div>"]
    for sec in sections:
        html += ["<div class='card'>", f"<h2>{sec['title']}</h2>"]
        if sec.get("img"):
            html += [f"<img src='data:image/png;base64,{sec['img']}'/>"]
        if sec.get("img2"):
            html += [f"<div style='margin-top:10px'><img src='data:image/png;base64,{sec['img2']}'/></div>"]
        if sec.get("temp_event_table"):
            _note_evt = ("<p class='note'>At the latest occurrence of each event type, list Top5 highest and Bottom5 lowest temperatures (°C).</p>"
                         if _en else
                         "<p class='note'>说明：按各类事件的最近一次时刻，列出该行温度最高Top5与最低Top5（单位°C）。</p>")
            html += [
                "<h3>温度 Top5/Bottom5（按事件时刻）</h3>",
                _note_evt,
                sec["temp_event_table"],
            ]
        if sec["ext"]:
            rows=[("开始最大", sec["ext"]["start"]["max"][0], f"{sec['ext']['start']['max'][1]:.2f}"),
                  ("开始最小", sec["ext"]["start"]["min"][0], f"{sec['ext']['start']['min'][1]:.2f}"),
                  ("末尾最大", sec["ext"]["end"]["max"][0],   f"{sec['ext']['end']['max'][1]:.2f}"),
                  ("末尾最小", sec["ext"]["end"]["min"][0],   f"{sec['ext']['end']['min'][1]:.2f}")]
            html += ["<h3>极值表</h3>", pd.DataFrame(rows, columns=["项目","电芯列","温度(°C)"]).to_html(index=False, border=0)]
        if sec.get("analysis"):
            a = sec["analysis"]
            html += ["<h3>总体指标</h3>", _df_to_html_table(a["overall"])]
            html += ["<h3>均衡性/一致性</h3>", _df_to_html_table(a["balance"])]
            html += [
                "<h3>长期偏热 Top5</h3>",
                ("<p class='note'>Sorted by overall mean temperature (desc).</p>" if _en else "<p class='note'>说明：按全程均温排序（降序）。</p>"),
                _df_to_html_table(a["top_hot"]),
            ]
            html += [
                "<h3>波动性 Top5</h3>",
                ("<p class='note'>Sorted by temperature standard deviation (STD) across the whole period (desc).</p>" if _en else "<p class='note'>说明：按全程温度标准差（STD）排序（降序）。</p>"),
                _df_to_html_table(a["top_unstable"]),
            ]
            html += [
                "<h3>变化程度 Top10</h3>",
                ("<p class='note'>Sorted by temperature range (max−min, °C) across the whole period (desc).</p>" if _en else "<p class='note'>说明：按全程温度范围（max−min, °C）排序（降序）。</p>"),
                _df_to_html_table(a["change_degree"]),
            ]
            html += [
                "<h3>升温率 Top5（单位 °C/h）</h3>",
                ("<p class='note'>Peak heating rate (°C/h) from linear fit in a 10‑min sliding window.</p>" if _en else "<p class='note'>说明：基于10min滑窗线性拟合的峰值升温率（°C/h）。</p>"),
                _df_to_html_table(a["top_rise"]),
            ]
            html += [
                "<h3>降温率 Top5（单位 °C/h）</h3>",
                ("<p class='note'>Peak cooling rate (°C/h) from linear fit in a 10‑min sliding window.</p>" if _en else "<p class='note'>说明：基于10min滑窗线性拟合的峰值降温率（°C/h）。</p>"),
                _df_to_html_table(a["top_cool"]),
            ]
            html += [
                "<h3>包级 |dT/dt| P95（°C/h）</h3>",
                ("<p class='note'>At each time, take the pack‑level max |dT/dt|, then compute P95 (°C/h) of that curve.</p>" if _en else "<p class='note'>说明：每时刻取全包最大|斜率|，对所得曲线取P95（°C/h）。</p>"),
                _df_to_html_table(a["rate_packP95"]),
            ]
        html += ["</div>"]
    # 指标说明（温度） - 收折卡片
    explain_t = """
    <details><summary>📘 指标说明（温度 T1/T2/T3）</summary>
      <ul>
        <li><b>ΔT（温差）</b>：同一时刻“最热−最冷”。ΔT越小越好；报告含 ΔT最大/ΔT P95/开始ΔT/末尾ΔT 与 ΔT>3℃、>5℃占比。</li>
        <li><b>平均温度(°C)</b>：某电芯全程的平均温度。</li>
        <li><b>波动STD(°C)</b>：某电芯全程起伏的典型幅度（标准差）。越大越不稳。</li>
        <li><b>范围(max−min,°C)</b>：某电芯全程最高−最低（跨度）。越大越“跨得开”。</li>
        <li><b>Top3热电芯驻留(%)</b>：该电芯落在“每时刻最热Top3”的时间比例。越高越常在热端。</li>
        <li><b>峰值升温率/降温率(°C/h)</b>：1min重采样后，在10min滑窗里拟合斜率dT/dt，取最大/最小×3600，衡量极端升/降温速度。</li>
        <li><b>包级 |dT/dt| P95(°C/h)</b>：每时刻取全包最大|斜率|，对这条曲线取95分位×3600。</li>
        <li><b>极值表</b>：绘图起点/末端的最高/最低电芯及其温度。</li>
        <li><b>跨点位概览</b>：T1/T2/T3 的包均温统计及 T1−T3 的平均温度梯度。</li>
      </ul>
    </details>
    """
    html.append(f"<div class='card'>{explain_t}</div>")
    html.append("</body></html>")
    return "\n".join(html)

def _auto_title_name(infile_starts: list, filename_starts: list) -> Tuple[str,str]:
    title = "单电芯温度曲线与诊断报告（T1/T2/T3）"
    pick = None
    if infile_starts: pick = min(infile_starts)
    elif filename_starts: pick = min(filename_starts)
    if isinstance(pick, pd.Timestamp) and pd.notna(pick):
        fname = re.sub(r'[<>:\"/\\|?*]', '-', f"{pick.year}.{pick.month}.{pick.day} _{pick.hour}-{pick.minute:02d}_temp.html")
        title += f" — {pick} 开始"
    else:
        fname = "temp_report.html"
    return title, fname

# ----------------- 主流程 -----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="./data", help="根目录（含 Temp1Logs/Temp2Logs/Temp3Logs 或散文件 TempXLog*.csv）")
    ap.add_argument("--out", default="", help="输出 HTML 文件名")
    ap.add_argument("--smooth", type=int, default=7, help="平滑窗口（点数）。0/1 关闭")
    ap.add_argument("--dt", type=float, default=1.0, help="当行内无时间时，每行采样间隔（秒），默认 1s")
    ap.add_argument("--rate-window-min", type=float, default=10.0, help="速率估计窗口（分钟），默认 10")
    ap.add_argument("--rate-resample", default="1min", help="速率估计前的重采样规则，如 '1min','5min'")
    ap.add_argument("--bg-lw", dest="bg_lw", type=float, default=0.7, help="背景曲线线宽，默认 0.7")
    ap.add_argument("--top-lw", dest="top_lw", type=float, default=1.4, help="TOP1 曲线线宽，默认 1.4")
    ap.add_argument("--top-lw-Temp1", dest="top_lw_Temp1", type=float, default=1.2, help="Temp1 的 TOP1 曲线线宽（默认 1.2）")
    ap.add_argument("--top-lw-Temp2", dest="top_lw_Temp2", type=float, default=None, help="Temp2 的 TOP1 曲线线宽（覆盖全局）")
    ap.add_argument("--top-lw-Temp3", dest="top_lw_Temp3", type=float, default=None, help="Temp3 的 TOP1 曲线线宽（覆盖全局）")
    ap.add_argument("--index-shift-Temp1", type=int, default=0, help="Temp1 编号位移（Tn<-T(n+shift)）")
    ap.add_argument("--index-shift-Temp2", type=int, default=0, help="Temp2 编号位移")
    ap.add_argument("--index-shift-Temp3", type=int, default=0, help="Temp3 编号位移")
    ap.add_argument("--auto-shift", dest="auto_shift", action="store_true", default=False, help="是否启用自动位移判别（默认关）")
    ap.add_argument("--no-auto-shift", dest="auto_shift", action="store_false", help="关闭自动位移判别")
    ap.add_argument("--events", default="", help="事件CSV路径，用于在温度图中标记充放电阶段")
    ap.add_argument("--start", default="", help="起始时间（含），格式例如 2025-03-01T08:00:00")
    ap.add_argument("--end", default="", help="结束时间（不含），格式例如 2025-03-01T10:00:00")
    # 三组默认左移 1 列
    ap.add_argument("--header-left-Temp1", type=int, default=1, help="Temp1 组表头左移列数（默认 1）")
    ap.add_argument("--header-left-Temp2", type=int, default=1, help="Temp2 组表头左移列数（默认 1）")
    ap.add_argument("--header-left-Temp3", type=int, default=1, help="Temp3 组表头左移列数（默认 1）")
    args = ap.parse_args()

    _ensure_chinese_font()

    groups = {}
    infile_starts, filename_starts = [], []
    events_df = None
    charge_end_top5: list[int] | None = None
    if args.events:
        try:
            events_df = pd.read_csv(args.events)
            # Extract top5 cells (by voltage) at charge_end for highlighting
            try:
                evc = events_df.copy()
                if 'event_type' in evc.columns and 'time' in evc.columns and 'top5_cells' in evc.columns:
                    evc['time'] = pd.to_datetime(evc['time'], errors='coerce')
                    sub = evc[evc['event_type'] == 'charge_end']
                    if not sub.empty:
                        # pick the last charge_end by time
                        sub = sub.sort_values('time')
                        s = str(sub.iloc[-1]['top5_cells']) if 'top5_cells' in sub.columns else ''
                        if isinstance(s, str) and len(s.strip()):
                            charge_end_top5 = [int(x) for x in re.findall(r"\d+", s)]
            except Exception:
                charge_end_top5 = None
        except Exception:
            events_df = None

    start_ts = None
    if getattr(args, 'start', None):
        try:
            start_ts = pd.to_datetime(args.start)
        except Exception:
            start_ts = None
    end_ts = None
    if getattr(args, 'end', None):
        try:
            end_ts = pd.to_datetime(args.end)
        except Exception:
            end_ts = None

    global_start = None
    global_end = None

    for k, nice in [("Temp1","T1（前端点位）"), ("Temp2","T2（中部点位）"), ("Temp3","T3（后端点位）")]:
        files = _glob_candidates(args.root, k)
        raw_parts = []
        for fp in files:
            try:
                df_raw = _read_csv(fp); df_raw["_src"] = os.path.basename(fp)
                raw_parts.append(df_raw)
            except Exception:
                continue
        raw = pd.concat(raw_parts, axis=0, join="outer", ignore_index=True) if raw_parts else pd.DataFrame()
        if raw.empty:
            groups[k] = {"df": pd.DataFrame(), "nice": nice, "time_src": ""}
            continue

        manual_left = getattr(args, f"header_left_{k}", 1) if hasattr(args, f"header_left_{k}") else 1
        raw, _ = _maybe_shift_header_left(raw, manual_left=manual_left, group_name=k)

        df2, _ = _clean_dataframe_columns(raw)
        ts, src, title_ts, is_infile = _build_time_series(df2, files, args.dt)
        if is_infile and title_ts is not None: infile_starts.append(title_ts)
        else:
            for fp in files:
                ts0 = _parse_filename_ts(fp)
                if ts0 is not None: filename_starts.append(ts0); break
        df2["_Time"] = ts
        df2 = df2.sort_values("_Time").reset_index(drop=True)

        dfT = _canonize_temperature_columns(df2)
        if dfT["_Time"].isna().any():
            mask_non_na = dfT["_Time"].notna()
            dfT = dfT.loc[mask_non_na].reset_index(drop=True)
            df2 = df2.loc[mask_non_na].reset_index(drop=True)
        else:
            df2 = df2.reset_index(drop=True)
        if start_ts is not None or end_ts is not None:
            mask = pd.Series(True, index=dfT.index)
            times_all = pd.to_datetime(dfT["_Time"], errors='coerce')
            if start_ts is not None:
                mask &= times_all >= start_ts
            if end_ts is not None:
                mask &= times_all < end_ts
            dfT = dfT.loc[mask].reset_index(drop=True)
            df2 = df2.loc[mask].reset_index(drop=True)
            if dfT.empty:
                groups[k] = {"df": pd.DataFrame(), "nice": nice, "time_src": src}
                continue
        # === 温度缩放：原始数值为 1/10 摄氏度，统一除以 10 得到正常 °C ===
        for _c in [c for c in dfT.columns if c != "_Time"]:
            dfT[_c] = pd.to_numeric(dfT[_c], errors="coerce") / 10.0
        groups[k] = {"df": dfT, "nice": nice, "time_src": src}
        if not dfT.empty:
            g_start = pd.to_datetime(dfT["_Time"], errors='coerce').min()
            g_end = pd.to_datetime(dfT["_Time"], errors='coerce').max()
            if pd.notna(g_start):
                global_start = g_start if global_start is None else min(global_start, g_start)
            if pd.notna(g_end):
                global_end = g_end if global_end is None else max(global_end, g_end)

    # 初始快照打印
    _print_first_row_groups(groups, stage='初始')

    # 手动编号位移
    for grp, sh in {"Temp1": args.index_shift_Temp1, "Temp2": args.index_shift_Temp2, "Temp3": args.index_shift_Temp3}.items():
        if sh != 0 and grp in groups and not groups[grp]["df"].empty:
            # 简单位移：Tn <- T(n+sh)
            df = groups[grp]["df"]
            cols = [c for c in df.columns if c != "_Time"]
            nums = sorted([int(re.search(r'(\d+)', c).group(1)) for c in cols if re.search(r'(\d+)', c)])
            if nums:
                nmax = max(nums)
                out = pd.DataFrame({"_Time": df["_Time"]})
                for n in range(1, nmax+1):
                    src_col = f"T{n+sh}"
                    out[f"T{n}"] = df[src_col] if src_col in df.columns else np.nan
                groups[grp]["df"] = out

    # 报告生成
    title, auto_name = _auto_title_name(infile_starts, filename_starts)
    out_name = args.out.strip() if args.out.strip() else auto_name
    meta = "；".join([f"{k}:{v['time_src']}" for k,v in groups.items() if v["time_src"]]) or ""

    from collections import OrderedDict
    sections = []
    pack_means = []

    timewarp_segments = compute_time_warp_segments(
        events_df,
        data_start=global_start,
        data_end=global_end,
    )

    for k in ["Temp1","Temp2","Temp3"]:
        # 每组在平滑后再次打印首行快照，方便比对
        pass
        g = groups[k]; gdf = g["df"]
        if gdf.empty or gdf.shape[1] <= 1:
            continue
        # Filter invalid temp channels (mostly zero or missing)
        temp_cols = [c for c in gdf.columns if c != "_Time"]
        valid_cols = []
        for c in temp_cols:
            series = pd.to_numeric(gdf[c], errors="coerce")
            finite = series[np.isfinite(series)]
            if finite.empty:
                continue
            nz = (finite.abs() > 1e-3)
            if nz.sum() >= 5 and nz.sum() / len(finite) >= 0.05:
                valid_cols.append(c)
        if not valid_cols:
            continue
        gdf = gdf[["_Time"] + valid_cols]
        # 平滑
        if args.smooth and args.smooth > 1:
            gdf = gdf.copy()
            for c in [c for c in gdf.columns if c != "_Time"]:
                gdf[c] = gdf[c].rolling(window=args.smooth, center=True, min_periods=1).mean()
        groups[k]["df"] = gdf
        _print_first_row_groups({k: groups[k]}, stage=f'{k}-平滑后')

        analysis = _analyze_group(gdf, rate_window_min=args.rate_window_min, resample_rule=args.rate_resample)
        top1_meta = analysis.get("top1_meta")
        rates = _time_window_rate(gdf, window_min=args.rate_window_min, resample_rule=args.rate_resample) if gdf.shape[1] > 1 else {}
        t_rate = rates.get("_t_resampled", pd.to_datetime([]))

        # 准备 TOP1 集合
        highlight_map = OrderedDict()
        def _add(cell, tag):
            if not isinstance(cell, str) or cell == "-": return
            highlight_map.setdefault(cell, []).append(tag)
        if top1_meta is not None and not top1_meta.empty:
            tm = top1_meta.iloc[0].to_dict()
            _add(str(tm.get("均温Top1","-")), "均温TOP1")
            _add(str(tm.get("波动Top1","-")), "波动TOP1")
            _add(str(tm.get("范围Top1","-")), "范围TOP1")
            _add(str(tm.get("升温率Top1","-")), "升温TOP1")
            _add(str(tm.get("降温率Top1","-")), "降温TOP1")
        if not highlight_map:  # 兜底
            temp_cols = [c for c in gdf.columns if c != "_Time"]
            _means = gdf.drop(columns=['_Time']).mean(skipna=True)
            _stds  = gdf.drop(columns=['_Time']).std(skipna=True)
            _rngs  = gdf.drop(columns=['_Time']).max(skipna=True) - gdf.drop(columns=['_Time']).min(skipna=True)
            if len(_means): _add(str(_means.idxmax()), '均温TOP1')
            if len(_stds):  _add(str(_stds.idxmax()),  '波动TOP1')
            if len(_rngs):  _add(str(_rngs.idxmax()),  '范围TOP1')
            if rates and len(rates)>1:
                absmax = None; abscell=None
                for cc in [k for k in rates.keys() if k != '_t_resampled']:
                    arr = np.array(rates[cc], dtype=float)
                    if not np.isfinite(arr).any(): continue
                    m = np.nanmax(np.abs(arr))
                    if absmax is None or m > absmax:
                        absmax = m; abscell = cc
                if isinstance(abscell, str):
                    _add(abscell, '升温TOP1'); _add(abscell, '降温TOP1')
        if highlight_map:
            try:
                print(f"[TOP1箭头-{k}]", ", ".join([f"{c}:{'/'.join(tags)}" for c,tags in highlight_map.items()]))
            except Exception:
                pass

        # 绘图
        times_raw = pd.to_datetime(gdf["_Time"])
        times = apply_time_warp(times_raw, timewarp_segments)
        cell_cols = [c for c in gdf.columns if c != "_Time"]
        first = pd.to_numeric(gdf.iloc[0][cell_cols], errors="coerce").astype(float)
        last  = pd.to_numeric(gdf.iloc[-1][cell_cols], errors="coerce").astype(float)
        smax_c, smin_c = str(first.idxmax()), str(first.idxmin())
        emax_c, emin_c = str(last.idxmax()),  str(last.idxmin())
        smax, smin = float(first[smax_c]), float(first[smin_c])
        emax, emin = float(last[emax_c]),  float(last[emin_c])

        fig = plt.figure(figsize=(14, 6), dpi=160)
        # 背景曲线
        for c in cell_cols:
            plt.plot(times, pd.to_numeric(gdf[c], errors='coerce'), linewidth=args.bg_lw, alpha=0.6, zorder=1)

        # TOP1 轻微加粗 + 箭头
        def _arrow_to_curve(cell, tags):
            if cell not in cell_cols: return
            y = pd.to_numeric(gdf[cell], errors="coerce")
            idxs = np.where(y.notna())[0]
            if len(idxs) == 0: return
            n = len(idxs)
            idx = idxs[int(0.7*n)-1] if int(0.7*n) > 0 else idxs[-1]
            xt, yt = times.iloc[idx], float(y.iloc[idx])
            right_side = (idx < 0.85*len(times))
            dx = 20 if right_side else -20
            ha = 'left' if right_side else 'right'
            label = f"{cell} ({'/'.join(tags)})"
            plt.annotate(label, xy=(xt, yt), xytext=(dx, 10), textcoords='offset points',
                         ha=ha, va='bottom', fontsize=9, zorder=15, annotation_clip=False,
                         bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85),
                         arrowprops=dict(arrowstyle='->', lw=1.2, connectionstyle='arc3', shrinkA=0, shrinkB=0))

        for cell, tags in highlight_map.items():
            # 依据分组选择线宽：优先使用 --top-lw-TempX，否则使用 --top-lw
            lw_top = getattr(args, f'top_lw_{k}', None)
            if lw_top is None:
                lw_top = args.top_lw
            plt.plot(times, pd.to_numeric(gdf[cell], errors='coerce'), linewidth=lw_top, alpha=0.95, zorder=4)
            _arrow_to_curve(cell, tags)

        ax = plt.gca()
        ax.xaxis.set_major_locator(AutoDateLocator())
        ax.xaxis.set_major_formatter(DateFormatter("%m-%d %H:%M"))
        plt.gcf().autofmt_xdate()
        ax.set_ylabel("温度 (°C)"); ax.set_title(f"{g['nice']}单电芯温度叠加")

        y_all = gdf[cell_cols].astype(float).to_numpy().flatten()
        y_all = y_all[np.isfinite(y_all)]
        if len(y_all):
            y_min, y_max = float(np.nanmin(y_all)), float(np.nanmax(y_all))
            yr = y_max - y_min if y_max > y_min else 1.0
        else:
            y_min, yr = 0.0, 1.0
            
        if events_df is not None and not events_df.empty:
            label_map_core = {
                "charge_start": "充电开始",
                "charge_end": "充电结束",
                "discharge_start": "放电开始",
                "discharge_end": "放电结束",
            }
            ev_plot = events_df[events_df["event_type"].isin(label_map_core.keys())].copy()
            ev_plot["time"] = pd.to_datetime(ev_plot["time"], errors="coerce")
            ev_plot = ev_plot.dropna(subset=["time"])
            ev_plot["time_display"] = apply_time_warp(ev_plot["time"], timewarp_segments)
            times_disp = ev_plot["time_display"].tolist()
            times_real = ev_plot["time"].tolist()
            types_ev = ev_plot["event_type"].astype(str).tolist()
            for t_disp, t_real, et in zip(times_disp, times_real, types_ev):
                plt.axvline(pd.to_datetime(t_disp), linestyle="--", linewidth=1.0)
                txt = label_map_core.get(et, et)
                time_str = ''
                try:
                    t_real_fmt = pd.to_datetime(t_real)
                    if pd.notna(t_real_fmt):
                        time_str = t_real_fmt.strftime('%H:%M')
                except Exception:
                    time_str = ''
                if time_str:
                    txt = f"{txt}\n{time_str}"
                plt.text(pd.to_datetime(t_disp), y_max + 0.08*yr, txt, rotation=90,
                         va="bottom", ha="center", fontsize=9)
            # 高亮并标注：充电结束最大温度 与 放电结束最大温度
            try:
                def _nearest_idx(ts):
                    return int(np.argmin(np.abs(times_raw.values - np.array(pd.to_datetime(ts), dtype='datetime64[ns]'))))
                sub_ce = ev_plot[ev_plot['event_type']=='charge_end']
                if not sub_ce.empty:
                    t_ce = pd.to_datetime(sub_ce.sort_values('time').iloc[-1]['time'])
                    idx_ce = _nearest_idx(t_ce)
                    row_ce = pd.to_numeric(gdf.drop(columns=['_Time']).iloc[int(idx_ce)], errors='coerce')
                    cmax = str(row_ce.idxmax()); tmax = float(row_ce.max())
                    plt.plot(times, pd.to_numeric(gdf[cmax], errors='coerce'), linewidth=max(args.bg_lw, 1.4), color='#2ca02c', alpha=0.95, zorder=5)
                    xt = times.iloc[int(max(0, min(len(times)-1, int(0.75*len(times)))))]
                    yt = float(pd.to_numeric(gdf[cmax], errors='coerce').iloc[int(idx_ce)])
                    t_ce_disp = apply_time_warp(pd.Series([t_ce]), timewarp_segments).iloc[0]
                    plt.annotate(f"{cmax} 充电结束 {tmax:.2f}°C", xy=(t_ce_disp, yt), xytext=(xt, yt+0.8),
                                 arrowprops=dict(arrowstyle='->', lw=1.2), fontsize=9,
                                 bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85))
                sub_de = ev_plot[ev_plot['event_type']=='discharge_end']
                if not sub_de.empty:
                    t_de = pd.to_datetime(sub_de.sort_values('time').iloc[-1]['time'])
                    idx_de = _nearest_idx(t_de)
                    row_de = pd.to_numeric(gdf.drop(columns=['_Time']).iloc[int(idx_de)], errors='coerce')
                    cmax2 = str(row_de.idxmax()); tmax2 = float(row_de.max())
                    plt.plot(times, pd.to_numeric(gdf[cmax2], errors='coerce'), linewidth=max(args.bg_lw, 1.4), color='#9467bd', alpha=0.95, zorder=5)
                    xt2 = times.iloc[int(max(0, min(len(times)-1, int(0.85*len(times)))))]
                    yt2 = float(pd.to_numeric(gdf[cmax2], errors='coerce').iloc[int(idx_de)])
                    t_de_disp = apply_time_warp(pd.Series([t_de]), timewarp_segments).iloc[0]
                    plt.annotate(f"{cmax2} 放电结束 {tmax2:.2f}°C", xy=(t_de_disp, yt2), xytext=(xt2, yt2-0.8),
                                 arrowprops=dict(arrowstyle='->', lw=1.2), fontsize=9,
                                 bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85))
            except Exception:
                pass

        def ann(x, y, txt, up=True):
            y_off = 0.05*yr*(1 if up else -1)
            plt.annotate(txt, xy=(x, y), xytext=(x, y + y_off),
                         arrowprops=dict(arrowstyle="->", lw=1.0, connectionstyle='arc3'),
                         ha="center", va="bottom" if up else "top", fontsize=9)

        x0, x1 = times.iloc[0], times.iloc[-1]
        ann(x0, smax, f"开始最大：{smax_c} = {smax:.2f}°C", True)
        ann(x0, smin, f"开始最小：{smin_c} = {smin:.2f}°C", False)
        ann(x1, emax, f"末尾最大：{emax_c} = {emax:.2f}°C", True)
        ann(x1, emin, f"末尾最小：{emin_c} = {emin:.2f}°C", False)

        annotate_compressed_regions(ax, timewarp_segments)
        setup_warped_time_axis(ax, timewarp_segments)

        # 升降温峰值箭头
        def _mark_peak(cell, is_rise=True):
            if not rates or cell not in rates: return
            arr = np.array(rates[cell], dtype=float)
            if not np.isfinite(arr).any(): return
            idx = int(np.nanargmax(arr) if is_rise else np.nanargmin(arr))
            if idx >= len(t_rate): return
            tp = pd.to_datetime(t_rate[idx])
            # 找到最接近 tp 的原始时间点的温度
            pos = int(np.argmin(np.abs(times_raw.values - np.array(tp, dtype='datetime64[ns]'))))
            yp = float(pd.to_numeric(gdf[cell], errors="coerce").iloc[pos])
            tp_disp = apply_time_warp(pd.Series([tp]), timewarp_segments).iloc[0]
            plt.annotate(("升温峰" if is_rise else "降温峰")+f" {cell}", xy=(tp_disp, yp), xytext=(15, 12), textcoords='offset points',
                         fontsize=9, ha='left', va='bottom', zorder=16, annotation_clip=False,
                         bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85),
                         arrowprops=dict(arrowstyle='->', lw=1.2, connectionstyle='arc3', shrinkA=0, shrinkB=0))

        if top1_meta is not None and not top1_meta.empty:
            rise_cell = str(top1_meta.iloc[0].get("升温率Top1","-"))
            cool_cell = str(top1_meta.iloc[0].get("降温率Top1","-"))
            if rise_cell in cell_cols: _mark_peak(rise_cell, True)
            if cool_cell in cell_cols: _mark_peak(cool_cell, False)

        b64 = _fig_to_b64(fig)
        # === extra figure: highlight top5 (by voltage at charge_end) ===
        img2 = None
        try:
            if charge_end_top5 and len(charge_end_top5):
                fig2 = plt.figure(figsize=(14, 6), dpi=160)
                # background in gray
                for c in cell_cols:
                    plt.plot(times, pd.to_numeric(gdf[c], errors='coerce'), color='#bbbbbb', linewidth=0.6, alpha=0.55, zorder=1)
                # pick present columns for those ids
                def _col_for_id(i: int) -> str | None:
                    for cand in (f'T{i}', f't{i}', f'Temp{i}', f'temp{i}'):
                        if cand in cell_cols:
                            return cand
                    return None
                palette = ['#d62728', '#2ca02c', '#1f77b4', '#ff7f0e', '#9467bd']
                picked = []
                for j, cid in enumerate(charge_end_top5[:5]):
                    col = _col_for_id(int(cid))
                    if not col:
                        continue
                    picked.append(col)
                    y = pd.to_numeric(gdf[col], errors='coerce')
                    plt.plot(times, y, linewidth=max(args.bg_lw, 1.2), color=palette[j % len(palette)], alpha=0.95, zorder=4)
                    # label near 70% position
                    idxs = np.where(y.notna())[0]
                    if len(idxs):
                        idx = idxs[int(0.7*len(idxs))-1] if int(0.7*len(idxs))>0 else idxs[-1]
                        xt, yt = times.iloc[idx], float(y.iloc[idx])
                        plt.annotate(f'T{cid}', xy=(xt, yt), xytext=(12, 10), textcoords='offset points',
                                     ha='left', va='bottom', fontsize=9, zorder=15,
                                     bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85),
                                     arrowprops=dict(arrowstyle='->', lw=1.0))
                # event vertical lines
                if events_df is not None and not events_df.empty:
                    label_map_core = {
                        "charge_start": "充电开始",
                        "charge_end": "充电结束",
                        "discharge_start": "放电开始",
                        "discharge_end": "放电结束",
                    }
                    ev_plot = events_df[events_df["event_type"].isin(label_map_core.keys())].copy()
                    ev_plot["time"] = pd.to_datetime(ev_plot["time"], errors="coerce")
                    ev_plot = ev_plot.dropna(subset=["time"])
                    ev_plot["time_display"] = apply_time_warp(ev_plot["time"], timewarp_segments)
                    times_disp = ev_plot["time_display"].tolist()
                    times_real = ev_plot["time"].tolist()
                    types_ev = ev_plot["event_type"].astype(str).tolist()
                    y_all = gdf[cell_cols].astype(float).to_numpy().flatten()
                    y_all = y_all[np.isfinite(y_all)] if len(y_all) else y_all
                    y_max = float(np.nanmax(y_all)) if len(y_all) else 1.0
                    y_min = float(np.nanmin(y_all)) if len(y_all) else 0.0
                    yr = max(1e-6, y_max - y_min)
                    for t_disp, t_real, et in zip(times_disp, times_real, types_ev):
                        plt.axvline(pd.to_datetime(t_disp), linestyle="--", linewidth=1.0)
                        txt = label_map_core.get(et, et)
                        time_str = ''
                        try:
                            t_real_fmt = pd.to_datetime(t_real)
                            if pd.notna(t_real_fmt):
                                time_str = t_real_fmt.strftime('%H:%M')
                        except Exception:
                            time_str = ''
                        if time_str:
                            txt = f"{txt}\n{time_str}"
                        plt.text(pd.to_datetime(t_disp), y_max + 0.08*yr, txt, rotation=90,
                                 va="bottom", ha="center", fontsize=9)
                annotate_compressed_regions(plt.gca(), timewarp_segments)
                ax2 = plt.gca()
                ax2.set_ylabel("温度 (°C)"); ax2.set_title(f"{g['nice']} · 充电结束时电压Top5在温度曲线高亮")
                annotate_compressed_regions(ax2, timewarp_segments)
                setup_warped_time_axis(ax2, timewarp_segments)
                img2 = _fig_to_b64(fig2)
        except Exception:
            img2 = None

        # 温度 Top5/Bottom5 表格（按事件时刻，基于本组 gdf 就近取样）
        temp_event_table = None
        try:
            rows_tbl = []
            if events_df is not None and not events_df.empty:
                evp = events_df.copy(); evp['time'] = pd.to_datetime(evp['time'], errors='coerce')
                def _nearest_idx(ts):
                    return int(np.argmin(np.abs(times_raw.values - np.array(pd.to_datetime(ts), dtype='datetime64[ns]'))))
                def _fmt_list(pairs, hi_name=None):
                    out = []
                    for cname, val in pairs:
                        try:
                            s = f"{cname} — {float(val):.2f}°C"
                        except Exception:
                            s = f"{cname} — --"
                        if hi_name and cname == hi_name:
                            s = f"<span style='color:#d62728;font-weight:600'>{s}</span>"
                        out.append(s)
                    return ', '.join(out)
                label_map = {'charge_start':'充电开始','charge_end':'充电结束','discharge_start':'放电开始','discharge_end':'放电结束'}
                for et in ['charge_start','charge_end','discharge_start','discharge_end']:
                    sub = evp[evp['event_type']==et]
                    if sub.empty: continue
                    trow = sub.sort_values('time').iloc[-1]
                    idx = _nearest_idx(trow['time'])
                    row = pd.to_numeric(gdf.drop(columns=['_Time']).iloc[int(idx)], errors='coerce')
                    valid = [(c, row[c]) for c in row.index if np.isfinite(row[c])]
                    if not valid: continue
                    top5 = sorted(valid, key=lambda x: float(x[1]), reverse=True)[:5]
                    bot5 = sorted(valid, key=lambda x: float(x[1]))[:5]
                    hi_name = None
                    if et=='charge_end': hi_name = max(valid, key=lambda x: float(x[1]))[0]
                    if et=='discharge_end': hi_name = max(valid, key=lambda x: float(x[1]))[0]
                    rows_tbl.append({'时刻': f"{label_map.get(et, et)}\n{trow['time']}", '最大Top5': _fmt_list(top5, hi_name), '最小Top5': _fmt_list(bot5)})
            if rows_tbl:
                df_tbl = pd.DataFrame(rows_tbl, columns=['时刻','最大Top5','最小Top5'])
                temp_event_table = df_tbl.to_html(index=False, escape=False)
        except Exception:
            temp_event_table = None
        # 覆盖：生成“所有发生时刻”的温度Top5/Bottom5表，并按时间排序
        try:
            rows_all = []
            if events_df is not None and not events_df.empty:
                evp2 = events_df.copy(); evp2['time'] = pd.to_datetime(evp2['time'], errors='coerce')
                def _nearest_idx2(ts):
                    return int(np.argmin(np.abs(times_raw.values - np.array(pd.to_datetime(ts), dtype='datetime64[ns]'))))
                def _fmt_list2(pairs, hi_name=None):
                    out = []
                    for cname, val in pairs:
                        try:
                            s = f"{cname} = {float(val):.2f}℃"
                        except Exception:
                            s = f"{cname} = --"
                        if hi_name and cname == hi_name:
                            s = f"<span style='color:#d62728;font-weight:600'>{s}</span>"
                        out.append(s)
                    return ', '.join(out)
                label_map2 = {'charge_start':'充电开始','charge_end':'充电结束','discharge_start':'放电开始','discharge_end':'放电结束'}
                for et in ['charge_start','charge_end','discharge_start','discharge_end']:
                    sub2 = evp2[evp2['event_type'] == et].sort_values('time')
                    if sub2.empty:
                        continue
                    total2 = len(sub2)
                    for j2, r2 in enumerate(sub2.itertuples(index=False), start=1):
                        tt2 = getattr(r2, 'time')
                        ii = _nearest_idx2(tt2)
                        row2 = pd.to_numeric(gdf.drop(columns=['_Time']).iloc[int(ii)], errors='coerce')
                        valid2 = [(c, row2[c]) for c in row2.index if np.isfinite(row2[c])]
                        if not valid2:
                            continue
                        top5_2 = sorted(valid2, key=lambda x: float(x[1]), reverse=True)[:5]
                        bot5_2 = sorted(valid2, key=lambda x: float(x[1]))[:5]
                        hi2 = None
                        if et=='charge_end': hi2 = max(valid2, key=lambda x: float(x[1]))[0]
                        if et=='discharge_end': hi2 = max(valid2, key=lambda x: float(x[1]))[0]
                        label2 = label_map2.get(et, et)
                        if total2 > 1:
                            label2 = f"{label2}#{j2}"
                        rows_all.append({'_ts': pd.to_datetime(tt2), '时间': f"{label2}\n{tt2}", '最高Top5': _fmt_list2(top5_2, hi2), '最低Top5': _fmt_list2(bot5_2)})
                if rows_all:
                    df2 = pd.DataFrame(rows_all).sort_values('_ts')
                    temp_event_table = df2[['时间','最高Top5','最低Top5']].to_html(index=False, escape=False)
        except Exception:
            pass

        sec = {"title": g["nice"], "img": b64, "img2": img2, "temp_event_table": temp_event_table,
                "ext": {"start":{"max":(smax_c,smax),"min":(smin_c,smin)},"end":{"max":(emax_c,emax),"min":(emin_c,emin)}},
                "analysis": analysis}
        sections.append(sec)

        pm = gdf.drop(columns=["_Time"]).mean(axis=1, skipna=True)
        pack_means.append(pd.DataFrame({"_Time": gdf["_Time"], f"{k}_包均温(°C)": pm.values}))

    cross_summary = None
    if len(pack_means) >= 2:
        base = pack_means[0]
        for add in pack_means[1:]:
            base = pd.merge_asof(base.sort_values("_Time"),
                                 add.sort_values("_Time"),
                                 on="_Time", direction="nearest", tolerance=pd.Timedelta("3s"))
        cols = [c for c in base.columns if c != "_Time"]
        row = {"统计窗口": f"{base['_Time'].min()} ~ {base['_Time'].max()}"}
        for c in cols:
            row[f"{c} 平均"] = float(np.nanmean(base[c].to_numpy()))
        if "Temp1_包均温(°C)" in cols and "Temp3_包均温(°C)" in cols:
            diff = base["Temp1_包均温(°C)"] - base["Temp3_包均温(°C)"]
            row["平均梯度(T1-T3, °C)"] = float(np.nanmean(diff.to_numpy()))
        cross_summary = pd.DataFrame([row])
# 用标题/文件名的自动逻辑
    title, auto_name = _auto_title_name(infile_starts, filename_starts)
    html = _render_html(sections, title, meta, cross_summary)

    # --- New: write a lightweight JSON summary for reuse by other modules ---
    try:
        import json as _json
        def _group_summary(df: pd.DataFrame):
            if df is None or df.empty or df.shape[1] <= 1:
                return None
            t = pd.to_datetime(df["_Time"], errors='coerce')
            vals_raw = df.drop(columns=["_Time"]).apply(pd.to_numeric, errors='coerce').replace([np.inf,-np.inf], np.nan)
            # filter out channels that are mostly zero/missing
            valid_cols = []
            for col in vals_raw.columns:
                series = vals_raw[col]
                finite = series[np.isfinite(series)]
                if finite.empty:
                    continue
                nz = (finite.abs() > 1e-3)
                if nz.sum() >= 5 and nz.sum() / len(finite) >= 0.05:
                    valid_cols.append(col)
            if not valid_cols:
                return None
            vals = vals_raw[valid_cols]
            row_max = vals.max(axis=1, skipna=True)
            row_min = vals.min(axis=1, skipna=True)
            out = {}
            try:
                arr = vals.to_numpy(dtype=float)
                finite = np.isfinite(arr)
                if finite.any():
                    avg_val = float(np.nanmean(arr))
                    count = int(finite.sum())
                    out["avg_temp"] = {"value": avg_val, "count": count}
            except Exception:
                pass
            # global max
            try:
                j = int(row_max.idxmax()); r = vals.iloc[j]
                out["max_temp"] = {"value": float(row_max.iloc[j]), "cell": str(r.idxmax()), "time": str(t.iloc[j])}
            except Exception:
                pass
            # global min
            try:
                j = int(row_min.idxmin()); r = vals.iloc[j]
                out["min_temp"] = {"value": float(row_min.iloc[j]), "cell": str(r.idxmin()), "time": str(t.iloc[j])}
            except Exception:
                pass
            # max ΔT
            try:
                dT = row_max - row_min
                j = int(dT.idxmax()); r = vals.iloc[j]
                out["max_deltaT"] = {
                    "value": float(dT.iloc[j]),
                    "time": str(t.iloc[j]),
                    "hot_cell": str(r.idxmax()), "hot_val": float(r.max()),
                    "cold_cell": str(r.idxmin()), "cold_val": float(r.min()),
                }
            except Exception:
                pass
            return out
        per_group = {}
        for k in ["Temp1","Temp2","Temp3"]:
            gdf = groups.get(k, {}).get("df") if isinstance(groups.get(k), dict) else None
            s = _group_summary(gdf) if gdf is not None else None
            if s:
                per_group[k] = s
        # aggregate global
        global_max = None; global_min = None; global_dT = None
        global_avg_sum = 0.0
        global_avg_count = 0
        for k, s in per_group.items():
            try:
                if "max_temp" in s:
                    if (global_max is None) or (s["max_temp"]["value"] > global_max["value"]):
                        global_max = dict(s["max_temp"]); global_max["group"] = k
            except Exception:
                pass
            try:
                if "min_temp" in s:
                    if (global_min is None) or (s["min_temp"]["value"] < global_min["value"]):
                        global_min = dict(s["min_temp"]); global_min["group"] = k
            except Exception:
                pass
            try:
                if "max_deltaT" in s:
                    if (global_dT is None) or (s["max_deltaT"]["value"] > global_dT["value"]):
                        global_dT = dict(s["max_deltaT"]); global_dT["group"] = k
            except Exception:
                pass
            try:
                avg = s.get("avg_temp")
                if isinstance(avg, dict):
                    val = float(avg.get("value", float("nan")))
                    cnt = int(avg.get("count", 0) or 0)
                    if np.isfinite(val) and cnt > 0:
                        global_avg_sum += val * cnt
                        global_avg_count += cnt
            except Exception:
                pass
        global_summary = {
            "max_temp": global_max,
            "min_temp": global_min,
            "max_deltaT": global_dT,
        }
        if global_avg_count > 0:
            global_summary["avg_temp"] = {"value": float(global_avg_sum / global_avg_count), "count": int(global_avg_count)}
        summary = {"global": global_summary, "groups": per_group}
        out_json = os.path.join(args.root, "_temps_summary.json")
        with open(out_json, "w", encoding="utf-8") as jf:
            _json.dump(summary, jf, ensure_ascii=False, indent=2)
    except Exception as _e:
        try:
            print("[WARN] Failed to write _temps_summary.json:", repr(_e))
        except Exception:
            pass

    out_name = args.out.strip() if args.out.strip() else auto_name
    with open(out_name, "w", encoding="utf-8") as f:
        f.write(html)
    print("[OK] 写入报告：", os.path.abspath(out_name))

if __name__ == "__main__":
    main()
    start_ts = pd.to_datetime(args.start) if getattr(args, 'start', None) else None
    if pd.isna(start_ts):
        start_ts = None
    end_ts = pd.to_datetime(args.end) if getattr(args, 'end', None) else None
    if pd.isna(end_ts):
        end_ts = None
