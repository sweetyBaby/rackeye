# -*- coding: utf-8 -*-
"""
BMS Cells + Aux Analyzer (BEST v10)
- Cells：承接 v9（四类事件标注、ΔV(t)、事件窗口排名、异常电芯箭头标注、起止极值标注、中文字体、防重叠）
         👉 移除“加粗”样式：所有电芯线条统一 linewidth
- Aux：按 v3 patched 的口径实现
  * 读取 AuxDataLog*.csv，合并排序
  * 列名智能匹配：PackVoltage、SOC、Current、Contactor
  * 时间解析：优先常见时间列，否则数值列视为相对秒，兜底序号秒
  * PackVoltage 清洗 + 平台锚定事件（充电/放电开始/结束 + pre/post）
  * 报告部分复刻：参数、概览、PackVoltage 图、事件表（平台锚定）

- Cells 新增（2025-09）：支持“记录从某段过程已经开始后才启动”的场景：
  * 在 Cells 事件识别前，读取同目录父级下 AuxDataLogs 的 ShuntCurrent (A)，
    对“数据开头 3s”做判断：
      - 若 3s 内电流都 < -5 A → 视为“放电开始”且无 pre 平台
      - 若 3s 内电流都 > +5 A → 视为“充电开始”且无 pre 平台
      - 若 3s 内电流全在 (-5, +5) → 沿用原逻辑
    * 若判定为已在放/充电段内，直接在数据开头输出对应的 *_start 事件（无 *_start_pre），
      结束点仍按“下一次反向跳变”的平台锚定口径寻找 *_end 与 *_end_post，之后继续检测后续事件。
"""

import os, re, json, base64
from typing import List, Optional, Dict, Tuple
import numpy as np
import pandas as pd
import re

# --------- 可调参数 ---------
INTERRUPT_RESUME_MAX_GAP_SECONDS = 12 * 3600.0  # 充/放电“中断→继续”允许的最大时间间隔（秒）

from .timewarp import (
    compute_time_warp_segments,
    apply_time_warp,
    annotate_compressed_regions,
    setup_warped_time_axis,
)


def _filter_non_platform_events(ev: Optional[pd.DataFrame]) -> pd.DataFrame:
    if ev is None or not isinstance(ev, pd.DataFrame) or ev.empty:
        return pd.DataFrame()
    df = ev.copy()
    df["event_type"] = df["event_type"].astype(str)
    mask = ~df["event_type"].str.contains(r"(_pre|_post)$", regex=True, na=False)
    return df[mask]

# ---- Helpers: fault lookup for protection reasons ----
def _find_fault_dir_for_report(report_path: Optional[str] = None,
                                     dataset_root: Optional[str] = None) -> Optional[str]:
    try:
        here = os.path.abspath(os.path.dirname(__file__))
    except Exception:
        here = os.getcwd()
    candidates = []
    if dataset_root:
        try:
            root_abs = os.path.abspath(dataset_root)
        except Exception:
            root_abs = None
        if root_abs:
            candidates.extend([
                os.path.join(root_abs, "FaultLogs"),
                os.path.join(root_abs, "data", "FaultLogs"),
            ])
            if root_abs.lower().endswith("faultlogs"):
                candidates.append(root_abs)
    report_dir = os.path.dirname(report_path or ".") or "."
    candidates.extend([
        os.path.abspath(os.path.join(report_dir, "FaultLogs")),
        os.path.abspath(os.path.join(report_dir, "data", "FaultLogs")),
        os.path.abspath(os.path.join(here, os.pardir, "data", "FaultLogs")),
        os.path.abspath(os.path.join(os.getcwd(), "data", "FaultLogs")),
    ])
    seen = set()
    for d in candidates:
        if not d:
            continue
        d_abs = os.path.abspath(d)
        if d_abs in seen:
            continue
        seen.add(d_abs)
        try:
            if os.path.isdir(d_abs):
                return d_abs
        except Exception:
            continue
    return None

def _load_fault_rows_df(fault_dir: Optional[str]) -> Optional[pd.DataFrame]:
    if not fault_dir:
        return None
    try:
        import glob
        from . import faults as _faults
        files = sorted(glob.glob(os.path.join(fault_dir, "*.csv")))
        if not files:
            return None
        dfs = []
        for fp in files:
            try:
                df = _faults.read_varlen_csv(fp)
            except Exception:
                continue
            df["__source_file"] = os.path.basename(fp)
            dfs.append(df)
        if not dfs:
            return None
        merged = pd.concat(dfs, ignore_index=True)
        merged = merged.sort_values("ts").reset_index(drop=True)
        time_col = merged["__time_col"].iloc[0] if "__time_col" in merged.columns else "Time"
        merged["_fault_list"] = merged.apply(lambda r: _faults.extract_fault_tokens(r.to_dict(), time_col), axis=1)
        exploded = merged.explode("_fault_list").rename(columns={"_fault_list": "fault"})
        if exploded is None or len(exploded) == 0:
            return None
        exploded["fault"] = exploded["fault"].astype(str)
        exploded["level"] = exploded["fault"].apply(_faults.level_from_fault)
        exploded["ts"] = pd.to_datetime(exploded["ts"], errors="coerce")
        exploded = exploded.dropna(subset=["ts", "fault"]).reset_index(drop=True)
        def _lvl_ok(x):
            try:
                return int(x) >= 3
            except Exception:
                return False
        exploded = exploded[exploded["level"].apply(_lvl_ok)]
        return exploded[["ts", "fault", "level"]]
    except Exception:
        return None

def _annotate_protection_reason_df(df: Optional[pd.DataFrame], faults_df: Optional[pd.DataFrame], time_col: str = "time", etype_col: str = "event_type", win_seconds: int = 60) -> Optional[pd.DataFrame]:
    if df is None or len(df) == 0:
        return df
    if faults_df is None or len(faults_df) == 0:
        out = df.copy()
        out["保护触发原因"] = ""
        return out
    try:
        out = df.copy()
        out[time_col] = pd.to_datetime(out[time_col], errors="coerce")
        faults_df = faults_df.copy()
        faults_df["ts"] = pd.to_datetime(faults_df["ts"], errors="coerce")
        faults_df = faults_df.dropna(subset=["ts"]).sort_values("ts").reset_index(drop=True)
        mask_target = out[etype_col].astype(str).isin([
            "charge_end",
            "discharge_end",
            "charge_interrupt",
            "discharge_interrupt",
            "power_on_failure",
        ])
        reasons = []
        for i, r in out.iterrows():
            if not bool(mask_target.iloc[i]):
                reasons.append("")
                continue
            t = r.get(time_col)
            if pd.isna(t):
                reasons.append("")
                continue
            t0 = pd.to_datetime(t) - pd.Timedelta(seconds=win_seconds)
            t1 = pd.to_datetime(t) + pd.Timedelta(seconds=win_seconds)
            sub = faults_df[(faults_df["ts"] >= t0) & (faults_df["ts"] <= t1)]
            if len(sub) == 0:
                reasons.append("")
                continue
            sub = sub.sort_values("ts")
            uniq = []
            seen = set()
            for f in sub["fault"].tolist():
                if f not in seen:
                    uniq.append(f)
                    seen.add(f)
            reasons.append("、".join(uniq))
        out["保护触发原因"] = reasons
        return out
    except Exception:
        out = df.copy()
        out["保护触发原因"] = ""
        return out


def _merge_adjacent_charge_discharge_events(ev_df: Optional[pd.DataFrame], max_gap_seconds: float = INTERRUPT_RESUME_MAX_GAP_SECONDS) -> Optional[pd.DataFrame]:
    if ev_df is None or len(ev_df) == 0:
        return ev_df

    df = ev_df.copy()
    df["time"] = pd.to_datetime(df["time"], errors="coerce")
    gap = pd.Timedelta(seconds=float(max_gap_seconds))
    label_map_cn = {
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

    change_map: Dict[int, str] = {}
    df_sorted = df.reset_index().sort_values("time")
    # 预处理：同一相位在出现 end 之前再次遇到 start，则视为“继续”，避免多余的 start 干扰周期配对
    for phase in ("charge", "discharge"):
        start_token = f"{phase}_start"
        end_token = f"{phase}_end"
        open_start_ts: Optional[pd.Timestamp] = None
        for ridx, row in df_sorted.iterrows():
            et = str(row["event_type"])
            ts = row["time"]
            idx = int(row["index"])
            if pd.isna(ts):
                continue
            if et == start_token:
                if open_start_ts is not None:
                    df_sorted.at[ridx, "event_type"] = f"{phase}_resume"
                    change_map[idx] = f"{phase}_resume"
                    continue
                open_start_ts = ts
            elif et == end_token and open_start_ts is not None:
                open_start_ts = None

    for phase in ("charge", "discharge"):
        start_token = f"{phase}_start"
        end_token = f"{phase}_end"
        stack: List[Tuple[int, pd.Timestamp]] = []
        segments: List[Tuple[int, pd.Timestamp, int, pd.Timestamp]] = []
        other_phase_tokens = {"discharge_start", "discharge_end"} if phase == "charge" else {"charge_start", "charge_end"}
        for _, row in df_sorted.iterrows():
            idx = int(row["index"])
            et = str(row["event_type"])
            ts = row["time"]
            if pd.isna(ts):
                continue
            if et == start_token:
                stack.append((idx, ts))
            elif et == end_token and stack:
                start_idx, start_ts = stack.pop()
                if pd.isna(start_ts) or ts < start_ts:
                    continue
                segments.append((start_idx, start_ts, idx, ts))
        segments.sort(key=lambda seg: seg[1])
        if not segments:
            continue
        group: List[Tuple[int, pd.Timestamp, int, pd.Timestamp]] = [segments[0]]
        for seg in segments[1:]:
            prev_seg = group[-1]
            gap_td = seg[1] - prev_seg[3]
            if pd.isna(gap_td):
                gap_td = pd.Timedelta(0)
            has_other_phase = False
            try:
                t0 = prev_seg[3]; t1 = seg[1]
                mask = (df_sorted["time"] > t0) & (df_sorted["time"] < t1) & df_sorted["event_type"].isin(other_phase_tokens)
                has_other_phase = bool(mask.any())
            except Exception:
                has_other_phase = False
            if gap_td <= gap and not has_other_phase:
                group.append(seg)
            else:
                if len(group) > 1:
                    for prev_item, next_item in zip(group[:-1], group[1:]):
                        change_map[prev_item[2]] = f"{phase}_interrupt"
                        change_map[next_item[0]] = f"{phase}_resume"
                group = [seg]
        if len(group) > 1:
            for prev_item, next_item in zip(group[:-1], group[1:]):
                change_map[prev_item[2]] = f"{phase}_interrupt"
                change_map[next_item[0]] = f"{phase}_resume"

    if change_map:
        for idx, new_type in change_map.items():
            if idx in df.index:
                df.at[idx, "event_type"] = new_type
                if "phase_cn" in df.columns:
                    df.at[idx, "phase_cn"] = label_map_cn.get(new_type, df.at[idx, "phase_cn"])

    df = df.sort_values("time").reset_index(drop=True)
    return df


CURRENT_BASE_C = 133.0
_CURRENT_DENOMS = [1, 2, 4, 8, 16]
_SEGMENT_MODE_REL_TOL = 0.15


def _normalize_float(value) -> Optional[float]:
    try:
        val = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(val):
        return None
    return float(val)


def _approximate_power_level(
    phase_label: Optional[str],
    power_kw: Optional[float],
    rack_meta: Optional[Dict[str, float]] = None,
) -> Dict[str, Optional[float]]:
    power_val = _normalize_float(power_kw)
    if power_val is None or power_val <= 0:
        return {
            "label": "未知功率",
            "raw_label": "未知功率",
            "denom": None,
            "rel_err": None,
            "abs_err": None,
            "approx_kw": None,
            "value_kw": None,
        }
    base_key = None
    if phase_label == "charge":
        base_key = "expected_charge_kwh"
    elif phase_label == "discharge":
        base_key = "total_discharge_kwh"
    label = f"{power_val:.1f}kW"
    best = {
        "label": label,
        "raw_label": label,
        "denom": None,
        "rel_err": None,
        "abs_err": None,
        "approx_kw": None,
        "value_kw": power_val,
    }
    if base_key and rack_meta:
        try:
            base_val = float(rack_meta.get(base_key, float("nan")))
        except (TypeError, ValueError):
            base_val = float("nan")
        if np.isfinite(base_val) and base_val > 0:
            best_denom: Optional[int] = None
            best_rel: Optional[float] = None
            best_abs: Optional[float] = None
            best_approx: Optional[float] = None
            for denom in range(1, 21):
                approx = base_val / denom
                if approx <= 0:
                    continue
                abs_err = abs(approx - power_val)
                rel_err = abs_err / approx if approx else None
                if best_rel is None or (rel_err is not None and rel_err < best_rel):
                    best_rel = rel_err
                    best_abs = abs_err
                    best_denom = denom
                    best_approx = approx
            if best_denom is not None:
                ratio = "P" if best_denom == 1 else f"P/{best_denom}"
                best.update(
                    {
                        "label": f"{ratio}({power_val:.1f}kW)",
                        "denom": best_denom,
                        "rel_err": best_rel,
                        "abs_err": best_abs,
                        "approx_kw": best_approx,
                    }
                )
    return best


def _approximate_current_level(
    current_a: Optional[float],
    base_current_c: float = CURRENT_BASE_C,
    denominators: Optional[List[int]] = None,
) -> Dict[str, Optional[float]]:
    current_val = _normalize_float(current_a)
    if current_val is None or current_val <= 0:
        return {
            "label": "未知电流",
            "raw_label": "未知电流",
            "denom": None,
            "rel_err": None,
            "abs_err": None,
            "approx_a": None,
            "value_a": None,
        }
    dens = denominators or _CURRENT_DENOMS
    best_denom: Optional[int] = None
    best_rel: Optional[float] = None
    best_abs: Optional[float] = None
    best_approx: Optional[float] = None
    for denom in dens:
        approx = base_current_c / denom
        if approx <= 0:
            continue
        abs_err = abs(approx - current_val)
        rel_err = abs_err / approx if approx else None
        if best_rel is None or (rel_err is not None and rel_err < best_rel):
            best_rel = rel_err
            best_abs = abs_err
            best_denom = denom
            best_approx = approx
    if best_denom is None:
        label = f"{current_val:.1f}A"
    else:
        ratio = "C" if best_denom == 1 else f"C/{best_denom}"
        label = f"{ratio}({current_val:.1f}A)"
    return {
        "label": label,
        "raw_label": f"{current_val:.1f}A",
        "denom": best_denom,
        "rel_err": best_rel,
        "abs_err": best_abs,
        "approx_a": best_approx,
        "value_a": current_val,
    }


def classify_segment_operation(
    phase_label: Optional[str],
    power_kw: Optional[float],
    current_a: Optional[float],
    rack_meta: Optional[Dict[str, float]] = None,
    rel_tol: float = _SEGMENT_MODE_REL_TOL,
) -> Dict[str, object]:
    power_info = _approximate_power_level(phase_label, power_kw, rack_meta)
    current_info = _approximate_current_level(current_a)

    candidates: List[Tuple[str, Dict[str, Optional[float]]]] = []
    if power_info.get("rel_err") is not None:
        candidates.append(("constant-power", power_info))
    if current_info.get("rel_err") is not None:
        candidates.append(("constant-current", current_info))

    chosen_mode = "unknown"
    chosen_info = None
    chosen_err: Optional[float] = None

    filtered = [
        (mode, info)
        for mode, info in candidates
        if info.get("rel_err") is not None and info["rel_err"] <= rel_tol  # type: ignore[index]
    ]
    working = filtered if filtered else candidates
    if working:
        working.sort(key=lambda item: (item[1].get("rel_err") if item[1].get("rel_err") is not None else float("inf")))
        chosen_mode, chosen_info = working[0]
        chosen_err = chosen_info.get("rel_err") if chosen_info else None

    if chosen_info is None:
        if current_info.get("value_a") is not None and current_info.get("value_a") > 0:
            chosen_mode = "constant-current"
            chosen_info = current_info
        elif power_info.get("value_kw") is not None and power_info.get("value_kw") > 0:
            chosen_mode = "constant-power"
            chosen_info = power_info
        else:
            chosen_mode = "unknown"
            chosen_info = {"label": "未知设定"}

    primary_label = chosen_info.get("label") if isinstance(chosen_info, dict) else "未知设定"
    power_label = power_info.get("label")
    current_label = current_info.get("label")

    mode_label_map = {
        "constant-power": "恒功率",
        "constant-current": "恒流",
        "unknown": "未知模式",
    }

    return {
        "mode": chosen_mode,
        "mode_label": mode_label_map.get(chosen_mode, "未知模式"),
        "primary_label": primary_label,
        "power_label": power_label,
        "current_label": current_label,
        "power_fraction_denom": power_info.get("denom"),
        "current_fraction_denom": current_info.get("denom"),
        "power_rel_err": power_info.get("rel_err"),
        "current_rel_err": current_info.get("rel_err"),
        "power_value_kw": power_info.get("value_kw"),
        "current_value_a": current_info.get("value_a"),
        "mode_rel_err": chosen_err,
    }

# === Added for "Cells" header shift + first-row print (aligned with temp script behavior) ===
def _shift_header_left(df: pd.DataFrame, k: int = 1, group_name: str = "Cells") -> pd.DataFrame:
    """
    将表头左移 k 列（仅改列名，不改数据），末尾补 EXTRA# 列名。
    与温度脚本中表头左移的思路一致，仅替换列名顺序，保持数据矩阵不变。
    """
    cols = list(df.columns)
    if not cols:
        return df
    # 统一 k 到 [0, len(cols)) 区间
    k = k % len(cols)
    if k == 0:
        return df
    new_cols = cols[k:] + [f"EXTRA{i+1}" for i in range(k)]
    df2 = df.copy()
    df2.columns = new_cols
    try:
        print(f"[表头左移] {group_name}: 左移 {k} 列。", flush=True)
    except Exception:
        pass

    # 追加：按所有发生时刻标注充/放电结束对应电芯（与表格一致）
    try:
        if isinstance(events_df, pd.DataFrame) and len(events_df):
            ev2 = events_df.copy(); ev2['time'] = pd.to_datetime(ev2['time'], errors='coerce')
            def _nearest_idx2(ts):
                try:
                    return int((X - ts).abs().argmin())
                except Exception:
                    return None
            for _, rr in ev2[ev2['event_type']=='charge_end'].sort_values('time').iterrows():
                tt = pd.to_datetime(rr['time'])
                ii = _nearest_idx2(tt)
                if ii is None: continue
                row = pd.to_numeric(cells_df.iloc[int(ii)], errors='coerce')
                if row.isna().all(): continue
                cmax = str(row.idxmax()); vmax = float(row.max())
                plt.plot(X, cells_df[cmax].to_numpy(), linewidth=1.4, alpha=0.9, color='#d62728', zorder=6)
                yt = float(cells_df[cmax].iloc[int(ii)])
                plt.annotate(f"{cmax} 充电结束 {vmax:.3f}V", xy=(tt, yt), xytext=(12, 10), textcoords='offset points',
                             arrowprops=dict(arrowstyle='->', lw=1.0), fontsize=9,
                             bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85))
            for _, rr in ev2[ev2['event_type']=='discharge_end'].sort_values('time').iterrows():
                tt = pd.to_datetime(rr['time'])
                ii = _nearest_idx2(tt)
                if ii is None: continue
                row = pd.to_numeric(cells_df.iloc[int(ii)], errors='coerce')
                if row.isna().all(): continue
                cmin = str(row.idxmin()); vmin = float(row.min())
                plt.plot(X, cells_df[cmin].to_numpy(), linewidth=1.4, alpha=0.9, color='#1f77b4', zorder=6)
                yt = float(cells_df[cmin].iloc[int(ii)])
                plt.annotate(f"{cmin} 放电结束 {vmin:.3f}V", xy=(tt, yt), xytext=(12, -12), textcoords='offset points',
                             arrowprops=dict(arrowstyle='->', lw=1.0), fontsize=9,
                             bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85))
    except Exception:
        pass
    return df2

def _print_first_row_cells(df: pd.DataFrame, max_cells: int = 50, stage: str = "初始"):
    """
    输出第一行的电芯列（前 max_cells 个），用于快速肉眼校验左移后的对齐情况。
    依赖 _find_cell_columns 函数来识别电芯列名（例如 V1..V50 / Cell1..Cell50 等）。
    """
    try:
        cell_cols = _find_cell_columns(df)
    except Exception:
        # 兜底：简单启发式匹配
        cell_cols = [c for c in df.columns if re.match(r'(?i)^(v|cell)\d+$', str(c).strip())]
    if not cell_cols:
        return
    cell_cols = cell_cols[:max_cells]
    if len(df) == 0:
        return
    row = df.iloc[0]
    parts = []
    for c in cell_cols:
        v = row.get(c, float('nan'))
        try:
            v = float(v)
        except Exception:
            pass
        s = "NaN" if (isinstance(v, float) and (v != v)) else v  # NaN 检测
        parts.append(f"{c}={s}")
    try:
        print(f"[检查-{stage}] Cells 第一行前{len(cell_cols)}个电芯：", flush=True)
        print(", ".join(parts), flush=True)
    except Exception:
        pass
# === end added ===
def _shift_header_right(df: pd.DataFrame, k: int = 1, group_name: str = "Cells") -> pd.DataFrame:
    """将表头右移 k 列（仅改列名，不改数据）。"""
    cols = list(df.columns)
    if not cols:
        return df
    k = k % len(cols)
    if k == 0:
        return df
    new_cols = [f"EXTRA{i+1}" for i in range(k)] + cols[:-k]
    df2 = df.copy()
    df2.columns = new_cols
    try:
        print(f"[表头右移] {group_name}: 右移 {k} 列。", flush=True)
    except Exception:
        pass
    return df2

def _is_number_like(x):
    try:
        float(str(x).strip())
        return True
    except Exception:
        return False

def _auto_shift_cells_header(df: pd.DataFrame) -> pd.DataFrame:
    """根据首行是否为数值来自动选择左移或右移，避免 V1 打印成时间字符串。"""
    # 基线：原始
    def good(df_test):
        try:
            cols = _find_cell_columns(df_test)
        except Exception:
            cols = [c for c in df_test.columns if re.match(r'(?i)^(v|cell)\d+$', str(c).strip())]
        if not cols or len(df_test) == 0:
            return False
        first_col = cols[0]
        val = df_test.iloc[0][first_col]
        return _is_number_like(val)
    # 先按“左移 1 列”尝试
    df_left = _shift_header_left(df, 1, "Cells")
    if good(df_left):
        return df_left
    # 不行则尝试“右移 1 列”
    df_right = _shift_header_right(df, 1, "Cells")
    if good(df_right):
        return df_right
    # 都不行则不移动
    print("[表头智能调整] 保持原始表头（未能判定需要左移或右移）。", flush=True)
    return df



# =============== 字体（中文友好） ===============
def _setup_font():
    """
    尝试自动注册可用的中文字体（优先 Windows 字体与常见 Linux 字体），避免中文变方块。
    """
    try:
        import matplotlib
        from matplotlib import font_manager
        candidates = [
            "/mnt/c/Windows/Fonts/msyh.ttc",          # 微软雅黑
            "/mnt/c/Windows/Fonts/simhei.ttf",        # 黑体
            "/mnt/c/Windows/Fonts/simsun.ttc",        # 宋体
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansSC-Regular.otf",
            "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        ]
        found_names = []
        for p in candidates:
            if os.path.exists(p):
                try:
                    font_manager.fontManager.addfont(p)
                    name = font_manager.FontProperties(fname=p).get_name()
                    if name:
                        found_names.append(name)
                except Exception:
                    continue
        # 将找到的字体置顶，后面跟通用回退列表
        families = found_names + [
            'SimHei', 'Microsoft YaHei', 'Noto Sans CJK SC', 'PingFang SC',
            'WenQuanYi Micro Hei', 'Heiti SC', 'Arial Unicode MS', 'DejaVu Sans'
        ]
        matplotlib.rcParams['font.sans-serif'] = families
        matplotlib.rcParams['axes.unicode_minus'] = False
    except Exception:
        pass

# =============== 公共小工具 ===============
def _norm_col(col: str) -> str:
    s = col.strip().lower()
    s = re.sub(r"\s*\(.*?\)\s*", "", s)
    s = s.replace(" ", "").replace("_", "")
    return s

def _looks_like_datetime(series, sample_size: int = 200, threshold: float = 0.5) -> bool:
    try:
        ser = pd.Series(series).dropna()
    except Exception:
        return False
    if ser.empty:
        return False
    if pd.api.types.is_numeric_dtype(ser):
        # epoch seconds 或 Excel serial 一般数量级较大，若数值太小则视为非时间（避免把电压当成时间）
        if ser.abs().max() < 1e6:
            return False
    sample = ser.head(sample_size)
    parsed = pd.to_datetime(sample, errors="coerce")
    return parsed.notna().mean() >= threshold

def _ensure_time_column(df: pd.DataFrame) -> pd.DataFrame:
    has_col = 'Time' in df.columns
    ts_col = pd.to_datetime(df['Time'], errors='coerce') if has_col else pd.Series([pd.NaT]*len(df))
    try:
        ts_idx = pd.to_datetime(df.index, errors='coerce')
    except Exception:
        ts_idx = pd.Series([pd.NaT]*len(df))

    col_ok = ts_col.notna().mean() > 0.5
    idx_ok = getattr(ts_idx, 'notna', lambda: pd.Series())().mean() > 0.5

    def _near_epoch(s: pd.Series) -> bool:
        if s.notna().sum() == 0: return False
        try:
            span = (s.max() - s.min()).total_seconds()
            epoch_year_med = s.dt.year.median()
            return (epoch_year_med <= 1971) and (span < 5)
        except Exception:
            return False

    if idx_ok and (not col_ok or _near_epoch(ts_col)):
        df = df.copy()
        df['Time'] = df.index.to_numpy()
        df['_Time'] = pd.to_datetime(df['Time'], errors='coerce')
        df.reset_index(drop=True, inplace=True)
        return df

    if col_ok:
        df = df.copy()
        ts = ts_col.copy()
        if ts.isna().any():
            try:
                ts = ts.ffill()
            except Exception:
                pass
            try:
                ts = ts.bfill()
            except Exception:
                pass
        if ts.isna().any():
            n = len(df)
            fallback = pd.to_datetime(np.arange(n), unit='s', origin=pd.Timestamp('1970-01-01'))
            ts = fallback
        df['_Time'] = ts
        return df

    n = len(df)
    df = df.copy()
    df['_Time'] = pd.to_datetime(np.arange(n), unit='s', origin=pd.Timestamp('1970-01-01'))
    return df

def _read_all_csv(folder: str, prefix: str) -> pd.DataFrame:
    files = sorted([os.path.join(folder, f)
                    for f in os.listdir(folder)
                    if f.lower().endswith(".csv") and os.path.basename(f).lower().startswith(prefix.lower())])
    if not files:
        raise RuntimeError(f"目录没有 {prefix}*.csv：{folder}")
    dfs = []
    for f in files:
        df = None
        for kwargs in (dict(engine='python'),
                       dict(engine='python', encoding='utf-8-sig', on_bad_lines='skip')):
            try:
                df = pd.read_csv(f, **kwargs); break
            except Exception:
                df = None
        if df is None: continue
        # === Cells: shift header LEFT by 1 BEFORE any processing ===
        try:
            _pfx = prefix.lower() if isinstance(prefix, str) else str(prefix).lower()
        except Exception:
            _pfx = str(prefix).lower()
        if 'cellvoltagelog' in _pfx:
            time_cands = {"time","timestamp","datetime","logtime","date"}
            cols = list(df.columns)
            cand_indices = [i for i, col in enumerate(cols) if _norm_col(str(col)) in time_cands]
            shift_k = None
            valid_time_idx = None
            for idx in cand_indices:
                try:
                    series = df.iloc[:, idx]
                except Exception:
                    continue
                if _looks_like_datetime(series):
                    valid_time_idx = idx
                    break
            if valid_time_idx is not None:
                if valid_time_idx > 0:
                    shift_k = valid_time_idx
            elif cand_indices:
                first_cand = cand_indices[0]
                if first_cand == 0:
                    idx_dt_ratio = 0.0
                    try:
                        idx_sample = pd.Series(df.index).head(200)
                        parsed_idx = pd.to_datetime(idx_sample, errors="coerce")
                        idx_dt_ratio = parsed_idx.notna().mean()
                    except Exception:
                        idx_dt_ratio = 0.0
                    if idx_dt_ratio >= 0.5:
                        shift_k = 1
                else:
                    shift_k = first_cand
            if shift_k:
                df = _shift_header_left(df, k=shift_k, group_name='Cells')
                if len(dfs) == 0 and len(df) > 0:
                    _print_first_row_cells(df, max_cells=50, stage='左移后首行')
            else:
                if len(dfs) == 0 and len(df) > 0:
                    _print_first_row_cells(df, max_cells=50, stage='首行快照')
        # === end shift ===
        df['_source_file'] = os.path.basename(f)
        df = _ensure_time_column(df)
        dfs.append(df)
    if not dfs:
        raise RuntimeError(f"{prefix} CSV 读取失败。")
    data = pd.concat(dfs, ignore_index=True)
    data = data.sort_values('_Time').reset_index(drop=True)
    return data

def _window_size_by_seconds(t_sec: np.ndarray, seconds: float) -> int:
    if len(t_sec) < 2 or seconds <= 0: return 1
    dt = np.median(np.diff(t_sec))
    if not np.isfinite(dt) or dt <= 0: return max(1, int(seconds))
    return max(1, int(round(seconds / dt)))

def _lin_slope_std_vs_time(y: np.ndarray, t_sec: np.ndarray) -> Tuple[float, float]:
    mask = np.isfinite(y) & np.isfinite(t_sec)
    if mask.sum() < 2:
        return 0.0, 1e9
    x = t_sec[mask].astype(float)
    Y = y[mask].astype(float)
    xm = x.mean(); ym = np.nanmean(Y)
    denom = ((x-xm)**2).sum()
    if denom <= 0:
        return 0.0, float(np.nanstd(Y))
    slope = ((x-xm)*(Y-ym)).sum()/denom  # V/s
    yfit = ym + slope*(x-xm)
    resid = Y - yfit
    return float(slope), float(np.nanstd(resid))

def _clean_series(V_raw: pd.Series, t_sec: np.ndarray,
                  v_min: Optional[float], v_max: Optional[float],
                  hampel_window_s: float, hampel_n_sigma: float) -> Tuple[pd.Series, dict]:
    time_index = pd.to_datetime(t_sec, unit="s")
    Vt = pd.Series(pd.to_numeric(V_raw, errors="coerce").to_numpy(copy=True), index=time_index)

    meta = {"clip_min": v_min, "clip_max": v_max, "hampel_window_s": hampel_window_s, "hampel_n_sigma": hampel_n_sigma, "n_clip": 0, "n_hampel": 0}
    if v_min is not None:
        bad = Vt < v_min; meta["n_clip"] += int(bad.sum()); Vt[bad] = np.nan
    if v_max is not None:
        bad = Vt > v_max; meta["n_clip"] += int(bad.sum()); Vt[bad] = np.nan
    if Vt.isna().any():
        Vt = Vt.interpolate(method="time", limit_direction="both")
    if hampel_window_s and hampel_window_s > 0:
        w = _window_size_by_seconds(t_sec, hampel_window_s)
        x = Vt.to_numpy().copy()
        med = pd.Series(x).rolling(window=max(3,w), center=True, min_periods=1).median().to_numpy()
        mad = pd.Series(np.abs(x - med)).rolling(window=max(3,w), center=True, min_periods=1).median().to_numpy()
        sigma = 1.4826 * mad
        outliers = np.abs(x - med) > (hampel_n_sigma * sigma)
        meta["n_hampel"] = int(np.nansum(outliers))
        x[outliers] = med[outliers]
        Vt = pd.Series(x, index=Vt.index)

    V = pd.Series(Vt.to_numpy(), index=V_raw.index)
    return V, meta

# =================== New helper for Cells: detect initial phase from Aux current ===================

# =================== Current-threshold events across full timeline (±5A) ===================
def _detect_current_segments(df: pd.DataFrame,
                             pos_thresh: float = 5.0,
                             neg_thresh: float = -5.0,
                             hold_s: float = 2.0,
                             min_dur_s: float = 10.0,
                             gap_merge_s: float = 3.0,
                             time_col: str = "_Time",
                             cur_cands: Optional[List[str]] = None) -> List[Dict[str, object]]:
    """
    在 Aux 全时间轴上用电流阈值判断充/放段：I > +pos_thresh → 充；I < neg_thresh → 放；其余为静置。
    - 先用滑窗(≈2s)中值平滑电流；
    - 去抖：新状态必须至少维持 hold_s 秒；
    - 合并同类小间隙（< gap_merge_s）；
    - 过滤时长 < min_dur_s 的段；
    返回列表：[{"mode":"charge"/"discharge","t0":ts0,"t1":ts1}]
    """
    try:
        cur_cands = cur_cands or ["ShuntCurrent (A)","PackCurrent (A)","Current","ShuntCurrent"]
        t = pd.to_datetime(df[time_col], errors="coerce")
        cur_col = _guess_col(df, cur_cands)
        if cur_col is None or t.isna().all():
            return []
        I = pd.to_numeric(df[cur_col], errors="coerce").to_numpy(dtype=float)
        tsec = (pd.to_datetime(t).astype("int64")//10**9).to_numpy(dtype=float)
        # 2s 中值平滑
        W = _window_size_by_seconds(tsec, 2.0)
        x = pd.Series(I).rolling(window=max(3, W), center=True, min_periods=1).median().to_numpy()
        # 初始三态：+1 / 0 / -1
        state = (x > float(pos_thresh)).astype(int) - (x < float(neg_thresh)).astype(int)
        # 去抖：将维持时长 < hold_s 的片段吞并为前后相邻的状态（若相邻同号则并入同号，否则归 0）
        def _runs(arr):
            if len(arr)==0: return []
            out=[]; s=arr[0]; i0=0
            for i in range(1,len(arr)):
                if arr[i]!=s:
                    out.append((s, i0, i-1)); s=arr[i]; i0=i
            out.append((s, i0, len(arr)-1)); return out
        runs = _runs(state)
        H = max(1, _window_size_by_seconds(tsec, float(hold_s)))
        st = state.copy()
        for val, i0, i1 in runs:
            if (i1 - i0 + 1) < H:
                prev_val = state[i0-1] if i0-1 >= 0 else 0
                next_val = state[i1+1] if i1+1 < len(state) else 0
                rep = prev_val if prev_val == next_val else 0
                st[i0:i1+1] = rep
        # 合并“同类短间隙”
        state2 = st.copy()
        G = max(1, _window_size_by_seconds(tsec, float(gap_merge_s)))
        # 遍历 0-run，若左右同号且间隙 < G → 填平为该同号
        for val, i0, i1 in _runs(state2):
            if val != 0:
                continue
            if (i1 - i0 + 1) > G:
                continue
            left = state2[i0-1] if i0-1 >= 0 else 0
            right = state2[i1+1] if i1+1 < len(state2) else 0
            if left != 0 and left == right:
                state2[i0:i1+1] = left
        # 提取段并过滤最小时长
        runs2 = _runs(state2)
        M = max(1, _window_size_by_seconds(tsec, float(min_dur_s)))
        segs: List[Dict[str, object]] = []
        for val, i0, i1 in runs2:
            if val == 0:
                continue
            if (i1 - i0 + 1) < M:
                continue
            t0 = pd.to_datetime(int(tsec[i0])*1e9)
            t1 = pd.to_datetime(int(tsec[i1])*1e9)
            segs.append({"mode": ("charge" if val>0 else "discharge"), "t0": t0, "t1": t1, "i0": int(i0), "i1": int(i1)})
        return segs
    except Exception:
        return []


def _current_segments_from_aux_dir(cells_folder: str,
                                   cells_t0: pd.Timestamp,
                                   cells_t1: pd.Timestamp,
                                   pos_thresh: float = 5.0,
                                   neg_thresh: float = -5.0,
                                   hold_s: float = 2.0,
                                   min_dur_s: float = 1.0,
                                   gap_merge_s: float = 3.0) -> List[Dict[str, object]]:
    """读取同测目录 AuxDataLogs，返回限制在 [cells_t0, cells_t1] 内的电流分段。
    - 使用 _parse_time_like_v3 对 Aux 的时间轴做鲁棒解析（与 Aux 模块一致），避免绝对/相对时间不一致导致的错窗。
    - 若按 [cells_t0, cells_t1] 裁剪后为空，则回退为全量 Aux 时间轴（尽力而为）。
    """
    try:
        base = os.path.abspath(os.path.join(cells_folder, os.pardir))
        candidates = [os.path.join(base, "AuxDataLogs"),
                      os.path.join(os.path.abspath(os.path.join(base, os.pardir)), "AuxDataLogs")]
        aux_dir = None
        for d in candidates:
            if os.path.isdir(d):
                aux_dir = d; break
        if aux_dir is None:
            return []
        aux = _read_all_csv(aux_dir, prefix="auxdatalog")
        # Robust time like in Aux (v3)
        aux["_Time"] = _parse_time_like_v3(aux)
        aux["_Time"] = pd.to_datetime(aux["_Time"], errors="coerce")
        t0 = pd.to_datetime(cells_t0); t1 = pd.to_datetime(cells_t1)
        sub = aux[(aux["_Time"] >= t0) & (aux["_Time"] <= t1)].copy()
        if sub.empty:
            # fallback: try full aux if clipping yields nothing
            sub = aux.copy()
        segs = _detect_current_segments(sub, pos_thresh=pos_thresh, neg_thresh=neg_thresh,
                                        hold_s=hold_s, min_dur_s=min_dur_s, gap_merge_s=gap_merge_s,
                                        time_col="_Time", cur_cands=["ShuntCurrent (A)","PackCurrent (A)","Current","ShuntCurrent"])
        return segs
    except Exception:
        return []

def _compute_jump_list(v_arr: np.ndarray, jump_thresh: float) -> List[Tuple[int, float]]:
    """跳变列表 [(k, dv)]，同号且近邻的合并以更大者代表（与原逻辑一致）。"""
    n = len(v_arr)
    if n < 2:
        return []
    jumps = [(k, float(v_arr[k+1] - v_arr[k])) for k in range(n-1) if abs(v_arr[k+1] - v_arr[k]) >= jump_thresh]
    comp = []
    for k, d in jumps:
        if comp and (k - comp[-1][0] <= 2) and ((d > 0) == (comp[-1][1] > 0)):
            if abs(d) > abs(comp[-1][1]):
                comp[-1] = (k, d)
        else:
            comp.append((k, d))
    return comp

def _nearest_jump_index(comp: List[Tuple[int,float]], k_ref: int, sign: int, max_dist: int = 50) -> Optional[int]:
    """在跳变列表中找最近且方向为 sign 的 k。未找到返回 None。"""
    if not comp:
        return None
    best_k = None; best_d = 10**9
    for k, d in comp:
        if (sign > 0 and d <= 0) or (sign < 0 and d >= 0):
            continue
        dd = abs(k - k_ref)
        if dd < best_d and dd <= max_dist:
            best_d = dd; best_k = k
    return best_k

def _refine_segments_with_voltage(v_arr: np.ndarray,
                                  t_sec: np.ndarray,
                                  jump_thresh: float,
                                  plateau_window_s: float,
                                  flat_slope_max_vps: float,
                                  flat_std_max: float,
                                  ramp_window_s: float,
                                  ramp_slope_min_vps: float,
                                  ramp_std_max: float,
                                  look_s: float,
                                  segments: List[Dict[str, object]]) -> List[Dict[str, object]]:
    """
    用电压“跳变+平台”在电流段的边界附近精修起止；若失败则落回电流边界对应的最近索引。
    返回事件列表（含 *_start/_end 以及可用时的 *_start_pre/_end_post）。
    """
    out: List[Dict[str, object]] = []
    n = len(v_arr)
    if n == 0 or not segments:
        return out

    comp = _compute_jump_list(v_arr, jump_thresh)
    # map time->index
    def _nearest_idx_from_ts(ts: pd.Timestamp) -> int:
        try:
            x = float(pd.to_datetime(ts).value) / 1e9
            return int(np.argmin(np.abs(t_sec - x)))
        except Exception:
            return 0

    # search widths in samples
    w_ramp = _window_size_by_seconds(t_sec, ramp_window_s)
    w_plateau = _window_size_by_seconds(t_sec, plateau_window_s)
    look_N = max(w_ramp, w_plateau, _window_size_by_seconds(t_sec, look_s))

    for seg in segments:
        mode = str(seg.get("mode","")).lower()
        if mode not in ("charge","discharge"):
            continue
        sign = +1 if mode == "charge" else -1
        k0_coarse = _nearest_idx_from_ts(seg.get("t0"))
        k1_coarse = _nearest_idx_from_ts(seg.get("t1"))
        if k1_coarse <= k0_coarse:
            k1_coarse = min(n-1, k0_coarse + max(1, w_ramp))

        # --- refine start ---
        k_edge_start = _nearest_jump_index(comp, k0_coarse, sign=sign, max_dist=look_N)
        if k_edge_start is None:
            start_idx = k0_coarse; pre_idx = None
        else:
            pre_idx = _find_flat_plateau_before(v_arr, t_sec, k_edge_start, plateau_window_s, flat_slope_max_vps, flat_std_max, look_s)
            start_idx = _find_ramp_after(v_arr, t_sec, k_edge_start, ramp_window_s, ramp_slope_min_vps, ramp_std_max, sign=sign, lookahead_s=look_s)
            if start_idx is None:
                start_idx = k0_coarse

        # --- refine end ---
        k_edge_end = _nearest_jump_index(comp, k1_coarse, sign=-sign, max_dist=look_N)
        if k_edge_end is None:
            end_idx = k1_coarse; post_idx = None
        else:
            end_idx = _find_ramp_before(v_arr, t_sec, k_edge_end, ramp_window_s, ramp_slope_min_vps, ramp_std_max, sign=sign, lookback_s=look_s)
            post_idx = _find_flat_plateau_after(v_arr, t_sec, k_edge_end, plateau_window_s, flat_slope_max_vps, flat_std_max, look_s)
            if end_idx is None:
                end_idx = k1_coarse

        # correct order
        if end_idx <= start_idx:
            end_idx = min(n-1, start_idx + max(1, w_ramp))

        # append events
        if pre_idx is not None:
            out.append({"etype": f"{mode}_start_pre", "idx": int(pre_idx), "basis":"current+voltage", "basis_detail":"pre=flat_end"})
        out.append({"etype": f"{mode}_start", "idx": int(start_idx), "basis":"current+voltage", "basis_detail":"start=ramp_begin"})
        out.append({"etype": f"{mode}_end", "idx": int(end_idx), "basis":"current+voltage", "basis_detail":"end=ramp_end"})
        if post_idx is not None:
            out.append({"etype": f"{mode}_end_post", "idx": int(post_idx), "basis":"current+voltage", "basis_detail":"post=flat_begin"})

    # 事件按 idx 排序，并去除重复（相同 etype 且 idx 相近的，仅保留最早一条）
    out = sorted(out, key=lambda r: (int(r.get("idx", 0)), str(r.get("etype",""))))
    dedup: List[Dict[str, object]] = []
    last = {}
    tol = max(1, _window_size_by_seconds(t_sec, 2.0))  # 1% 采样点内视为重复
    for ev in out:
        key = str(ev.get("etype",""))
        idx = int(ev.get("idx",0))
        if key in last and abs(idx - last[key]) <= tol:
            continue
        last[key] = idx
        dedup.append(ev)
    return dedup


def _guess_col(df: pd.DataFrame, candidates: List[str]) -> Optional[str]:
    norm = {c: _norm_col(c) for c in df.columns}
    def _has_data(col: str) -> bool:
        try:
            ser = pd.to_numeric(df[col], errors="coerce")
            return ser.notna().any() and np.isfinite(ser.to_numpy(dtype=float)).any()
        except Exception:
            return False
    for name in candidates:
        nn = _norm_col(name)
        for c, n in norm.items():
            if n == nn and _has_data(c):
                return c
    for name in candidates:
        nn = _norm_col(name)
        for c, n in norm.items():
            if (nn in n or n in nn) and _has_data(c):
                return c
    # fallback: first exact match even if empty
    for name in candidates:
        nn = _norm_col(name)
        for c, n in norm.items():
            if n == nn:
                return c
    return None

def _initial_phase_from_aux(cells_folder: str, cells_t0: pd.Timestamp, window_s: float = 3.0) -> Optional[str]:
    """
    读取同一测试根目录下 AuxDataLogs，取 ShuntCurrent(A) 在 [cells_t0, cells_t0+window_s] 的数据：
      - 全部 < -5 A → 'discharge'
      - 全部 > +5 A → 'charge'
      - 全部在 (-5, +5) → None（沿用原逻辑）
      - 其它（无数据/混合/有缺失）→ None（沿用原逻辑）
    """
    try:
        base = os.path.abspath(os.path.join(cells_folder, os.pardir))
        candidates = [
            os.path.join(base, "AuxDataLogs"),
            os.path.join(os.path.abspath(os.path.join(base, os.pardir)), "AuxDataLogs"),
        ]
        aux_dir = None
        for d in candidates:
            if os.path.isdir(d):
                aux_dir = d; break
        if aux_dir is None:
            print("[初段识别] 未找到 AuxDataLogs，跳过初段电流判断。")
            return None
        aux = _read_all_csv(aux_dir, prefix="auxdatalog")
        t = pd.to_datetime(aux["_Time"])
        # 选取 cells 开始 3s 窗口；若落空则退化为 Aux 自身开头 3s
        t0 = pd.to_datetime(cells_t0)
        t1 = t0 + pd.Timedelta(seconds=float(window_s))
        sub = aux[(t >= t0) & (t <= t1)]
        if sub.empty:
            tmin = t.min(); tmax = tmin + pd.Timedelta(seconds=float(window_s))
            sub = aux[(t >= tmin) & (t <= tmax)]
        cur_col = _guess_col(aux, ["ShuntCurrent (A)","ShuntCurrent","PackCurrent (A)","Current"])
        if cur_col is None or sub.empty:
            print("[初段识别] Aux 电流列缺失或窗口无数据，跳过。")
            return None
        I = pd.to_numeric(sub[cur_col], errors="coerce")
        I = I[np.isfinite(I)]
        if len(I) == 0:
            return None
        if (I < -5.0).all():
            print(f"[初段识别] 开头{window_s}s内电流均 < -5 A → 视为放电开始。样本数={len(I)}")
            return "discharge"
        if (I >  5.0).all():
            print(f"[初段识别] 开头{window_s}s内电流均 >  5 A → 视为充电开始。样本数={len(I)}")
            return "charge"
        if ((I > -5.0) & (I < 5.0)).all():
            print(f"[初段识别] 开头{window_s}s内电流均在 (-5,5) → 沿用原逻辑。样本数={len(I)}")
            return None
        print(f"[初段识别] 开头{window_s}s内电流混合/不稳定 → 沿用原逻辑。样本数={len(I)}")
        return None
    except Exception as e:
        print("[初段识别] 失败：", e)
        return None
# ================================================================================================

# =============== 事件识别（平台锚定） ===============
def _find_flat_plateau_before(v: np.ndarray, t: np.ndarray, k_edge: int, window_s: float,
                              slope_max_vps: float, std_max: float, lookback_s: float) -> Optional[int]:
    w = _window_size_by_seconds(t, window_s); j = k_edge - 1; t0 = t[k_edge]
    while j - (w-1) >= 0 and (t0 - t[j]) <= lookback_s:
        s, sd = _lin_slope_std_vs_time(v[j-w+1:j+1], t[j-w+1:j+1])
        if abs(s) <= slope_max_vps and sd <= std_max: return int(j)
        j -= 1
    return None

def _find_flat_plateau_after(v: np.ndarray, t: np.ndarray, k_edge: int, window_s: float,
                             slope_max_vps: float, std_max: float, lookahead_s: float) -> Optional[int]:
    w = _window_size_by_seconds(t, window_s); j = k_edge + 1; t0 = t[k_edge]
    while j + (w-1) < len(v) and (t[j] - t0) <= lookahead_s:
        s, sd = _lin_slope_std_vs_time(v[j:j+w], t[j:j+w])
        if abs(s) <= slope_max_vps and sd <= std_max: return int(j)
        j += 1
    return None

def _find_ramp_after(v: np.ndarray, t: np.ndarray, k_edge: int, window_s: float,
                     slope_min_vps: float, std_max: float, sign: int, lookahead_s: float) -> Optional[int]:
    w = _window_size_by_seconds(t, window_s); j = k_edge + 1; t0 = t[k_edge]
    while j + (w-1) < len(v) and (t[j] - t0) <= lookahead_s:
        s, sd = _lin_slope_std_vs_time(v[j:j+w], t[j:j+w])
        if (sign*s) >= slope_min_vps and sd <= std_max: return int(j)
        j += 1
    return None

def _find_ramp_before(v: np.ndarray, t: np.ndarray, k_edge: int, window_s: float,
                      slope_min_vps: float, std_max: float, sign: int, lookback_s: float) -> Optional[int]:
    w = _window_size_by_seconds(t, window_s); j = k_edge - 1; t0 = t[k_edge]
    while j - (w-1) >= 0 and (t0 - t[j]) <= lookback_s:
        s, sd = _lin_slope_std_vs_time(v[j-w+1:j+1], t[j-w+1:j+1])
        if (sign*s) >= slope_min_vps and sd <= std_max: return int(j)
        j -= 1
    return None

def _voltage_only_events_plateau(v_arr: np.ndarray, t_sec: np.ndarray,
                                 jump_thresh: float,
                                 plateau_window_s: float,
                                 flat_slope_max_vps: float,
                                 flat_std_max: float,
                                 ramp_window_s: float,
                                 ramp_slope_min_vps: float,
                                 ramp_std_max: float,
                                 buffer_min_s: float,
                                 min_segment_duration_s: float,
                                 min_gap_samples: int = 2,
                                 look_s: float = 300.0,
                                 forced_initial_phase: Optional[str] = None,
                                 forced_initial_no_pre: bool = True):
    """
    平台锚定（支持“首段必闭合”）：
      - 若 forced_initial_phase in {'charge','discharge'}：
        * 从开头找同向斜坡作为 start（失败则 start=0）；
        * 优先用“第一次反向跳变”确定 end/post；
        * 如无反向跳变或 end 求不到，则“尾部兜底”给出 end（允许无 post）；
        * 一次性 append start→end，首段不产出 *_start_pre，亦不受 min_segment_duration_s 限制。
      - 其余段维持原“平台→斜坡→平台 + 最小时长”规则。
    """
    n = len(v_arr)
    if n < 3:
        return []

    # 1) 跳变压缩（合并邻近且同号的跳变，以幅值较大者代表）
    jumps = [(k, float(v_arr[k+1] - v_arr[k])) for k in range(n-1)
             if abs(v_arr[k+1] - v_arr[k]) >= jump_thresh]
    comp = []
    for k, d in jumps:
        if comp and (k - comp[-1][0] <= min_gap_samples) and ((d > 0) == (comp[-1][1] > 0)):
            if abs(d) > abs(comp[-1][1]):
                comp[-1] = (k, d)
        else:
            comp.append((k, d))

    out: List[Dict[str, object]] = []

    # 小工具
    def _find_ramp_from_beginning(sign: int) -> Optional[int]:
        w = _window_size_by_seconds(t_sec, ramp_window_s)
        j = 0; t0 = t_sec[0]
        while j + (w - 1) < n and (t_sec[j] - t0) <= look_s:
            s, sd = _lin_slope_std_vs_time(v_arr[j:j+w], t_sec[j:j+w])
            if (sign * s) >= ramp_slope_min_vps and sd <= ramp_std_max:
                return int(j)
            j += 1
        return None

    def _fallback_end_at_tail(sign: int) -> int:
        # 从尾部向前找同向斜坡的“终点”；找不到就用最后一点
        w = _window_size_by_seconds(t_sec, ramp_window_s)
        k_edge = max(1, n - 1)
        end_idx = _find_ramp_before(v_arr, t_sec, k_edge, ramp_window_s,
                                    ramp_slope_min_vps, ramp_std_max,
                                    sign=sign, lookback_s=look_s)
        return int(end_idx) if end_idx is not None else int(n - 1)

    # ===== 首段必闭合（仅当 forced_initial_phase 指明时） =====
    start_loop_i = 0
    if isinstance(forced_initial_phase, str) and forced_initial_phase.lower() in ("charge", "discharge"):
        sign = +1 if forced_initial_phase.lower() == "charge" else -1

        # 先确定 start（不立即输出），后确定 end，再一次性输出，保证首段闭合
        start_idx = _find_ramp_from_beginning(sign)
        if start_idx is None:
            start_idx = 0  # 兜底

        # 找第一次“反向跳变”
        j_opp = None
        for j, (kk, dd) in enumerate(comp):
            if (sign > 0 and dd < 0) or (sign < 0 and dd > 0):
                j_opp = j
                break

        end_idx = None
        post_idx = None
        used_tail_fallback = False

        if j_opp is not None:
            k2, _ = comp[j_opp]
            end_idx = _find_ramp_before(v_arr, t_sec, k2, ramp_window_s,
                                        ramp_slope_min_vps, ramp_std_max,
                                        sign=sign, lookback_s=look_s)
            post_idx = _find_flat_plateau_after(v_arr, t_sec, k2, plateau_window_s,
                                                flat_slope_max_vps, flat_std_max, look_s)
            if end_idx is None:
                end_idx = _fallback_end_at_tail(sign)
                used_tail_fallback = True
        else:
            end_idx = _fallback_end_at_tail(sign)
            used_tail_fallback = True

        # 保证 end 在 start 之后
        if end_idx <= start_idx:
            step = max(1, _window_size_by_seconds(t_sec, ramp_window_s))
            end_idx = min(n - 1, start_idx + step)
            used_tail_fallback = True

        # 输出首段（必闭合）；不产出 *_start_pre；不检查最小时长
        out.append({
            "etype": ("charge_start" if sign > 0 else "discharge_start"),
            "idx": int(start_idx),
            "basis": "forced_initial_by_current",
            "basis_detail": f"begin=ramp_begin({'+' if sign > 0 else '-'})|no_pre" if not forced_initial_no_pre else "forced|no_pre"
        })
        out.append({
            "etype": ("charge_end" if sign > 0 else "discharge_end"),
            "idx": int(end_idx),
            "basis": ("forced_tail_end" if used_tail_fallback else "voltage_plateau"),
            "basis_detail": ("tail_fallback|no_post" if (used_tail_fallback or post_idx is None)
                             else f"end=ramp_end({'+' if sign > 0 else '-'})")
        })
        if (post_idx is not None) and (not used_tail_fallback):
            out.append({
                "etype": ("charge_end_post" if sign > 0 else "discharge_end_post"),
                "idx": int(post_idx),
                "basis": "voltage_plateau",
                "basis_detail": "post=flat_begin"
            })

        # 后续扫描起点：若存在反向跳变，则从其后一段继续；否则已到尾部
        start_loop_i = (j_opp + 1) if (j_opp is not None) else len(comp)

    # ===== 其余段：保持原“平台→斜坡→平台 + 时长门槛” =====
    i = start_loop_i
    while i < len(comp):
        k, d = comp[i]

        if d < 0:
            pre_idx = _find_flat_plateau_before(v_arr, t_sec, k, plateau_window_s, flat_slope_max_vps, flat_std_max, look_s)
            start_idx = _find_ramp_after(v_arr, t_sec, k, ramp_window_s, ramp_slope_min_vps, ramp_std_max, sign=-1, lookahead_s=look_s)
            j = i + 1
            while j < len(comp) and comp[j][1] <= 0:
                j += 1
            if j < len(comp):
                k2, _ = comp[j]
                end_idx = _find_ramp_before(v_arr, t_sec, k2, ramp_window_s, ramp_slope_min_vps, ramp_std_max, sign=-1, lookback_s=look_s)
                post_idx = _find_flat_plateau_after(v_arr, t_sec, k2, plateau_window_s, flat_slope_max_vps, flat_std_max, look_s)
            else:
                end_idx = None; post_idx = None
            if pre_idx is None: pre_idx = max(0, k - 1)
            if start_idx is None: start_idx = min(n - 1, k + 1)
            if t_sec[start_idx] - t_sec[pre_idx] < buffer_min_s:
                start_idx = min(n - 1, start_idx + _window_size_by_seconds(t_sec, ramp_window_s))
            if (end_idx is None) or (post_idx is None):
                i += 1; continue
            if t_sec[end_idx] - t_sec[start_idx] < min_segment_duration_s:
                i = j + 1; continue
            out += [
                {"etype": "discharge_start_pre", "idx": int(pre_idx),   "basis": "voltage_plateau", "basis_detail": "pre=flat_end"},
                {"etype": "discharge_start",     "idx": int(start_idx), "basis": "voltage_plateau", "basis_detail": "start=ramp_begin(-)"},
                {"etype": "discharge_end",       "idx": int(end_idx),   "basis": "voltage_plateau", "basis_detail": "end=ramp_end(-)"},
                {"etype": "discharge_end_post",  "idx": int(post_idx),  "basis": "voltage_plateau", "basis_detail": "post=flat_begin"},
            ]
            i = j + 1 if j < len(comp) else i + 1
            continue

        elif d > 0:
            pre_idx = _find_flat_plateau_before(v_arr, t_sec, k, plateau_window_s, flat_slope_max_vps, flat_std_max, look_s)
            start_idx = _find_ramp_after(v_arr, t_sec, k, ramp_window_s, ramp_slope_min_vps, ramp_std_max, sign=+1, lookahead_s=look_s)
            j = i + 1
            while j < len(comp) and comp[j][1] >= 0:
                j += 1
            if j < len(comp):
                k2, _ = comp[j]
                end_idx = _find_ramp_before(v_arr, t_sec, k2, ramp_window_s, ramp_slope_min_vps, ramp_std_max, sign=+1, lookback_s=look_s)
                post_idx = _find_flat_plateau_after(v_arr, t_sec, k2, plateau_window_s, flat_slope_max_vps, flat_std_max, look_s)
            else:
                end_idx = None; post_idx = None
            if pre_idx is None: pre_idx = max(0, k - 1)
            if start_idx is None: start_idx = min(n - 1, k + 1)
            if t_sec[start_idx] - t_sec[pre_idx] < buffer_min_s:
                start_idx = min(n - 1, start_idx + _window_size_by_seconds(t_sec, ramp_window_s))
            if (end_idx is None) or (post_idx is None):
                i += 1; continue
            if t_sec[end_idx] - t_sec[start_idx] < min_segment_duration_s:
                i = j + 1; continue
            out += [
                {"etype": "charge_start_pre", "idx": int(pre_idx),   "basis": "voltage_plateau", "basis_detail": "pre=flat_end"},
                {"etype": "charge_start",     "idx": int(start_idx), "basis": "voltage_plateau", "basis_detail": "start=ramp_begin(+)"},
                {"etype": "charge_end",       "idx": int(end_idx),   "basis": "voltage_plateau", "basis_detail": "end=ramp_end(+)"},
                {"etype": "charge_end_post",  "idx": int(post_idx),  "basis": "voltage_plateau", "basis_detail": "post=flat_begin"},
            ]
            i = j + 1 if j < len(comp) else i + 1
            continue

        i += 1

    return out



# =============== Cells 分析 ===============
def _find_cell_columns(df: pd.DataFrame) -> List[str]:
    cols = []
    for c in df.columns:
        n = _norm_col(c)
        mV = re.fullmatch(r'v([1-9]\d{0,2})', n)  # V1..V50
        if mV:
            idx = int(mV.group(1))
            if 1 <= idx <= 200: cols.append((idx, c)); continue
        m = re.match(r'(v?cell|cellv|cellvolt|cellvoltage)\s*0*([1-9]\d?)$', n)
        if m:
            idx = int(m.group(2))
            if 1 <= idx <= 200: cols.append((idx, c)); continue
        m2 = re.match(r'cell\s*0*([1-9]\d?)', n)
        if m2:
            idx = int(m2.group(1))
            if 1 <= idx <= 200: cols.append((idx, c)); continue
    cols.sort(key=lambda x: x[0])
    return [c for _, c in cols]

def analyze_cell_folder(folder: str,
                        unit_scale: float = 0.001,
                        out_csv: Optional[str] = None,
                        time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None):
    data = _read_all_csv(folder, prefix="cellvoltagelog")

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
            t_all = pd.to_datetime(data.get("_Time"), errors="coerce")
            mask = pd.Series(True, index=data.index)
            if start_ts is not None:
                mask &= t_all >= start_ts
            if end_ts is not None:
                mask &= t_all < end_ts
            data = data.loc[mask].reset_index(drop=True)
            if data.empty:
                raise RuntimeError("指定时间窗口内无 CellVoltage 数据")


    # ★ 表头左移 1 列并打印首行（单电芯电压链）
    data = data  # header already shifted in _read_all_csv
    # removed duplicate first-row print to avoid confusion
    cell_cols = _find_cell_columns(data)
    if len(cell_cols) < 2:
        raise RuntimeError("未找到足够的电芯电压列（至少 2 列）。已兼容 V1..V50 / Cell1.. 等，请确认列名。")
    if len(cell_cols) > 50:
        cell_cols = cell_cols[:50]
    
    X = pd.to_datetime(data["_Time"])
    X = pd.to_datetime(data["_Time"])
    t_series = X
    t_sec = (t_series.astype("int64")//10**9).to_numpy()
    
    scale = float(unit_scale if unit_scale and unit_scale > 0 else 0.001)
    
    clean_cells = {}
    valid_cols: List[str] = []
    for c in cell_cols:
        s = pd.to_numeric(data[c], errors="coerce") * scale
        s_clean, _ = _clean_series(s, t_sec, None, None, 8.0, 6.0)
        clean_cells[c] = s_clean
        if np.isfinite(s_clean).any() and (np.abs(s_clean) > 1e-6).any():
            valid_cols.append(c)
    if len(valid_cols) >= 2:
        cell_cols = valid_cols
    cells_df = pd.DataFrame({c: clean_cells[c] for c in cell_cols}, index=data.index)
    
    packV = cells_df.sum(axis=1)
    data["_PackVoltage_from_cells"] = packV
    deltaV_t = cells_df.max(axis=1) - cells_df.min(axis=1)
    
    dv = packV.diff().abs().to_numpy()
    dv = dv[np.isfinite(dv)]
    med = float(np.nanmedian(dv)) if len(dv) else 0.0
    mad = float(np.nanmedian(np.abs(dv - med))) if len(dv) else 0.0
    p999 = float(np.nanpercentile(dv, 99.9)) if len(dv) else 0.0
    jump_thresh = max(1.0, 5*p999, med + 6*mad)

    # ====== NEW: detect initial phase from Aux current over first 3s ======
    forced_phase = _initial_phase_from_aux(folder, t_series.iloc[0], window_s=3.0)

    v_only = _voltage_only_events_plateau(
        packV.to_numpy(), (t_series.astype("int64")//10**9).to_numpy(), jump_thresh,
        plateau_window_s=3.0, flat_slope_max_vps=0.01, flat_std_max=5.0,
        ramp_window_s=3.0, ramp_slope_min_vps=0.02, ramp_std_max=20.0,
        buffer_min_s=1.0, min_segment_duration_s=60.0,
        min_gap_samples=2, look_s=300.0,
        forced_initial_phase=forced_phase, forced_initial_no_pre=True
    )

    # ==== NEW: 用电流段优先判定充/放，随后用电压跳变/平台精修（失败则回退电流时刻） ====
    try:
        segs_cur = _current_segments_from_aux_dir(folder, pd.to_datetime(t_series.iloc[0]), pd.to_datetime(t_series.iloc[-1]),
                                                  pos_thresh=5.0, neg_thresh=-5.0, hold_s=2.0, min_dur_s=1.0, gap_merge_s=3.0)
        if isinstance(segs_cur, list) and len(segs_cur):
            v_only_by_current = _refine_segments_with_voltage(
                packV.to_numpy(), (t_series.astype("int64")//10**9).to_numpy(), jump_thresh,
                plateau_window_s=3.0, flat_slope_max_vps=0.01, flat_std_max=5.0,
                ramp_window_s=3.0, ramp_slope_min_vps=0.02, ramp_std_max=20.0,
                look_s=300.0, segments=segs_cur
            )
            if isinstance(v_only_by_current, list) and len(v_only_by_current):
                v_only = v_only_by_current
    except Exception as _e:
        try:
            print("[current-based events@Cells] fallback to voltage-only:", repr(_e))
        except Exception:
            pass
    

    
    def build_df(evlist):
        rows = []
        for ev in evlist:
            idx = int(ev["idx"])
            rows.append({
                "event_type": ev["etype"],
                "time": pd.to_datetime(data["_Time"]).iloc[idx],
                "PackV(sum cells) (V)": float(packV.iloc[idx]) if pd.notna(packV.iloc[idx]) else np.nan,
                "basis": ev.get("basis"), "basis_detail": ev.get("basis_detail"),
                "source_file": data["_source_file"].iloc[idx],
            })
        return pd.DataFrame(rows)
    events_df_all = build_df(v_only)
    if events_df_all.empty:
        events_df_all = pd.DataFrame(
            columns=["event_type", "time", "PackV(sum cells) (V)", "basis", "basis_detail", "source_file"]
        )

    # Treat very short charge/discharge segments as power-on failures
    short_fail_threshold_s = 20.0
    failure_event_type = "power_on_failure"
    if len(events_df_all):
        ev_all = events_df_all.copy()
        ev_all["time"] = pd.to_datetime(ev_all["time"], errors="coerce")
        drop_idx = set()
        failure_rows = []
        for kind in ("charge", "discharge"):
            starts = ev_all[ev_all["event_type"] == f"{kind}_start"].sort_values("time")
            ends = ev_all[ev_all["event_type"] == f"{kind}_end"].sort_values("time")
            end_indices = list(ends.index)
            j = 0
            for start_idx in starts.index:
                start_time = ev_all.at[start_idx, "time"]
                if pd.isna(start_time):
                    continue
                while j < len(end_indices):
                    end_time_candidate = ev_all.at[end_indices[j], "time"]
                    if pd.isna(end_time_candidate) or end_time_candidate < start_time:
                        j += 1
                    else:
                        break
                if j >= len(end_indices):
                    break
                end_idx = end_indices[j]
                end_time = ev_all.at[end_idx, "time"]
                if pd.isna(end_time):
                    j += 1
                    continue
                duration = (end_time - start_time).total_seconds()
                if duration <= short_fail_threshold_s:
                    drop_idx.update({start_idx, end_idx})
                    pre_type = f"{kind}_start_pre"
                    post_type = f"{kind}_end_post"
                    pre_mask = (ev_all["event_type"] == pre_type) & (ev_all["time"] >= start_time - pd.Timedelta(seconds=60)) & (ev_all["time"] <= start_time)
                    post_mask = (ev_all["event_type"] == post_type) & (ev_all["time"] >= end_time) & (ev_all["time"] <= end_time + pd.Timedelta(seconds=60))
                    drop_idx.update(ev_all[pre_mask].index.tolist())
                    drop_idx.update(ev_all[post_mask].index.tolist())
                    failure_row = {col: np.nan for col in ev_all.columns}
                    failure_row["event_type"] = failure_event_type
                    failure_row["time"] = start_time
                    if "PackV(sum cells) (V)" in ev_all.columns:
                        failure_row["PackV(sum cells) (V)"] = ev_all.at[start_idx, "PackV(sum cells) (V)"]
                    if "basis" in ev_all.columns:
                        failure_row["basis"] = "segment_duration_too_short"
                    if "basis_detail" in ev_all.columns:
                        failure_row["basis_detail"] = f"{kind}|duration={duration:.1f}s<={short_fail_threshold_s:.0f}s"
                    if "source_file" in ev_all.columns:
                        failure_row["source_file"] = ev_all.at[start_idx, "source_file"]
                    failure_rows.append(failure_row)
                j += 1
        if drop_idx or failure_rows:
            ev_all = ev_all.drop(index=list(drop_idx), errors='ignore')
            if failure_rows:
                ev_all = pd.concat([ev_all, pd.DataFrame(failure_rows)], ignore_index=True, sort=False)
            ev_all = ev_all.sort_values("time").reset_index(drop=True)
            events_df_all = ev_all

    events_df_all = _merge_adjacent_charge_discharge_events(events_df_all, max_gap_seconds=INTERRUPT_RESUME_MAX_GAP_SECONDS)

    whitelist = {
        "charge_start",
        "charge_end",
        "charge_interrupt",
        "charge_resume",
        "discharge_start",
        "discharge_end",
        "discharge_interrupt",
        "discharge_resume",
        "power_on_failure",
    }
    events_df = events_df_all[events_df_all["event_type"].isin(whitelist)].reset_index(drop=True)
    
    # 异常电芯（不加粗，仅箭头标注）
    var_per_cell = cells_df.var(axis=0).sort_values(ascending=False)
    K = min(5, len(var_per_cell))
    top_var = list(var_per_cell.head(K).index)
    
    dev_df = cells_df.sub(cells_df.median(axis=1), axis=0).abs()
    max_dev = dev_df.max(axis=0).sort_values(ascending=False)
    top_dev = list(max_dev.head(K).index)
    
    abnormal_cells = list(dict.fromkeys(top_var + top_dev))
    
    # 事件窗口配对（四类）
    ts = t_series.values.astype('datetime64[ns]')
    def _time_to_idx(t) -> int:
        if pd.isna(t):
            return 0
        # robust parsing: allow '2025/9/2 13:16:19' etc.
        if isinstance(t, (int, float)):
            target = pd.to_datetime(t, unit='s', errors='coerce')
        else:
            ts_str = str(t).strip()
            target = pd.to_datetime(ts_str, errors='coerce', dayfirst=False)
            if pd.isna(target):
                target = pd.to_datetime(ts_str.replace('/', '-'), errors='coerce', dayfirst=False)
        if pd.isna(target):
            raise ValueError(f"无法解析时间: {t!r}")
        tns = target.to_datetime64()
        i = int(np.searchsorted(ts, tns, side='left'))
        if i >= len(ts):
            i = len(ts)-1
        return max(0, i)
    
    def _segments_from_events(evdf: pd.DataFrame, kind: str) -> List[Tuple[int,int]]:
        starts = evdf[evdf["event_type"]==f"{kind}_start"]["time"].sort_values().tolist()
        ends   = evdf[evdf["event_type"]==f"{kind}_end"]["time"].sort_values().tolist()
        segs = []; i = j = 0
        while i < len(starts) and j < len(ends):
            if starts[i] <= ends[j]:
                k0 = _time_to_idx(starts[i]); k1 = _time_to_idx(ends[j])
                if k1 > k0 + 1: segs.append((k0, k1))
                i += 1; j += 1
            else:
                j += 1
        return segs
    
    charge_segs = _segments_from_events(events_df, "charge")
    discharge_segs = _segments_from_events(events_df, "discharge")
    
    def _rank_in_segment(k0: int, k1: int) -> pd.DataFrame:
        if k1 <= k0 + 1:
            return pd.DataFrame(columns=["cell","slope_Vps","deltaV_V","slope_dev","deltaV_dev","z_score"])
        tsec = (t_series.astype("int64")//10**9).to_numpy()[k0:k1+1]
        rows = []
        for c in cell_cols:
            y = cells_df[c].iloc[k0:k1+1].to_numpy()
            s, _ = _lin_slope_std_vs_time(y, tsec)
            dv = float(y[-1]-y[0]) if np.isfinite(y[-1]) and np.isfinite(y[0]) else np.nan
            rows.append((c, s, dv, float(np.nanvar(y))))
        segdf = pd.DataFrame(rows, columns=["cell","slope_Vps","deltaV_V","var_V2"]).replace([np.inf,-np.inf], np.nan).dropna(how="all")
        if len(segdf)==0:
            return segdf.reindex(columns=["cell","slope_Vps","deltaV_V","var_V2","slope_dev","deltaV_dev","var_dev","z_score"])
        segdf["slope_dev"]  = (segdf["slope_Vps"] - segdf["slope_Vps"].median()).abs()
        segdf["deltaV_dev"] = (segdf["deltaV_V"]  - segdf["deltaV_V"].median()).abs()
        segdf["var_dev"]    = (segdf["var_V2"]     - segdf["var_V2"].median()).abs()
        def _scale(v: pd.Series) -> float:
            vv = pd.to_numeric(v, errors="coerce").replace([np.inf,-np.inf], np.nan).dropna()
            if len(vv)==0: return 1.0
            s = float(np.nanmean(np.abs(vv)))
            return s if s>1e-12 else 1.0
        segdf["z_score"] = (segdf["slope_dev"]/_scale(segdf["slope_dev"]) + segdf["deltaV_dev"]/_scale(segdf["deltaV_dev"]) + segdf["var_dev"]/_scale(segdf["var_dev"]))
        return segdf.sort_values("z_score", ascending=False)
    
    def _top_tables(segs: List[Tuple[int,int]], title: str, topn: int = 5) -> List[Tuple[str, pd.DataFrame]]:
        out = []
        for idx, (k0,k1) in enumerate(segs[:2], start=1):
            segdf = _rank_in_segment(k0,k1)
            if len(segdf):
                out.append((f"{title} 窗口#{idx}（{t_series.iloc[k0]} → {t_series.iloc[k1]}）Top{topn}", segdf.head(topn)))
                segdf_var = segdf.sort_values("var_V2", ascending=False)
                cols = [c for c in ["cell","var_V2","var_dev","z_score","slope_Vps","deltaV_V"] if c in segdf_var.columns]
                out.append((f"{title} 窗口#{idx} 方差Top{topn}", segdf_var[cols].head(topn)))
        return out
    
    charge_tables = _top_tables(charge_segs, "充电", topn=5)
    discharge_tables = _top_tables(discharge_segs, "放电", topn=5)
    
    # 极值（起点/末端）
    i0 = 0; iN = len(cells_df)-1
    start_row = cells_df.iloc[i0]; end_row = cells_df.iloc[iN]
    extremes = {
        "start_time": t_series.iloc[i0], "end_time": t_series.iloc[iN],
        "start_max_cell": start_row.idxmax(), "start_max_val": float(start_row.max()),
        "start_min_cell": start_row.idxmin(), "start_min_val": float(start_row.min()),
        "end_max_cell": end_row.idxmax(), "end_max_val": float(end_row.max()),
        "end_min_cell": end_row.idxmin(), "end_min_val": float(end_row.min()),
    }
    
    return {
        "cells_folder": os.path.abspath(folder),
        "dataset_root": os.path.abspath(os.path.join(folder, os.pardir)),
        "data": data,
        "cells_df": cells_df,
        "packV": packV,
        "deltaV_t": deltaV_t,
        "events": events_df,
        "events_all": events_df_all,
        "stats": {
            "rows": len(data),
            "files": int(data["_source_file"].nunique()),
            "cell_cols": len(cell_cols),
            "deltaV_min": float(np.nanmin(deltaV_t)) if len(deltaV_t) else float("nan"),
            "deltaV_median": float(np.nanmedian(deltaV_t)) if len(deltaV_t) else float("nan"),
            "deltaV_max": float(np.nanmax(deltaV_t)) if len(deltaV_t) else float("nan"),
            "scale_used": float(unit_scale),
        },
        "cell_cols": cell_cols,
        "abnormal_cells": abnormal_cells,
        "charge_tables": charge_tables,
        "discharge_tables": discharge_tables,
        "extremes": extremes,
    }
    
    # =============== Aux 分析（参照 v3 patched） ===============
def _guess_col(df: pd.DataFrame, candidates: List[str]) -> Optional[str]:
    norm = {c: _norm_col(c) for c in df.columns}
    def _has_data(col: str) -> bool:
        try:
            ser = pd.to_numeric(df[col], errors="coerce")
            return ser.notna().any() and np.isfinite(ser.to_numpy(dtype=float)).any()
        except Exception:
            return False
    for name in candidates:
        nn = _norm_col(name)
        for c, n in norm.items():
            if n == nn and _has_data(c):
                return c
    for name in candidates:
        nn = _norm_col(name)
        for c, n in norm.items():
            if (nn in n or n in nn) and _has_data(c):
                return c
    for name in candidates:
        nn = _norm_col(name)
        for c, n in norm.items():
            if n == nn:
                return c
    return None

def _parse_time_like_v3(df: pd.DataFrame) -> pd.Series:
    cands = ["Timestamp","Time","DateTime","Date Time","LogTime","UTC","LocalTime"]
    col = _guess_col(df, cands)
    if col is not None:
        ts = pd.to_datetime(df[col], errors="coerce")
        if ts.notna().sum() > 0:
            return ts
        vals = pd.to_numeric(df[col], errors="coerce")
        if vals.notna().sum() > 0:
            base = pd.Timestamp("1970-01-01")
            return pd.to_datetime(vals - vals.iloc[0], unit="s", origin=base)
    n = len(df)
    return pd.to_datetime(np.arange(n), unit="s", origin=pd.Timestamp("1970-01-01"))

def analyze_aux_folder_v3_style(folder: str,
                                v_min: Optional[float] = None,
                                v_max: Optional[float] = None,
                                hampel_window_s: float = 8.0,
                                hampel_n_sigma: float = 6.0,
                                jump_thresh_arg: float = float("nan"),
                                plateau_window_s: float = 3.0,
                                flat_slope_max_vps: float = 0.01,
                                flat_std_max: float = 5.0,
                                ramp_window_s: float = 3.0,
                                ramp_slope_min_vps: float = 0.02,
                                ramp_std_max: float = 20.0,
                                buffer_min_s: float = 1.0,
                                min_segment_duration_s: float = 60.0,
                                min_gap_samples: int = 2,
                                prepost_search_s: float = 300.0,
                                time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None) -> Dict[str, object]:
    """
    Aux：按你的要求最小改动版
    1) 以电流阈值±5A 识别充/放电段（允许≤3s回零抖动，段最小时长默认1s）
    2) 用“电压平台锚定”在±180s窗口内对段头/段尾做精修；失败则回退用电流时刻
    3) *_pre / *_post 若能在邻域内找到就补充，找不到不强求
    4) 其它逻辑（清洗、绘图、字段名）保持与原脚本一致
    """
    # ---------- 读取与清洗 ----------
    data = _read_all_csv(folder, prefix="auxdatalog")

    # v3风格时间轴（用于绘图/阈值判断）；data['_Time'] 已由 _read_all_csv/_ensure_time_column 统一
    X = _parse_time_like_v3(data)
    data = data.sort_values("_Time").reset_index(drop=True)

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
            t_all = pd.to_datetime(data.get("_Time"), errors="coerce")
            mask = pd.Series(True, index=data.index)
            if start_ts is not None:
                mask &= t_all >= start_ts
            if end_ts is not None:
                mask &= t_all < end_ts
            data = data.loc[mask].reset_index(drop=True)
            if data.empty:
                raise RuntimeError("指定时间窗口内无 Aux 数据")
            X = pd.to_datetime(data.get("_Time"), errors="coerce")
        else:
            X = pd.to_datetime(data.get("_Time"), errors="coerce")
    else:
        X = pd.to_datetime(data.get("_Time"), errors="coerce")

    # 列自动识别（保持原口径）
    vol_col = _guess_col(data, ["PackVoltage (V)","PackVoltage","TotalVoltage"])
    soc_col = _guess_col(data, ["SystemSOC","SOC","SystemSOC (%)","System SOC"])
    cur_col = _guess_col(data, ["ShuntCurrent (A)","PackCurrent (A)","Current","ShuntCurrent"])
    cont_col = _guess_col(data, ["HiContactor","HighContactor","MainContactor","Contactor"])
    if vol_col is None:
        raise RuntimeError("Aux：未找到 PackVoltage 列。")

    # PackVoltage 清洗（保持原口径）
    V_raw = pd.to_numeric(data[vol_col], errors="coerce")
    t_sec = (pd.to_datetime(X).astype("int64") // 10**9).to_numpy()
    V_clean, clean_meta = _clean_series(V_raw, t_sec, v_min, v_max, hampel_window_s, hampel_n_sigma)

    # 自适应跳变阈值（供平台锚定参考，不更改原口径）
    dv = pd.Series(V_clean).diff().abs().to_numpy()
    dv = dv[np.isfinite(dv)]
    med = float(np.nanmedian(dv)) if len(dv) else 0.0
    mad = float(np.nanmedian(np.abs(dv - med))) if len(dv) else 0.0
    p999 = float(np.nanpercentile(dv, 99.9)) if len(dv) else 0.0
    jump_thresh = max(1.0, 5*p999, med + 6*mad) if np.isnan(jump_thresh_arg) else float(jump_thresh_arg)

    # ---------- 原有：仅电压的“平台锚定”全局事件（用于后续精修/兜底） ----------
    v_only = _voltage_only_events_plateau(
        np.asarray(V_clean), t_sec, jump_thresh,
        plateau_window_s, flat_slope_max_vps, flat_std_max,
        ramp_window_s, ramp_slope_min_vps, ramp_std_max,
        buffer_min_s, min_segment_duration_s,
        min_gap_samples=min_gap_samples, look_s=prepost_search_s,
        forced_initial_phase=None, forced_initial_no_pre=True
    )

    # 事件表构造器（复用你原来的构造逻辑/字段）
    def build_df_from_evlist(evlist, label_map):
        rows = []
        for ev in evlist:
            idx = int(ev["idx"])
            rows.append({
                "event_type": ev["etype"],
                "phase_cn": label_map.get(ev["etype"], ev["etype"]),
                "time": pd.to_datetime(data["_Time"]).iloc[idx],
                "PackVoltage (V)": float(V_clean.iloc[idx]) if pd.notna(V_clean.iloc[idx]) else np.nan,
                "SystemSOC": (float(pd.to_numeric(data[soc_col], errors="coerce").iloc[idx]) if soc_col else np.nan),
                "Current (A)": (float(pd.to_numeric(data[cur_col], errors="coerce").iloc[idx]) if cur_col else np.nan),
                "Contactor": (data[cont_col].iloc[idx] if cont_col else ""),
                "basis": ev.get("basis"),
                "basis_detail": ev.get("basis_detail"),
                "source_file": data["_source_file"].iloc[idx],
            })
        return pd.DataFrame(rows)

    label_map = {
        "charge_start_pre": "充电开始前平台尾",
        "charge_start":     "充电开始",
        "charge_end":       "充电结束",
        "charge_end_post":  "充电结束后平台首",
        "charge_interrupt": "充电中断",
        "charge_resume": "充电继续",
        "discharge_start_pre": "放电开始前平台尾",
        "discharge_start":     "放电开始",
        "discharge_end":       "放电结束",
        "discharge_end_post":  "放电结束后平台首",
        "discharge_interrupt": "放电中断",
        "discharge_resume": "放电继续",
        "power_on_failure": "上电失败",
    }
    events_v_df = build_df_from_evlist(v_only, label_map) if len(v_only) else pd.DataFrame()

    # ---------- 新增：按电流±5A 判段 + 就近用电压事件精修 ----------
    # 若无电流列，则回退直接使用“电压平台锚定”的结果
    if cur_col is None:
        events_df = events_v_df.copy()
    else:
        I = pd.to_numeric(data[cur_col], errors="coerce")
        T = pd.to_datetime(X)  # 用 v3 时间轴判断阈值更稳
        tnum = T.astype("int64").to_numpy()

        def _secs_between(i0: int, i1: int) -> float:
            if i0 < 0 or i1 < 0 or i0 >= len(T) or i1 >= len(T):
                return 0.0
            return float((T.iloc[i1] - T.iloc[i0]).total_seconds())

        # 简易桥接函数：允许 True 段中掺杂 <= bridge_s 的 False
        def _segments_from_mask(mask: np.ndarray, bridge_s: float = 3.0, min_len_s: float = 1.0) -> list[tuple[int,int]]:
            segs = []
            n = len(mask)
            i = 0
            while i < n:
                # 找段起点
                while i < n and not bool(mask[i]):
                    i += 1
                if i >= n:
                    break
                start = i
                last_true = i
                j = i + 1
                while j < n:
                    if bool(mask[j]):
                        last_true = j
                        j += 1
                        continue
                    # False-run
                    k = j
                    while k < n and not bool(mask[k]):
                        k += 1
                    # False 持续时长
                    gap_s = float((T.iloc[min(k, n-1)] - T.iloc[j]).total_seconds()) if k < n else float((T.iloc[-1] - T.iloc[j]).total_seconds())
                    if gap_s <= bridge_s:
                        # 小空洞并入
                        j = k
                        continue
                    # 空洞过大：段结束于 last_true
                    break
                end = last_true
                if _secs_between(start, end) >= min_len_s:
                    segs.append((start, end))
                i = max(end + 1, j)
            return segs

        # 电流阈值判段
        thr = 5.0
        mask_charge = (I > +thr).to_numpy(dtype=bool)
        mask_dis    = (I < -thr).to_numpy(dtype=bool)
        seg_charge = _segments_from_mask(mask_charge, bridge_s=3.0, min_len_s=1.0)
        seg_dis    = _segments_from_mask(mask_dis,    bridge_s=3.0, min_len_s=1.0)

        # 就近电压事件精修（±180s）：返回“对齐到 data 行”的 idx
        def _nearest_event_idx(ev_df: pd.DataFrame, etype: str, t_guess: pd.Timestamp, tol_s: float = 180.0) -> Optional[int]:
            if ev_df is None or ev_df.empty:
                return None
            sub = ev_df[ev_df["event_type"] == etype]
            if sub.empty:
                return None
            sub = sub.copy()
            sub["time"] = pd.to_datetime(sub["time"], errors="coerce")
            sub["_dt"] = (sub["time"] - pd.to_datetime(t_guess)).abs().dt.total_seconds()
            r = sub.sort_values("_dt").iloc[0]
            if float(r["_dt"]) <= float(tol_s):
                # 返回最邻近时刻在 data 中的行号
                tgt = pd.to_datetime(r["time"])
                try:
                    idx = int((pd.to_datetime(data["_Time"]) - tgt).abs().argmin())
                except Exception:
                    idx = int((T - tgt).abs().argmin())
                return int(idx)
            return None

        # 把一段（start_idx, end_idx）转成事件（start/end + 可选 pre/post）
        def _emit_for_segment(kind: str, i0: int, i1: int) -> list[dict]:
            out = []
            t0 = T.iloc[i0]; t1 = T.iloc[i1]
            # 先以电流时刻为基准
            idx_start = i0
            idx_end   = i1
            # 再尝试用电压事件精修
            et_s  = "charge_start" if kind == "charge" else "discharge_start"
            et_e  = "charge_end"   if kind == "charge" else "discharge_end"
            et_sp = "charge_start_pre" if kind == "charge" else "discharge_start_pre"
            et_ep = "charge_end_post"  if kind == "charge" else "discharge_end_post"
            i_ref_s = _nearest_event_idx(events_v_df, et_s, t0, tol_s=180.0)
            i_ref_e = _nearest_event_idx(events_v_df, et_e, t1, tol_s=180.0)
            used_ref_s = False; used_ref_e = False
            if i_ref_s is not None:
                idx_start = int(i_ref_s); used_ref_s = True
            if i_ref_e is not None:
                idx_end   = int(i_ref_e); used_ref_e = True
            # 产出 start / end
            out.append({
                "etype": et_s, "idx": int(idx_start),
                "basis": "current_threshold_refined" if used_ref_s else "current_threshold",
                "basis_detail": (">+5A" if kind=="charge" else "<-5A") + ("|refined_by_voltage" if used_ref_s else "")
            })
            out.append({
                "etype": et_e, "idx": int(idx_end),
                "basis": "current_threshold_refined" if used_ref_e else "current_threshold",
                "basis_detail": (">+5A" if kind=="charge" else "<-5A") + ("|refined_by_voltage" if used_ref_e else "")
            })
            # 尝试补充 *_pre / *_post（仅当附近找到）
            i_pre = _nearest_event_idx(events_v_df, et_sp, T.iloc[idx_start], tol_s=180.0)
            if i_pre is not None:
                out.append({"etype": et_sp, "idx": int(i_pre), "basis": "voltage_plateau", "basis_detail": "pre=flat_end"})
            i_post = _nearest_event_idx(events_v_df, et_ep, T.iloc[idx_end], tol_s=180.0)
            if i_post is not None:
                out.append({"etype": et_ep, "idx": int(i_post), "basis": "voltage_plateau", "basis_detail": "post=flat_begin"})
            return out

        # 汇总所有段为事件列表
        evlist_cur: list[dict] = []
        for s, e in seg_charge:
            evlist_cur += _emit_for_segment("charge", s, e)
        for s, e in seg_dis:
            evlist_cur += _emit_for_segment("discharge", s, e)
        # 按 idx 排序，去重（相同时刻相同类型只保留一个）
        if evlist_cur:
            evlist_cur = sorted(evlist_cur, key=lambda r: (int(r["idx"]), str(r["etype"])))
            dedup = []
            seen = set()
            for r in evlist_cur:
                key = (int(r["idx"]), str(r["etype"]))
                if key in seen:
                    continue
                seen.add(key); dedup.append(r)
            evlist_cur = dedup

        # 最终 Aux 事件：以“电流判段+电压精修”为主
        events_df = build_df_from_evlist(evlist_cur, label_map)

        short_fail_threshold_s = max(20.0, float(min_segment_duration_s))
        failure_event_type = "power_on_failure"


    if isinstance(events_df, pd.DataFrame) and len(events_df):
        ev_aux = events_df.copy()
        ev_aux["time"] = pd.to_datetime(ev_aux["time"], errors="coerce")
        drop_idx = set()
        failure_rows = []
        for kind in ("charge", "discharge"):
            starts = ev_aux[ev_aux["event_type"] == f"{kind}_start"].sort_values("time")
            ends = ev_aux[ev_aux["event_type"] == f"{kind}_end"].sort_values("time")
            end_indices = list(ends.index)
            j = 0
            for start_idx in starts.index:
                start_time = ev_aux.at[start_idx, "time"]
                if pd.isna(start_time):
                    continue
                while j < len(end_indices):
                    end_time_candidate = ev_aux.at[end_indices[j], "time"]
                    if pd.isna(end_time_candidate) or end_time_candidate < start_time:
                        j += 1
                    else:
                        break
                if j >= len(end_indices):
                    break
                end_idx = end_indices[j]
                end_time = ev_aux.at[end_idx, "time"]
                if pd.isna(end_time):
                    j += 1
                    continue
                duration = (end_time - start_time).total_seconds()
                if duration <= short_fail_threshold_s:
                    drop_idx.update({start_idx, end_idx})
                    pre_type = f"{kind}_start_pre"
                    post_type = f"{kind}_end_post"
                    if pre_type in ev_aux["event_type"].values:
                        pre_mask = (ev_aux["event_type"] == pre_type) & (ev_aux["time"] >= start_time - pd.Timedelta(seconds=60)) & (ev_aux["time"] <= start_time)
                        drop_idx.update(ev_aux[pre_mask].index.tolist())
                    if post_type in ev_aux["event_type"].values:
                        post_mask = (ev_aux["event_type"] == post_type) & (ev_aux["time"] >= end_time) & (ev_aux["time"] <= end_time + pd.Timedelta(seconds=60))
                        drop_idx.update(ev_aux[post_mask].index.tolist())
                    failure_row = {col: np.nan for col in ev_aux.columns}
                    failure_row["event_type"] = failure_event_type
                    failure_row["time"] = start_time
                    if "PackVoltage (V)" in ev_aux.columns:
                        failure_row["PackVoltage (V)"] = ev_aux.at[start_idx, "PackVoltage (V)"]
                    if "PackV(sum cells) (V)" in ev_aux.columns:
                        failure_row["PackV(sum cells) (V)"] = ev_aux.at[start_idx, "PackV(sum cells) (V)"]
                    if "Current (A)" in ev_aux.columns:
                        failure_row["Current (A)"] = ev_aux.at[start_idx, "Current (A)"]
                    if "basis" in ev_aux.columns:
                        failure_row["basis"] = "segment_duration_too_short"
                    if "basis_detail" in ev_aux.columns:
                        failure_row["basis_detail"] = f"{kind}|duration={duration:.1f}s<={short_fail_threshold_s:.0f}s"
                    if "source_file" in ev_aux.columns:
                        failure_row["source_file"] = ev_aux.at[start_idx, "source_file"]
                    failure_rows.append(failure_row)
                j += 1
        if drop_idx or failure_rows:
            ev_aux = ev_aux.drop(index=list(drop_idx), errors="ignore")
            if failure_rows:
                ev_aux = pd.concat([ev_aux, pd.DataFrame(failure_rows)], ignore_index=True, sort=False)
            ev_aux = ev_aux.sort_values("time").reset_index(drop=True)
            events_df = ev_aux

        # 若电流法意外为空，则回退用电压平台锚定的结果
    if events_df is None or events_df.empty:
        events_df = events_v_df.copy()

    events_df = _merge_adjacent_charge_discharge_events(events_df, max_gap_seconds=INTERRUPT_RESUME_MAX_GAP_SECONDS)
    X_series = pd.to_datetime(X)
    if not isinstance(X_series, pd.Series):
        X_series = pd.Series(X_series)
    data_start_aux = X_series.min() if len(X_series) else None
    data_end_aux = X_series.max() if len(X_series) else None
    segments_aux = compute_time_warp_segments(
        events_df if isinstance(events_df, pd.DataFrame) else None,
        data_start=data_start_aux,
        data_end=data_end_aux,
    )
    X_display = apply_time_warp(X_series, segments_aux)

    # ---------- 绘图（保持原样，仅用四类事件） ----------
    import matplotlib.pyplot as plt
    from io import BytesIO
    _setup_font()
    buf = BytesIO()
    plt.figure(figsize=(14, 6), dpi=160)
    plt.plot(X_display, V_clean.to_numpy(), linewidth=1.2)
    ax_aux = plt.gca()
    ax_aux.set_ylabel("PackVoltage (V)")
    ax_aux.set_title("PackVoltage (V) over Time")

    whitelist = {
        "charge_start",
        "charge_end",
        "charge_interrupt",
        "charge_resume",
        "discharge_start",
        "discharge_end",
        "discharge_interrupt",
        "discharge_resume",
        "power_on_failure",
    }
    ev_plot = pd.DataFrame()
    if isinstance(events_df, pd.DataFrame) and "event_type" in events_df.columns and "time" in events_df.columns:
        ev_plot = events_df[events_df["event_type"].isin(whitelist)].reset_index(drop=True)
    if len(ev_plot):
        times_raw = pd.to_datetime(ev_plot["time"], errors="coerce")
        ev_plot = ev_plot.assign(time_display=apply_time_warp(times_raw, segments_aux))
        times_disp = ev_plot["time_display"].tolist()
        times_real = ev_plot["time"].tolist()
        etypes = ev_plot["event_type"].astype(str).tolist()
        levels = []
        prev_t = None
        total_s = max(1, int((X_display.iloc[-1] - X_display.iloc[0]).total_seconds()))
        min_gap_sec = max(5, int(total_s*0.01))
        level_cycle = [-3, -2, -1, 0, +1, +2, +3]
        li = 0
        y_min = float(np.nanmin(V_clean)); y_max = float(np.nanmax(V_clean))
        yrange = max(1e-6, y_max - y_min)
        label_map_core = {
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
        for t in times_disp:
            if prev_t is not None and (t - prev_t).total_seconds() < min_gap_sec:
                li = (li + 1) % len(level_cycle)
            else:
                li = 0
            levels.append(level_cycle[li]); prev_t = t
        for t_disp, t_real, et, lev in zip(times_disp, times_real, etypes, levels):
            plt.axvline(pd.to_datetime(t_disp), linestyle="--", linewidth=1.0)
            va = "bottom" if lev >= 0 else "top"
            y_text = y_max + 0.08*yrange*lev
            ha = "right" if (lev % 2 == 0) else "left"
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
            plt.text(pd.to_datetime(t_disp), y_text, txt, rotation=90, va=va, ha=ha, fontsize=9)

    annotate_compressed_regions(ax_aux, segments_aux)
    setup_warped_time_axis(ax_aux, segments_aux)

    plt.tight_layout(); plt.savefig(buf, format="png"); buf.seek(0)
    img_b64 = base64.b64encode(buf.read()).decode("ascii")

    # ---------- 元信息 ----------
    meta = {
        "aux_folder": os.path.abspath(folder),
        "rows": len(data),
        "files": int(data["_source_file"].nunique()),
        "voltage_col": vol_col, "soc_col": soc_col, "current_col": cur_col, "contactor_col": cont_col,
        "jump_thresh": jump_thresh,
        "clean_meta": clean_meta,
    }

    return {
        "aux_data": data,
        "aux_events": events_df,
        "aux_img_b64": img_b64,
        "aux_meta": meta,
        "aux_folder": os.path.abspath(folder),
        "dataset_root": os.path.abspath(os.path.join(folder, os.pardir)),
    }


# =============== 绘图/报告：Cells ===============
def _auto_report_name(data: pd.DataFrame) -> str:
    ts0 = pd.to_datetime(data["_Time"]).min()    
    name = f"{ts0.year}.{ts0.month}.{ts0.day} _{ts0.hour}-{ts0.minute:02d}_test.html"
    return re.sub(r'[<>:"/\|?*]', '-', name)

def _df_to_html(df: pd.DataFrame) -> str:
    if df is None or len(df)==0: return "<p><em>无数据。</em></p>"
    return df.to_html(index=False, border=0)

def _section_tables_html(name_and_dfs: List[Tuple[str, pd.DataFrame]]) -> str:
    parts = []
    for title, df in name_and_dfs:
        parts.append(f"<div class='card'><h3>{title}</h3>{_df_to_html(df)}</div>")
    return "\n".join(parts) if parts else "<p><em>无数据。</em></p>"

def _plot_cells_and_events(data: pd.DataFrame, cells_df: pd.DataFrame, cell_cols: List[str],
                           events_df: pd.DataFrame, abnormal_cells: List[str],
                           extremes: Dict[str, object],
                           first_only: bool=False,
                           annotate_abnormal: bool=False) -> str:
    X_raw = pd.to_datetime(data["_Time"])
    data_start_cells = X_raw.min() if len(X_raw) else None
    data_end_cells = X_raw.max() if len(X_raw) else None
    segments = compute_time_warp_segments(
        events_df if isinstance(events_df, pd.DataFrame) else None,
        data_start=data_start_cells,
        data_end=data_end_cells,
    )
    X_plot = apply_time_warp(X_raw, segments)

    def _warp_time(ts: object) -> pd.Timestamp:
        if ts is None:
            return pd.NaT
        try:
            return apply_time_warp(pd.Series([pd.to_datetime(ts)]), segments).iloc[0]
        except Exception:
            return pd.NaT
    import matplotlib.pyplot as plt
    
    from io import BytesIO
    _setup_font()

    buf = BytesIO()
    plt.figure(figsize=(14, 6), dpi=160)

    if first_only:
        c0 = cell_cols[0]
        plt.plot(X_plot, cells_df[c0].to_numpy(), linewidth=1.2)
        title = f"首电芯 {c0} 电压随时间"
        if annotate_abnormal and c0 in abnormal_cells:
            x = X_plot.iloc[-1]
            y = float(cells_df[c0].iloc[-1])
            plt.annotate(f"{c0} (异常)", xy=(x, y),
                         xytext=(x, y + 0.02),
                         arrowprops=dict(arrowstyle="->", lw=1.0))
    else:
        for c in cell_cols:
            plt.plot(X_plot, cells_df[c].to_numpy(), linewidth=0.9, alpha=0.7)
        title = "50 电芯电压叠加图（统一线宽，无加粗）"
        # 仅用箭头标注异常电芯，不加粗（可关闭）
        if annotate_abnormal:
            for i, c in enumerate(abnormal_cells):
                xv = X_plot.iloc[-1]
                yv = float(cells_df[c].iloc[-1])
                y_off = 0.02 * ((i % 3) - 1)  # -0.02, 0, +0.02
                x_off_idx = int(max(0, min(len(data)-1, round(len(data)*0.85))))
                x_off = X_plot.iloc[x_off_idx]
                plt.annotate(f"{c} (异常)", xy=(xv, yv),
                             xytext=(x_off, yv + y_off),
                             arrowprops=dict(arrowstyle="->", lw=1.0))

    # 起点/末端极值（更大偏移）
    try:
        t0 = extremes["start_time"]; tN = extremes["end_time"]
        total_s = max(1, int((X_plot.iloc[-1] - X_plot.iloc[0]).total_seconds()))
        hshift = max(1, int(total_s * 0.15))
        ys = [
            ("开始最高", t0, extremes["start_max_cell"], extremes["start_max_val"], +0.06, +hshift),
            ("开始最低", t0, extremes["start_min_cell"], extremes["start_min_val"], -0.06, +hshift),
            ("末端最高", tN, extremes["end_max_cell"],   extremes["end_max_val"],   +0.08, -hshift),
            ("末端最低", tN, extremes["end_min_cell"],   extremes["end_min_val"],   -0.08, -hshift),
        ]
        for name, tx, cell, val, yoff, xhs in ys:
            tx_disp = _warp_time(tx)
            if pd.isna(tx_disp):
                continue
            xt = tx_disp + pd.Timedelta(seconds=xhs)
            plt.annotate(f"{cell}（{name}）", xy=(tx_disp, val),
                         xytext=(xt, val + yoff),
                         arrowprops=dict(arrowstyle="->", lw=1.0))
    except Exception as e:
        print("Extremes annotate failed:", e)

    # 仅四类事件
    if isinstance(events_df, pd.DataFrame) and len(events_df):
        ev_times = pd.to_datetime(events_df["time"], errors="coerce")
        ev_valid = events_df.copy()
        ev_valid["time"] = ev_times
        ev_valid = ev_valid.dropna(subset=["time"])
        if len(ev_valid):
            ev_valid["time_display"] = apply_time_warp(ev_valid["time"], segments)
        else:
            ev_valid = pd.DataFrame(columns=list(events_df.columns) + ["time_display"])
        times_disp = ev_valid["time_display"].tolist()
        times_real = ev_valid["time"].tolist()
        etypes = ev_valid["event_type"].astype(str).tolist()
        levels = []
        prev_disp: Optional[pd.Timestamp] = None
        total_s = max(1, int((X_plot.iloc[-1] - X_plot.iloc[0]).total_seconds()))
        min_gap_sec = max(5, int(total_s * 0.01))
        level_cycle = [-3, -2, -1, 0, +1, +2, +3]
        li = 0
        for t_disp in times_disp:
            if prev_disp is not None and (t_disp - prev_disp).total_seconds() < min_gap_sec:
                li = (li + 1) % len(level_cycle)
            else:
                li = 0
            levels.append(level_cycle[li])
            prev_disp = t_disp
        y_min = float(np.nanmin(cells_df.to_numpy()))
        y_max = float(np.nanmax(cells_df.to_numpy()))
        yrange = max(1e-6, y_max - y_min)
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
        for t_disp, t_real, et, lev in zip(times_disp, times_real, etypes, levels):
            plt.axvline(pd.to_datetime(t_disp), linestyle="--", linewidth=1.0)
            va = "bottom" if lev >= 0 else "top"
            y_text = y_max + 0.08*yrange*lev
            ha = "right" if (lev % 2 == 0) else "left"
            txt = label_map.get(et, et).replace("_"," ")
            time_str = ''
            try:
                t_real_fmt = pd.to_datetime(t_real)
                if pd.notna(t_real_fmt):
                    time_str = t_real_fmt.strftime('%H:%M')
            except Exception:
                time_str = ''
            if time_str:
                txt = f"{txt}\n{time_str}"
            plt.text(pd.to_datetime(t_disp), y_text, txt, rotation=90, va=va, ha=ha, fontsize=9)

    # 标注：充电结束最大电压电芯、放电结束最低电压电芯（并高亮其曲线）
    try:
        if isinstance(events_df, pd.DataFrame) and len(events_df):
            ev = events_df.copy()
            ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
            def _nearest_idx(ts):
                try:
                    return int((X_raw - ts).abs().argmin())
                except Exception:
                    return None
            # charge_end peak
            sub_c = ev[ev['event_type']=='charge_end']
            if not sub_c.empty:
                t = pd.to_datetime(sub_c.sort_values('time').iloc[-1]['time'])
                idx = _nearest_idx(t)
                if idx is not None:
                    row = pd.to_numeric(cells_df.iloc[int(idx)], errors='coerce')
                    cmax = str(row.idxmax())
                    vmax = float(row.max())
                    plt.plot(X_plot, cells_df[cmax].to_numpy(), linewidth=1.6, alpha=0.95, color='#d62728', zorder=5)
                    xt = X_plot.iloc[int(max(0, min(len(X_plot)-1, int(0.75*len(X_plot)))))]
                    yt = float(cells_df[cmax].iloc[int(idx)])
                    t_disp = _warp_time(t)
                    plt.annotate(f"{cmax} 充电结束 {vmax:.3f}V", xy=(t_disp, yt), xytext=(xt, yt+0.02),
                                 arrowprops=dict(arrowstyle='->', lw=1.2), fontsize=9,
                                 bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85))
            # discharge_end valley
            sub_d = ev[ev['event_type']=='discharge_end']
            if not sub_d.empty:
                t2 = pd.to_datetime(sub_d.sort_values('time').iloc[-1]['time'])
                idx2 = _nearest_idx(t2)
                if idx2 is not None:
                    row2 = pd.to_numeric(cells_df.iloc[int(idx2)], errors='coerce')
                    cmin = str(row2.idxmin())
                    vmin = float(row2.min())
                    plt.plot(X_plot, cells_df[cmin].to_numpy(), linewidth=1.6, alpha=0.95, color='#1f77b4', zorder=5)
                    xt2 = X_plot.iloc[int(max(0, min(len(X_plot)-1, int(0.85*len(X_plot)))))]
                    yt2 = float(cells_df[cmin].iloc[int(idx2)])
                    t2_disp = _warp_time(t2)
                    plt.annotate(f"{cmin} 放电结束 {vmin:.3f}V", xy=(t2_disp, yt2), xytext=(xt2, yt2-0.02),
                                 arrowprops=dict(arrowstyle='->', lw=1.2), fontsize=9,
                                 bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85))

            # annotate remaining charge_end occurrences (excluding the last already annotated)
            sub_c2 = ev[ev['event_type']=='charge_end'].sort_values('time')
            if len(sub_c2) > 1:
                for _, r in sub_c2.iloc[:-1].iterrows():
                    t = pd.to_datetime(r['time'])
                    idx = _nearest_idx(t)
                    if idx is None:
                        continue
                    row = pd.to_numeric(cells_df.iloc[int(idx)], errors='coerce')
                    if row.isna().all():
                        continue
                    cmax = str(row.idxmax()); vmax = float(row.max())
                    plt.plot(X_plot, cells_df[cmax].to_numpy(), linewidth=1.2, alpha=0.9, color='#d62728', zorder=6)
                    yt = float(cells_df[cmax].iloc[int(idx)])
                    t_disp = _warp_time(t)
                    plt.annotate(f"{cmax} 充电结束 {vmax:.3f}V", xy=(t_disp, yt), xytext=(12, 10), textcoords='offset points',
                                 arrowprops=dict(arrowstyle='->', lw=1.0), fontsize=9,
                                 bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85))

            # annotate remaining discharge_end occurrences (excluding the last already annotated)
            sub_d2 = ev[ev['event_type']=='discharge_end'].sort_values('time')
            if len(sub_d2) > 1:
                for _, r in sub_d2.iloc[:-1].iterrows():
                    t2 = pd.to_datetime(r['time'])
                    idx2 = _nearest_idx(t2)
                    if idx2 is None:
                        continue
                    row2 = pd.to_numeric(cells_df.iloc[int(idx2)], errors='coerce')
                    if row2.isna().all():
                        continue
                    cmin = str(row2.idxmin()); vmin = float(row2.min())
                    plt.plot(X_plot, cells_df[cmin].to_numpy(), linewidth=1.2, alpha=0.9, color='#1f77b4', zorder=6)
                    yt2 = float(cells_df[cmin].iloc[int(idx2)])
                    t2_disp = _warp_time(t2)
                    plt.annotate(f"{cmin} 放电结束 {vmin:.3f}V", xy=(t2_disp, yt2), xytext=(12, -12), textcoords='offset points',
                                 arrowprops=dict(arrowstyle='->', lw=1.0), fontsize=9,
                                 bbox=dict(boxstyle='round,pad=0.2', fc='white', ec='0.6', alpha=0.85))
    except Exception:
        pass

    ax = plt.gca()
    annotate_compressed_regions(ax, segments)
    setup_warped_time_axis(ax, segments)
    ax.set_ylabel("Cell Voltage (V)")
    ax.set_title(title)
    from io import BytesIO
    buf = BytesIO(); plt.tight_layout(); plt.savefig(buf, format="png"); buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")

def _plot_deltaV(data: pd.DataFrame, deltaV_t: pd.Series, events_df: Optional[pd.DataFrame] = None) -> str:
    X_raw = pd.to_datetime(data["_Time"])
    data_start_delta = X_raw.min() if len(X_raw) else None
    data_end_delta = X_raw.max() if len(X_raw) else None
    segments = compute_time_warp_segments(
        events_df if isinstance(events_df, pd.DataFrame) else None,
        data_start=data_start_delta,
        data_end=data_end_delta,
    )
    X_plot = apply_time_warp(X_raw, segments)
    import matplotlib.pyplot as plt

    from io import BytesIO
    _setup_font()
    buf = BytesIO()
    plt.figure(figsize=(14, 6), dpi=160)
    plt.plot(X_plot, deltaV_t.to_numpy(), linewidth=1.2)
    ax_dv = plt.gca()
    ax_dv.set_title("?V(t) = max(cell) - min(cell)")
    ax_dv.set_ylabel("?V (V)")

    if isinstance(events_df, pd.DataFrame) and len(events_df):
        ev_plot = _filter_non_platform_events(events_df)
        if not ev_plot.empty:
            ev_plot["time"] = pd.to_datetime(ev_plot["time"], errors="coerce")
            ev_plot = ev_plot.dropna(subset=["time"])
            if len(ev_plot):
                ev_plot = ev_plot.sort_values("time")
                ev_plot["time_display"] = apply_time_warp(ev_plot["time"], segments)
                times_disp = ev_plot["time_display"].tolist()
                times_real = ev_plot["time"].tolist()
                etypes = ev_plot["event_type"].astype(str).tolist()
                level_cycle = [-2, -1, 0, 1, 2]
                levels: List[int] = []
                prev_t: Optional[pd.Timestamp] = None
                total_span = float((times[-1] - times[0]).total_seconds()) if len(times) > 1 else 0.0
                min_gap_sec = max(5, int(total_span * 0.01)) if total_span > 0 else 5
                li = 0
                for t in times_disp:
                    if prev_t is not None and (t - prev_t).total_seconds() < min_gap_sec:
                        li = (li + 1) % len(level_cycle)
                    else:
                        li = 0
                    prev_t = t
                    levels.append(level_cycle[li])
                y_arr = deltaV_t.to_numpy()
                y_arr = y_arr[np.isfinite(y_arr)]
                y_min = float(np.nanmin(y_arr)) if len(y_arr) else 0.0
                y_max = float(np.nanmax(y_arr)) if len(y_arr) else 0.0
                yrange = max(1e-6, y_max - y_min)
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
                for t_disp, t_real, et, lev in zip(times_disp, times_real, etypes, levels):
                    plt.axvline(t_disp, linestyle="--", linewidth=1.0, color="#666666", alpha=0.9)
                    va = "bottom" if lev >= 0 else "top"
                    ha = "right" if (lev % 2 == 0) else "left"
                    y_text = y_max + 0.08 * yrange * lev if yrange > 0 else y_max + 0.02 * (lev if lev != 0 else 1)
                    label = label_map.get(et)
                    if label is None:
                        label = et.replace("_", " ")
                    time_str = ''
                    try:
                        t_real_fmt = pd.to_datetime(t_real)
                        if pd.notna(t_real_fmt):
                            time_str = t_real_fmt.strftime('%H:%M')
                    except Exception:
                        time_str = ''
                    if time_str:
                        label = f"{label}\n{time_str}"
                    plt.text(t_disp, y_text, label, rotation=90, va=va, ha=ha, fontsize=9)

    annotate_compressed_regions(ax_dv, segments)
    setup_warped_time_axis(ax_dv, segments)
    plt.tight_layout(); plt.savefig(buf, format="png"); buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")
def _make_html(report_path: str,
               img_cells_b64: str,
               img_deltaV_b64: str,
               events_df: pd.DataFrame,
               stats: dict,
               charge_tables: List[Tuple[str, pd.DataFrame]],
               discharge_tables: List[Tuple[str, pd.DataFrame]],
               extremes: Dict[str, object],
               aux_img_b64: Optional[str],
               aux_events: Optional[pd.DataFrame],
               aux_meta: Optional[dict],
               title: str,
               seg_df_for_summary: Optional[pd.DataFrame] = None,
               dataset_root: Optional[str] = None,
               cell_dev_baseline: str = "median",
               img_cell_dev_b64: str = "",
               img_cell_dev_extremes_b64: str = "",
               img_cell_voltage_extremes_b64: str = "",
               img_cell_dev_abs_extremes_b64: str = "",
               aux_res: Optional[dict] = None):
    def tbl(df):
        if df is None or len(df)==0: return "<p><em>无数据。</em></p>"
        return df.to_html(index=False, border=0)
    
    def _fmt_td(td: pd.Timedelta) -> str:
        """人类可读的时长描述，例如“1小时2分钟”。”"""
        secs = int(getattr(td, 'total_seconds', lambda: 0)())
        h, rem = divmod(secs, 3600)
        m, s = divmod(rem, 60)
        parts = []
        if h: parts.append(f"{h}小时")
        if m: parts.append(f"{m}分钟")
        if s or not parts: parts.append(f"{s}秒")
        return "".join(parts)

    def _build_summary(evdf: pd.DataFrame,

                       aux_ev: Optional[pd.DataFrame],

                       seg_df: Optional[pd.DataFrame],

                       rack_meta: Optional[Dict[str, float]] = None) -> str:

        """基于事件与循环信息生成中文测试流程摘要，并附加机架能量信息。"""

        no_event_msg = "未检测到充放电事件。"



        def _render_rack_meta(meta: Optional[Dict[str, float]]) -> str:

            if not meta:

                return ""

            cell_count = meta.get("cell_count")

            per_cell = meta.get("per_cell_kwh")

            total_discharge = meta.get("total_discharge_kwh")

            expected_charge = meta.get("expected_charge_kwh")

            efficiency = meta.get("efficiency")

            try:

                cell_count_int = int(cell_count)

            except (TypeError, ValueError):

                cell_count_int = 0

            if cell_count_int <= 0:

                return ""



            def _fmt_energy(val: Optional[float]) -> Optional[str]:

                try:

                    val_f = float(val)

                except (TypeError, ValueError):

                    return None

                if not np.isfinite(val_f):

                    return None

                text_val = f"{val_f:.1f}".rstrip("0").rstrip(".")

                return text_val or "0"



            per_cell_txt = _fmt_energy(per_cell)

            total_txt = _fmt_energy(total_discharge)

            charge_txt = _fmt_energy(expected_charge)

            if per_cell_txt is None or total_txt is None or charge_txt is None:

                return ""



            eff_phrase = ""

            if efficiency not in (None, 0):

                try:

                    eff_phrase = f"{float(efficiency) * 100:.0f}%效率"

                except (TypeError, ValueError):

                    eff_phrase = ""

            if not eff_phrase:

                eff_phrase = "88%效率"



            return (

                f"机架包含{cell_count_int}个电芯，每个电芯预计{per_cell_txt} kWh放电；"

                f"机架预计放电能量约{total_txt} kWh；按{eff_phrase}预计充电能量约{charge_txt} kWh。"

            )



        base_line = no_event_msg

        if evdf is not None and len(evdf):

            key_types = {"charge_start", "charge_end", "charge_interrupt", "charge_resume",

                         "discharge_start", "discharge_end", "discharge_interrupt", "discharge_resume",

                         "power_on_failure"}

            evdf = evdf[evdf["event_type"].astype(str).isin(key_types)].sort_values("time")

            if len(evdf) == 0:

                base_line = no_event_msg

            else:

                power_lookup: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}

                current_lookup: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}

                seg_power_lookup: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}

                seg_current_lookup: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}

                phase_power_lookup: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}

                phase_current_lookup: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}

                if isinstance(seg_df, pd.DataFrame) and len(seg_df):

                    seg = seg_df.copy()

                    if "start" in seg.columns:

                        seg["start"] = pd.to_datetime(seg["start"], errors="coerce")

                    else:

                        seg["start"] = pd.NaT

                    if "end" in seg.columns:

                        seg["end"] = pd.to_datetime(seg["end"], errors="coerce")

                    else:

                        seg["end"] = pd.NaT

                    if "type" not in seg.columns:

                        seg["type"] = ""

                    seg["duration_s"] = pd.to_numeric(seg.get("duration_s"), errors="coerce")

                    seg["energy_Wh"] = pd.to_numeric(seg.get("energy_Wh"), errors="coerce")

                    seg["avg_I_A"] = pd.to_numeric(seg.get("avg_I_A"), errors="coerce")

                    seg["avg_V_V"] = pd.to_numeric(seg.get("avg_V_V"), errors="coerce")



                    def _to_float(val) -> float:

                        try:

                            return float(val)

                        except Exception:

                            return float("nan")



                    for _, r in seg.iterrows():

                        etype = str(r.get("type", "")).strip().lower()

                        if etype not in ("charge", "discharge"):

                            continue

                        ts = pd.to_datetime(r.get("start"), errors="coerce")

                        te = pd.to_datetime(r.get("end"), errors="coerce")

                        if pd.isna(ts):

                            continue

                        duration_s = _to_float(r.get("duration_s"))

                        energy_Wh = _to_float(r.get("energy_Wh"))

                        avg_I = _to_float(r.get("avg_I_A"))

                        avg_V = _to_float(r.get("avg_V_V"))

                        power_kw = float("nan")

                        if np.isfinite(energy_Wh) and np.isfinite(duration_s) and duration_s > 0:

                            hours = duration_s / 3600.0

                            if hours > 0:

                                power_kw = abs(energy_Wh) / hours / 1000.0

                        if not np.isfinite(power_kw) and np.isfinite(avg_I) and np.isfinite(avg_V):

                            power_kw = abs(avg_I * avg_V) / 1000.0

                        et_key = f"{etype}_start"

                        if np.isfinite(power_kw):

                            seg_power_lookup.setdefault(et_key, []).append((ts, float(power_kw)))

                        if np.isfinite(avg_I):

                            seg_current_lookup.setdefault(et_key, []).append((ts, float(abs(avg_I))))

                        # 为同一段注入多点（偏重中段）代表值，便于后续多时间点判定
                        if np.isfinite(duration_s) and duration_s > 0:
                            fracs = [0.0, 0.25, 0.5, 0.75, 1.0]
                            sample_times = [ts + pd.Timedelta(seconds=duration_s * f) for f in fracs]
                            if pd.notna(te):
                                sample_times[-1] = te
                        else:
                            t_end = te if pd.notna(te) else ts
                            sample_times = [t for t in [ts, t_end] if pd.notna(t)]
                        for t_samp in sample_times:
                            if np.isfinite(power_kw):
                                phase_power_lookup.setdefault(etype, []).append((t_samp, float(power_kw)))
                            if np.isfinite(avg_I):
                                phase_current_lookup.setdefault(etype, []).append((t_samp, float(abs(avg_I))))



                if isinstance(aux_ev, pd.DataFrame) and len(aux_ev):

                    aux_ev = aux_ev.copy()

                    aux_ev["time"] = pd.to_datetime(aux_ev["time"], errors="coerce")

                    aux_ev = aux_ev.dropna(subset=["time"])

                    aux_ev = aux_ev[aux_ev["event_type"].str.startswith(("charge", "discharge"))].copy()

                    for et, sub in aux_ev.groupby("event_type"):

                        rows_power: List[Tuple[pd.Timestamp, float]] = []

                        rows_current: List[Tuple[pd.Timestamp, float]] = []

                        for _, r in sub.sort_values("time").iterrows():

                            try:

                                power_kw = float(r.get("Power (kW)", np.nan))

                            except Exception:

                                power_kw = np.nan

                            try:

                                current_a = float(r.get("Current (A)", np.nan))

                            except Exception:

                                current_a = np.nan

                            try:

                                v = float(r.get("PackVoltage (V)", np.nan))

                            except Exception:

                                v = np.nan

                            if np.isnan(power_kw):

                                if not np.isnan(v) and not np.isnan(current_a):

                                    power_kw = abs(v * current_a) / 1000.0

                            ts = pd.to_datetime(r.get("time"), errors="coerce")

                            if np.isnan(current_a) and not np.isnan(power_kw) and not np.isnan(v) and v > 1e-6:

                                current_a = abs(power_kw * 1000.0 / v)

                            if not np.isnan(power_kw) and pd.notna(ts):

                                rows_power.append((ts, float(power_kw)))

                            if not np.isnan(current_a) and pd.notna(ts):

                                rows_current.append((ts, float(abs(current_a))))

                            phase = "charge" if str(et).startswith("charge") else ("discharge" if str(et).startswith("discharge") else None)

                            if phase and pd.notna(ts):

                                if not np.isnan(power_kw):

                                    phase_power_lookup.setdefault(phase, []).append((ts, float(power_kw)))

                                if not np.isnan(current_a):

                                    phase_current_lookup.setdefault(phase, []).append((ts, float(abs(current_a))))

                        if rows_power:

                            power_lookup[et] = rows_power

                        if rows_current:

                            current_lookup[et] = rows_current



                def _nearest_from(entries: Optional[List[Tuple[pd.Timestamp, float]]],

                                   ts: pd.Timestamp,

                                   tol_seconds: float = 600.0) -> Optional[float]:

                    if not entries or pd.isna(ts):

                        return None

                    best_p: Optional[float] = None

                    best_dt: Optional[float] = None

                    for t0, p0 in entries:

                        if pd.isna(t0):

                            continue

                        dt = abs((t0 - ts).total_seconds())

                        if best_dt is None or dt < best_dt:

                            best_dt = dt

                            best_p = p0

                    if best_dt is not None and best_dt <= tol_seconds:

                        return best_p

                    return None



                def _nearest_power_kw(event_type: str, ts: pd.Timestamp, tol_seconds: float = 600.0) -> Optional[float]:

                    if pd.isna(ts):

                        return None

                    p_seg = _nearest_from(seg_power_lookup.get(event_type), ts, tol_seconds=180.0)

                    if p_seg is not None:

                        return p_seg

                    return _nearest_from(power_lookup.get(event_type), ts, tol_seconds)



                def _nearest_current_a(event_type: str, ts: pd.Timestamp, tol_seconds: float = 600.0) -> Optional[float]:

                    if pd.isna(ts):

                        return None

                    c_seg = _nearest_from(seg_current_lookup.get(event_type), ts, tol_seconds=180.0)

                    if c_seg is not None:

                        return c_seg

                    return _nearest_from(current_lookup.get(event_type), ts, tol_seconds)



                def _aggregate_phase_mode(phase_code: Optional[str],
                                          t_start: Optional[pd.Timestamp],
                                          t_end: Optional[pd.Timestamp]) -> Dict[str, object]:
                    """结合段的前/中/末多点判定模式，功率优先。"""
                    def _choose_mode(rel_p_val: Optional[float], rel_i_val: Optional[float]) -> Optional[str]:
                        if rel_p_val is None and rel_i_val is None:
                            return None
                        if rel_p_val is None:
                            return "constant-current"
                        if rel_i_val is None:
                            return "constant-power"
                        bias = 0.02
                        tilt = 1.2
                        if (rel_p_val - rel_i_val) <= bias or rel_p_val <= rel_i_val * tilt:
                            return "constant-power"
                        return "constant-current"

                    if phase_code not in ("charge", "discharge"):
                        return {"mode": "unknown", "primary_label": "未知设定"}

                    # 先尝试 Aux 原始数据判定
                    try:
                        aux_df = aux_res.get("aux_data") if isinstance(aux_res, dict) else None
                        meta = aux_res.get("aux_meta", {}) if isinstance(aux_res, dict) else {}
                        i_col = meta.get("current_col")
                        v_meta = meta.get("voltage_col")
                        if isinstance(v_meta, (list, tuple)):
                            v_col = next((x for x in v_meta if isinstance(x, str)), None)
                        else:
                            v_col = v_meta
                        time_col = "_Time" if isinstance(aux_df, pd.DataFrame) and "_Time" in aux_df.columns else ("Time" if isinstance(aux_df, pd.DataFrame) and "Time" in aux_df.columns else None)
                        if isinstance(aux_df, pd.DataFrame) and time_col and i_col in aux_df.columns:
                            t_series = pd.to_datetime(aux_df[time_col], errors="coerce")
                            mask = (t_series >= pd.to_datetime(t_start)) & (t_series <= pd.to_datetime(t_end))
                            sub = aux_df.loc[mask].copy()
                            sub["_I"] = pd.to_numeric(sub[i_col], errors="coerce")
                            if v_col and v_col in sub.columns:
                                sub["_P"] = pd.to_numeric(sub[v_col], errors="coerce") * sub["_I"] / 1000.0
                            else:
                                sub["_P"] = np.nan
                            sub = sub[(sub["_I"].abs() > 5) & ((sub["_P"].abs() > 1) | sub["_P"].isna())]
                            if len(sub) >= 2:
                                idxs = np.linspace(0, len(sub) - 1, num=min(5, len(sub)), dtype=int)
                                samples = sub.iloc[idxs]
                                cur_abs = samples["_I"].abs().dropna()
                                pow_abs = samples["_P"].abs().dropna() if "_P" in samples.columns else pd.Series(dtype=float)
                                power_med_aux = float(pow_abs.median()) if len(pow_abs) else None
                                current_med_aux = float(cur_abs.median()) if len(cur_abs) else None
                                def _rel_range(series: pd.Series) -> Optional[float]:
                                    if series is None or len(series) < 2:
                                        return None
                                    med = float(series.median())
                                    if not np.isfinite(med) or med <= 0:
                                        return None
                                    return float((series.max() - series.min()) / med)
                                rel_p_aux = _rel_range(pow_abs) if len(pow_abs) else None
                                rel_i_aux = _rel_range(cur_abs) if len(cur_abs) else None
                                mode_aux = _choose_mode(rel_p_aux, rel_i_aux)
                                if mode_aux is not None:
                                    if mode_aux == "constant-power":
                                        pinfo = _approximate_power_level(phase_code, power_med_aux, rack_meta)
                                        cinfo = _approximate_current_level(current_med_aux)
                                        return {
                                            "mode": mode_aux,
                                            "primary_label": pinfo.get("label", ""),
                                            "power_label": pinfo.get("label", ""),
                                            "current_label": cinfo.get("label", cinfo.get("raw_label")),
                                            "power_fraction_denom": pinfo.get("denom"),
                                            "current_fraction_denom": cinfo.get("denom"),
                                            "power_value_kw": power_med_aux,
                                            "current_value_a": current_med_aux,
                                        }
                                    else:
                                        cinfo = _approximate_current_level(current_med_aux)
                                        pinfo = _approximate_power_level(phase_code, power_med_aux, rack_meta)
                                        return {
                                            "mode": mode_aux,
                                            "primary_label": cinfo.get("label", ""),
                                            "power_label": pinfo.get("label", pinfo.get("raw_label")),
                                            "current_label": cinfo.get("label", ""),
                                            "power_fraction_denom": pinfo.get("denom"),
                                            "current_fraction_denom": cinfo.get("denom"),
                                            "power_value_kw": power_med_aux,
                                            "current_value_a": current_med_aux,
                                        }
                    except Exception:
                        pass

                    times: List[pd.Timestamp] = []
                    if pd.notna(t_start):
                        times.append(pd.to_datetime(t_start))
                    if pd.notna(t_start) and pd.notna(t_end):
                        dur_s = (pd.to_datetime(t_end) - pd.to_datetime(t_start)).total_seconds()
                        if np.isfinite(dur_s) and dur_s > 0:
                            for frac in (0.25, 0.5, 0.75):
                                times.append(pd.to_datetime(t_start) + pd.Timedelta(seconds=dur_s * frac))
                        times.append(pd.to_datetime(t_end))
                    elif pd.notna(t_end):
                        times.append(pd.to_datetime(t_end))

                    power_vals: List[float] = []
                    current_vals: List[float] = []
                    for tt in times:
                        p_val = _nearest_from(phase_power_lookup.get(phase_code), tt, tol_seconds=900.0)
                        if p_val is None:
                            p_val = _nearest_power_kw(f"{phase_code}_start", tt)
                        if p_val is not None:
                            power_vals.append(float(abs(p_val)))
                        c_val = _nearest_from(phase_current_lookup.get(phase_code), tt, tol_seconds=900.0)
                        if c_val is None:
                            c_val = _nearest_current_a(f"{phase_code}_start", tt)
                        if c_val is not None:
                            current_vals.append(float(abs(c_val)))

                    power_med = float(np.nanmedian(power_vals)) if len(power_vals) else None
                    current_med = float(np.nanmedian(current_vals)) if len(current_vals) else None

                    def _rel_range(vals: List[float]) -> Optional[float]:
                        if not vals or len(vals) < 2:
                            return None
                        med = float(np.nanmedian(vals))
                        if not np.isfinite(med) or med <= 0:
                            return None
                        return float((np.nanmax(vals) - np.nanmin(vals)) / med)

                    rel_p = _rel_range(power_vals)
                    rel_i = _rel_range(current_vals)

                    if rel_p is not None or rel_i is not None:
                        mode = _choose_mode(rel_p, rel_i)
                        info = {
                            "mode": mode,
                            "primary_label": "",
                            "power_label": None,
                            "current_label": None,
                            "power_fraction_denom": None,
                            "current_fraction_denom": None,
                            "power_value_kw": power_med,
                            "current_value_a": current_med,
                        }
                        if mode == "constant-power":
                            pinfo = _approximate_power_level(phase_code, power_med, rack_meta)
                            cinfo = _approximate_current_level(current_med)
                            info.update({
                                "primary_label": pinfo.get("label", ""),
                                "power_label": pinfo.get("label", ""),
                                "current_label": cinfo.get("label", cinfo.get("raw_label")),
                                "power_fraction_denom": pinfo.get("denom"),
                                "current_fraction_denom": cinfo.get("denom"),
                            })
                        else:
                            cinfo = _approximate_current_level(current_med)
                            pinfo = _approximate_power_level(phase_code, power_med, rack_meta)
                            info.update({
                                "primary_label": cinfo.get("label", ""),
                                "power_label": pinfo.get("label", pinfo.get("raw_label")),
                                "current_label": cinfo.get("label", ""),
                                "power_fraction_denom": pinfo.get("denom"),
                                "current_fraction_denom": cinfo.get("denom"),
                            })
                        return info

                    return classify_segment_operation(phase_code, power_med, current_med, rack_meta=rack_meta)



                def _format_segment_description(phase_code: Optional[str],

                                                phase_text: Optional[str],

                                                info: Dict[str, object]) -> str:

                    mode = str(info.get("mode") or "unknown").lower()

                    label = str(info.get("primary_label") or "未知设定")

                    verb = phase_text or "操作"

                    power_val = _normalize_float(info.get("power_value_kw"))

                    current_val = _normalize_float(info.get("current_value_a"))

                    if mode == "constant-current":

                        denom_val = info.get("current_fraction_denom")

                        try:

                            denom_int = int(denom_val) if denom_val not in (None, "", np.nan) else None

                        except Exception:

                            denom_int = None

                        if denom_int is not None and denom_int > 0:

                            ratio = "C" if denom_int == 1 else f"C/{denom_int}"

                            ratio_part = ratio

                        else:

                            ratio_part = label

                        if current_val is not None:

                            ratio_part = f"{ratio_part}({current_val:.1f}A)"

                        desc = f"恒流{verb}（{ratio_part}）"

                        if power_val is not None:

                            desc += f"，约{power_val:.1f}kW"

                    elif mode == "constant-power":

                        desc = f"恒功率{verb}（{label}）"

                        if current_val is not None:

                            desc += f"，约{current_val:.1f}A"

                    else:

                        desc = f"{verb}（{label}）"

                    return desc.strip()



                def _event_action(event_type: str) -> Optional[str]:

                    if event_type.endswith("_start") or event_type.endswith("_resume"):

                        return "start"

                    if event_type.endswith("_end") or event_type.endswith("_interrupt"):

                        return "end"

                    return None



                parts: List[str] = []

                start_time = pd.to_datetime(evdf["time"].iloc[0], errors="coerce")

                current_segment: Optional[Dict[str, object]] = None

                last_end: Optional[pd.Timestamp] = None



                for _, row in evdf.iterrows():

                    et = str(row["event_type"])

                    ts = pd.to_datetime(row["time"], errors="coerce")

                    if pd.isna(ts):

                        continue

                    action = _event_action(et)

                    phase_code = "charge" if et.startswith("charge") else ("discharge" if et.startswith("discharge") else None)

                    phase_text = "充电" if phase_code == "charge" else ("放电" if phase_code == "discharge" else None)

                    if action == "start" and phase_code:

                        if last_end is not None and ts > last_end:

                            parts.append(f"静置{_fmt_td(ts - last_end)}")

                        current_segment = {"type": phase_code, "label": phase_text, "start": ts}

                    elif action == "end" and phase_code:

                        if current_segment and current_segment.get("type") == phase_code:

                            dur = ts - current_segment["start"]

                            info = _aggregate_phase_mode(phase_code, current_segment["start"], ts)

                            desc = _format_segment_description(phase_code, phase_text, info)

                            parts.append(f"{desc}持续{_fmt_td(dur)}")

                            current_segment = None

                        last_end = ts

                    elif et == "power_on_failure":

                        parts.append("检测到上电失败事件")

                        current_segment = None

                        last_end = ts



                start_str = start_time.strftime('%Y-%m-%d %H:%M:%S') if isinstance(start_time, pd.Timestamp) and not pd.isna(start_time) else "未知时间"

                base_line = f"{start_str} 开始测试"

                if parts:

                    bullets = [base_line] + [f"• {p}" for p in parts]
                    base_line = "<br/>".join(bullets)



        rack_line = _render_rack_meta(rack_meta)

        if rack_line:

            return f"{base_line}<br/>{rack_line}" if base_line else rack_line

        return base_line





    stats_html = "<pre>" + pd.Series(stats).to_string() + "</pre>"
    # Enrich events table with protection reason for charge_end/discharge_end (±60s window, level>=3)
    try:
        fault_dir = _find_fault_dir_for_report(report_path, dataset_root)
        _fault_rows = _load_fault_rows_df(fault_dir)
    except Exception:
        _fault_rows = None
    try:
        _ev_for_tbl = _annotate_protection_reason_df(events_df, _fault_rows, time_col="time", etype_col="event_type", win_seconds=60)
    except Exception:
        _ev_for_tbl = events_df.copy() if isinstance(events_df, pd.DataFrame) else events_df
        if isinstance(_ev_for_tbl, pd.DataFrame):
            _ev_for_tbl["保护触发原因"] = ""
    if isinstance(_ev_for_tbl, pd.DataFrame) and len(_ev_for_tbl):
        cols = [c for c in ["event_type","time","PackV(sum cells) (V)","basis","basis_detail","保护触发原因","source_file"] if c in _ev_for_tbl.columns]
        events_tbl = _ev_for_tbl[cols]
    else:
        events_tbl = _ev_for_tbl
    # Prepare display DataFrame for EN if requested via env
    _lang_en = str(os.environ.get("BMS_LANG", "")).lower().startswith("en")
    events_tbl_disp = events_tbl
    try:
        if _lang_en and isinstance(events_tbl, pd.DataFrame):
            if "保护触发原因" in list(events_tbl.columns):
                events_tbl_disp = events_tbl.rename(columns={"保护触发原因": "Protection Trigger Reasons"})
    except Exception:
        events_tbl_disp = events_tbl
    rack_meta: Optional[Dict[str, float]] = None

    if isinstance(stats, dict):

        cell_count_val = stats.get("cell_cols")

        try:

            cell_count_int = int(cell_count_val)

        except (TypeError, ValueError):

            cell_count_int = 0

        if cell_count_int > 0:

            per_cell_kwh = 3.0

            efficiency = 0.88

            total_discharge_kwh = cell_count_int * per_cell_kwh

            expected_charge_kwh = total_discharge_kwh / efficiency if efficiency else float("nan")

            rack_meta = {

                "cell_count": float(cell_count_int),

                "per_cell_kwh": per_cell_kwh,

                "total_discharge_kwh": total_discharge_kwh,

                "expected_charge_kwh": expected_charge_kwh,

                "efficiency": efficiency,

            }

    summary_text = _build_summary(events_df, aux_events, seg_df_for_summary, rack_meta=rack_meta)
    
    charge_html = _section_tables_html(charge_tables)
    discharge_html = _section_tables_html(discharge_tables)

    # 极值摘要
    ext = extremes
    ext_html = f"""
    <ul>
      <li>开始时最高：{ext['start_max_cell']} = {ext['start_max_val']:.6g} V @ {ext['start_time']}</li>
      <li>开始时最低：{ext['start_min_cell']} = {ext['start_min_val']:.6g} V @ {ext['start_time']}</li>
      <li>末端时最高：{ext['end_max_cell']} = {ext['end_max_val']:.6g} V @ {ext['end_time']}</li>
      <li>末端时最低：{ext['end_min_cell']} = {ext['end_min_val']:.6g} V @ {ext['end_time']}</li>
    </ul>
    """

    # Aux 区域（参照 v3）
    aux_html = "<p><em>未发现 Aux 图像。</em></p>"
    if aux_img_b64:
        aux_html = f"<img src='data:image/png;base64,{aux_img_b64}' alt='PackVoltage over Time' />"
    aux_evt_html = tbl(aux_events) if aux_events is not None and len(aux_events) else "<p><em>无 Aux 事件。</em></p>"
    # Build Aux events table with protection reason if available
    _aux_tbl = None
    try:
        if aux_events is not None and len(aux_events):
            _aux_tbl = _annotate_protection_reason_df(aux_events, _fault_rows, time_col="time", etype_col="event_type", win_seconds=60)
    except Exception:
        _aux_tbl = None
    aux_evt_html = tbl(_aux_tbl) if isinstance(_aux_tbl, pd.DataFrame) and len(_aux_tbl) else (tbl(aux_events) if aux_events is not None and len(aux_events) else "<p><em>无 Aux 事件。</em></p>")
    aux_meta_html = "<pre>" + (pd.Series(aux_meta).to_string() if aux_meta else "No Aux meta") + "</pre>"
    # Ensure events_tbl uses display version for HTML
    try:
        if isinstance(events_tbl_disp, pd.DataFrame):
            events_tbl = events_tbl_disp
    except Exception:
        pass
    dev_label = "中位值" if str(cell_dev_baseline).lower() != "mean" else "平均值"

    html = f"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8" />
<title>{title}</title>
<style>
 body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial; margin: 24px; }}
 .card {{ box-shadow: 0 6px 18px rgba(0,0,0,.08); border-radius: 16px; padding: 16px 20px; margin: 16px 0; }}
 img {{ max-width: 100%; height: auto; border-radius: 8px; }}
 table {{ border-collapse: collapse; width: 100%; }}
 th, td {{ padding: 8px 10px; border-bottom: 1px solid #eee; text-align: left; font-size: 14px; }}
 th {{ background: #fafafa; position: sticky; top: 0; }}
 ul {{ line-height: 1.6; }}
 .note {{ color: #555; font-size: 13px; }}
</style></head><body>
  <h1>{title}</h1>
   <p>{summary_text}</p>
  <div class="card"><h2>极值标注（开始/末端）</h2>{ext_html}</div>
  <div class="card"><h2>电芯曲线（仅四类事件）</h2>{{IMG_CELLS}}</div>
  <div class="card"><h2>电芯偏移曲线（相对{dev_label}）</h2><p class='note'>每条 = 电芯电压 - 当时{dev_label}；虚线为 0 表示中心线。</p>{{IMG_CELL_DEV}}</div>
  <div class="card"><h2>偏移极值电芯（正/负 Top3 + 最稳1）</h2><p class='note'>绘制偏移幅度最大的正向/反向各3条，以及偏移最小的1条，便于快速关注。</p>{{IMG_CELL_DEV_EXT}}</div>
  <div class="card"><h2>偏移绝对值 Top4 + 最稳1</h2><p class='note'>按偏移绝对值挑选最极端的4条和最稳的1条。</p>{{IMG_CELL_DEV_ABS}}</div>
  <div class="card"><h2>电压对比（偏移筛选：最稳+正Top3/最稳+负Top3/正Top3 vs 负Top3）</h2><p class='note'>先按偏移筛选出最稳1条、偏移正向Top3、偏移负向Top3，再在三个子图中对比原始电压曲线。</p>{{IMG_CELL_V_EXT}}</div>
  <div class="card"><h2>ΔV(t) 曲线</h2>{{IMG_DV}}</div>
  <div class="card"><h2>平台锚定事件（四类）</h2><p class='note'>保护触发原因：在该事件±60秒内出现的等级≥3故障名称。</p>{tbl(events_tbl)}</div>
  <div class="card"><h2>充电窗口：斜率/ΔV Top 排名</h2><p class='note'>指标解释：slope_Vps(V/s)=窗口内电压-时间斜率；deltaV_V(V)=窗口末−初净变化；var_V2(V²)=窗口内方差；slope_dev/deltaV_dev/var_dev=相对中位数的绝对偏差（越大越异常）；z_score=综合离群度（用于排序）。</p>{charge_html}</div>
  <div class="card"><h2>放电窗口：斜率/ΔV Top 排名</h2><p class='note'>指标解释：slope_Vps(V/s)=窗口内电压-时间斜率；deltaV_V(V)=窗口末−初净变化；var_V2(V²)=窗口内方差；slope_dev/deltaV_dev/var_dev=相对中位数的绝对偏差（越大越异常）；z_score=综合离群度（用于排序）。</p>{discharge_html}</div>

  <div class="card"><h2>Aux（参照 v3）：PackVoltage 图</h2>{aux_html}</div>
  <div class="card"><h2>Aux 事件（平台锚定）</h2><p class='note'>保护触发原因：在该事件±60秒内出现的等级≥3故障名称。</p>{aux_evt_html}</div>
  <div class="card"><h2>Aux 元信息</h2>{aux_meta_html}</div>

  <div class="card"><h2>统计概览</h2>{stats_html}</div>
</body></html>"""
    html = html.replace("{IMG_CELLS}", f'<img src="data:image/png;base64,{img_cells_b64}" alt="cells" />' if img_cells_b64 else "<p><em>图像不可用。</em></p>")
    html = html.replace("{IMG_CELL_DEV}", f'<img src="data:image/png;base64,{img_cell_dev_b64}" alt="cell deviation" />' if img_cell_dev_b64 else "<p><em>图像不可用。</em></p>")
    html = html.replace("{IMG_CELL_DEV_EXT}", f'<img src="data:image/png;base64,{img_cell_dev_extremes_b64}" alt="cell deviation extremes" />' if img_cell_dev_extremes_b64 else "<p><em>图像不可用。</em></p>")
    html = html.replace("{IMG_CELL_DEV_ABS}", f'<img src="data:image/png;base64,{img_cell_dev_abs_extremes_b64}" alt="cell deviation abs extremes" />' if img_cell_dev_abs_extremes_b64 else "<p><em>图像不可用。</em></p>")
    html = html.replace("{IMG_CELL_V_EXT}", f'<img src="data:image/png;base64,{img_cell_voltage_extremes_b64}" alt="cell voltage extremes" />' if img_cell_voltage_extremes_b64 else "<p><em>图像不可用。</em></p>")
    html = html.replace("{IMG_DV}", f'<img src="data:image/png;base64,{img_deltaV_b64}" alt="ΔV" />' if img_deltaV_b64 else "<p><em>图像不可用。</em></p>")
    os.makedirs(os.path.dirname(report_path) or ".", exist_ok=True)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(html)

# =============== CLI ===============
if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Analyze Cells (CellVoltageLog*.csv) + Aux (AuxDataLog*.csv, v3 style)")
    p.add_argument("--cells", default="data/CellVoltageLogs", help="电芯电压 CSV 文件夹（默认 ./data/CellVoltageLogs）")
    p.add_argument("--aux",   default="data/AuxDataLogs",    help="Aux CSV 文件夹（默认 ./data/AuxDataLogs）")
    p.add_argument("--report", default="report.html", help="输出单文件 HTML 报告")
    p.add_argument("--unit-scale", type=float, default=0.001, help="电芯电压单位缩放，默认 0.001（÷1000）")
    p.add_argument("--annotate-abnormal", action="store_true", help="在电芯曲线上用箭头标注异常电芯（默认关闭）")
    p.add_argument("--plot-first-cell-only", action="store_true", help="只绘制首个电芯列用于核对")

    args = p.parse_args()

    cells_res = analyze_cell_folder(folder=args.cells, unit_scale=args.unit_scale)
    data      = cells_res["data"]
    cells_df  = cells_res["cells_df"]
    packV     = cells_res["packV"]
    deltaV_t  = cells_res["deltaV_t"]
    events_df = cells_res["events"]
    stats     = cells_res["stats"]
    cell_cols = cells_res["cell_cols"]
    abnormal_cells = cells_res["abnormal_cells"]
    charge_tables = cells_res["charge_tables"]
    discharge_tables = cells_res["discharge_tables"]
    extremes = cells_res["extremes"]

    aux_img_b64 = None; aux_events = None; aux_meta = None; aux_res = None
    try:
        if os.path.isdir(args.aux):
            aux_res = analyze_aux_folder_v3_style(args.aux)
            aux_img_b64 = aux_res.get("aux_img_b64")
            aux_events  = aux_res.get("aux_events")
            aux_meta    = aux_res.get("aux_meta")
    except Exception as e:
        print("Aux analyze failed:", e)

    if args.report == "report.html":
        ts = pd.to_datetime(data["_Time"]).min()
        # 文件名示例：2025.9.12_8：54_test.html（使用全角冒号，移除空格）
        args.report = re.sub(r'[<>:"/\\|?*]', '-', f"{ts.year}.{ts.month}.{ts.day}_{ts.hour}：{ts.minute:02d}_test.html")

    img_cells_b64 = _plot_cells_and_events(data, cells_df, cell_cols, events_df, abnormal_cells, extremes, first_only=args.plot_first_cell_only, annotate_abnormal=args.annotate_abnormal)
    img_deltaV_b64 = _plot_deltaV(data, deltaV_t)

    seg_df_summary = None
    if aux_res:
        try:
            if __package__:
                from .cycles import compute_cycle_metrics as _compute_cycle_metrics  # type: ignore
            else:  # 直接运行脚本时的兜底
                from cycles import compute_cycle_metrics as _compute_cycle_metrics  # type: ignore
            metrics = _compute_cycle_metrics(cells_res, aux_res)
            seg_df_summary = metrics.get("seg_df") if isinstance(metrics, dict) else None
        except Exception:
            seg_df_summary = None

    title = "Cells + Aux 分析报告（v10：四类事件 + ΔV + 排名 + 极值 + Aux@v3 + 中文字体）"
    dataset_root = None
    try:
        if args.cells:
            dataset_root = os.path.abspath(os.path.join(args.cells, os.pardir))
    except Exception:
        dataset_root = None
    _make_html(
        args.report,
        img_cells_b64,
        img_deltaV_b64,
        events_df=events_df,
        stats=stats,
        charge_tables=charge_tables,
        discharge_tables=discharge_tables,
        extremes=extremes,
        aux_img_b64=aux_img_b64,
        aux_events=aux_events,
        aux_meta=aux_meta,
        title=title,
        seg_df_for_summary=seg_df_summary,
        dataset_root=dataset_root,
        cell_dev_baseline="median",
        img_cell_dev_b64="",
        img_cell_dev_extremes_b64="",
        aux_res=aux_res,
    )

    print(f"Report => {args.report}")
