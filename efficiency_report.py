# -*- coding: utf-8 -*-
"""
efficiency_report.py

功能：
- 扫描文件夹内多个 table CSV（文件名含 YYYYMMDD）
- 将“时间”列（HH:MM:SS）与文件日期拼成 timestamp
- 用“进线总电表瞬时有功功率(kW)”识别充电/放电活动段
- 起点：活动段开始前 1 行（1 分钟）
- 终点：活动段结束后，找到“直流瞬时有功功率≈0”且足够稳定的第一个点（在下一个活动段开始前）
- 计算：充电电量、放电电量、系统EE、辅助电量/功率、额外统计
- 输出 Excel：cycle_summary / cycle_points / segments_debug / file_index

依赖：
pip install pandas numpy xlsxwriter
"""

from __future__ import annotations

import argparse
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
import io
import base64

import numpy as np
import pandas as pd


# ========= 你的 CSV 列名（按你提供的 table 文件） =========
COL_TIME = "时间"

AC_POS = "后台.变电站.储能单元.进线总电表.正向有功总电能(kWh)"
AC_NEG = "后台.变电站.储能单元.进线总电表.反向有功总电能(kWh)"
AC_P = "后台.变电站.储能单元.进线总电表.瞬时有功功率(kW)"

AUX_POS = "后台.变电站.储能单元.辅助进线电表.正向有功总电能(kWh)"
ENERGY_COLS = [AC_POS, AC_NEG, AUX_POS]

DC_P = "后台.变电站.储能单元.直流电表.瞬时有功功率(kW)"
VDC = "后台.变电站.储能单元.直流电表.A相电压(V)"
IDC = "后台.变电站.储能单元.直流电表.A相电流(A)"

PCS_P = "后台.变电站.储能单元.PCS.PCS有功实时值"
PCS_DAY_CHG = "后台.变电站.储能单元.PCS.PCS当日充电量"
PCS_DAY_DIS = "后台.变电站.储能单元.PCS.PCS当日放电量"


REQUIRED_COLS = [
    COL_TIME,
    AC_POS, AC_NEG, AC_P,
    AUX_POS,
    DC_P,
]

OPTIONAL_COLS = [
    VDC, IDC,
    PCS_P, PCS_DAY_CHG, PCS_DAY_DIS,
]


# ========= 参数配置 =========
@dataclass
class Config:
    input_dir: str
    output_xlsx: str
    output_html: Optional[str] = None

    power_threshold_kw: float = 5.0          # 识别充放电活动段的功率阈值（进线瞬时有功）
    min_segment_points: int = 3             # 至少连续多少行算一个段（一般 1 分钟1行，3=3分钟）
    merge_gap_hours: float = 12.0           # 同向段之间小于该间隔视为“中断→继续”，会合并

    dc_idle_threshold_kw: float = 0.05       # 结束取点：直流功率稳定接近0的阈值
    idle_consecutive_points: int = 10        # 结束取点：需要连续稳定的行数（分钟）

    max_pair_gap_hours: float = 12.0         # 充电段结束到放电段开始，超过这个间隔就不配对

    # 额外：输出“标准工况”平均功率（类似你Excel里 /5 /4.5 /9 的那种）
    # charge_std_hours="auto" 会按时长自动从 {2.5, 5.0} 二选一
    charge_std_hours: str = "auto"
    discharge_std_hours: float = 4.5

    # auto 规则：charge_duration<=3.25h -> 2.5h，否则 5h
    auto_charge_cutoff_hours: float = 3.25

    # 功率上限用于过滤不合理的尖峰（kWh 差分会按 dt*cap 限幅）
    ac_power_cap_kw: float = 50.0
    aux_power_cap_kw: float = 50.0


# ========= IO & Parsing =========
def _read_csv_with_fallback(path: str) -> pd.DataFrame:
    """兼容 utf-8-sig / gbk。"""
    try:
        return pd.read_csv(path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        return pd.read_csv(path, encoding="gbk")


def _extract_date_from_filename(
    filename: str,
    mmdd_year_map: Optional[Dict[str, str]] = None,
    fallback_year: Optional[str] = None,
) -> Optional[pd.Timestamp]:
    """
    从文件名提取日期：
    - 优先匹配 YYYYMMDD（如 20251203-001table_3.csv）
    - 若无 8 位日期，尝试 4 位 MMDD，并结合目录中其他文件的年份映射 mmdd_year_map 推断年份
    """
    m = re.search(r"(\d{8})", filename)
    if m:
        return pd.to_datetime(m.group(1), format="%Y%m%d", errors="coerce")

    m4 = re.search(r"(?<!\d)(\d{4})(?!\d)", filename)
    if m4:
        mmdd = m4.group(1)
        year = None
        if mmdd_year_map:
            year = mmdd_year_map.get(mmdd)
        if year is None and fallback_year:
            year = fallback_year
        if year:
            return pd.to_datetime(f"{year}{mmdd}", format="%Y%m%d", errors="coerce")
    return None


def _build_mmdd_year_map(input_dir: str, extra_filenames: Optional[List[str]] = None) -> Dict[str, str]:
    """从目录及额外文件名中收集 8 位日期，反推 MMDD -> 年份 的映射。"""
    mapping: Dict[str, str] = {}

    def _update(name: str):
        m = re.search(r"(\d{8})", name)
        if not m:
            return
        token = m.group(1)
        year, mmdd = token[:4], token[4:]
        if mmdd not in mapping or year > mapping[mmdd]:
            mapping[mmdd] = year

    try:
        for name in os.listdir(input_dir):
            _update(name)
        for name in (extra_filenames or []):
            _update(name)
    except Exception:
        mapping = {}
    return mapping


def _guess_fallback_year(input_dir: str, extra_paths: Optional[List[str]] = None) -> Optional[str]:
    """若未能推断年份，尝试根据文件名或修改时间给出一个全局年份作为兜底。"""
    candidates: List[str] = []
    try:
        for name in os.listdir(input_dir):
            m = re.search(r"(\d{4})", name)
            if m:
                candidates.append(m.group(1))
    except Exception:
        pass
    for name in (extra_paths or []):
        m = re.search(r"(\d{4})", str(name))
        if m:
            candidates.append(m.group(1))
    if candidates:
        return max(candidates)

    # 回退：使用目录下 CSV 的修改时间年份
    years: List[int] = []
    try:
        for f in os.listdir(input_dir):
            path = os.path.join(input_dir, f)
            try:
                stat = os.stat(path)
                years.append(int(pd.to_datetime(stat.st_mtime, unit="s").year))
            except Exception:
                continue
    except Exception:
        pass
    if years:
        return str(max(years))
    return None


def _energy_diff_positive(
    df: pd.DataFrame,
    start_idx: int,
    end_idx: int,
    col: str,
    max_power_kw: float = 500.0,
    zero_run_reset: int = 1,
    zero_tol: float = 1e-3,
) -> float:
    """
    计算区间内电量增量（防跳零/尖峰）：
    - 仅累加正向差分
    - 单步差分按功率上限限幅：kWh_cap = max_power_kw * dt(hours)
    - 若前面连续 zero_run_reset 个点为近零，再出现大正差分，视为重置，跳过该差分
    """
    try:
        vals = pd.to_numeric(df[col], errors="coerce").iloc[int(start_idx) : int(end_idx) + 1]
        ts = pd.to_datetime(df["timestamp"]).iloc[int(start_idx) : int(end_idx) + 1]
    except Exception:
        return float("nan")
    if vals.empty:
        return float("nan")

    inc = 0.0
    prev_val = None          # 上一个观测值
    prev_ts = None           # 上一个观测时间
    last_valid = None        # 最近一个非零有效值（跨零段也保留）
    zero_run = 0

    # 若起点值为0，尝试向前找到最近的非零值作为基准（跨文件）
    try:
        pre_series = pd.to_numeric(df[col], errors="coerce").iloc[: int(start_idx)]
        pre_nonzero = pre_series[pre_series > zero_tol]
        if len(pre_nonzero):
            last_valid = pre_nonzero.iloc[-1]
    except Exception:
        pass

    for v, t in zip(vals.tolist(), ts.tolist()):
        if pd.isna(v):
            continue

        # 记录近零持续长度
        if v <= zero_tol:
            zero_run += 1
        else:
            zero_run = 0

        # 初始基准
        if prev_val is None:
            if v > zero_tol:
                last_valid = v
            prev_val = v
            prev_ts = t
            continue

        # 若在近零段内，更新时间但不计差分
        if v <= zero_tol:
            prev_ts = t
            continue

        # 若刚经历过近零段，第一笔非零视为重置，不计差分，直接更新基准
        if zero_run >= zero_run_reset or (prev_val is not None and prev_val <= zero_tol):
            last_valid = v
            prev_val = v
            prev_ts = t
            zero_run = 0
            continue

        dt_hours = (pd.to_datetime(t) - pd.to_datetime(prev_ts)).total_seconds() / 3600.0 if prev_ts is not None else 0.0
        if dt_hours <= 0 or not pd.notna(dt_hours):
            dt_hours = 1.0 / 60.0  # 默认1分钟

        base = last_valid if (prev_val <= zero_tol and last_valid is not None) else prev_val
        diff = v - base

        if diff > 0:
            cap = dt_hours * max_power_kw if max_power_kw is not None else diff
            try:
                cap = float(cap)
            except Exception:
                cap = diff
            if cap > 0:
                diff = min(diff, cap)
            inc += diff

        last_valid = v
        prev_val = v
        prev_ts = t

    return float(inc)


def _energy_span(df: pd.DataFrame, start_idx: int, end_idx: int, col: str, zero_run_reset: int = 3, zero_tol: float = 1e-3) -> float:
    """
    简化版能量计算：忽略中间的 0/近零读数，仅用首个非零和末个非零的差值。
    """
    try:
        vals = pd.to_numeric(df[col], errors="coerce").iloc[int(start_idx) : int(end_idx) + 1]
    except Exception:
        return float("nan")
    if vals.empty:
        return float("nan")

    start_val = None
    end_val = None

    for v in vals.tolist():
        if pd.isna(v) or v <= zero_tol:
            continue

        if start_val is None:
            start_val = v
        end_val = v

    if start_val is None or end_val is None:
        return float("nan")
    return float(end_val - start_val)

def _parse_timestamp(df: pd.DataFrame, file_date: pd.Timestamp) -> pd.Series:
    """
    将 "时间" 列解析为 timestamp：
    - 优先当作 HH:MM:SS（timedelta）解析，成功则加上 file_date
    - 若无法当作纯时间解析，再尝试完整 datetime
    """
    t = df[COL_TIME].astype(str)

    # 先按 time-of-day 解析（避免把 HH:MM:SS 当作“今天”的日期）
    td = pd.to_timedelta(t, errors="coerce")
    if td.notna().mean() > 0.8:
        if td.isna().any():
            bad = df.loc[td.isna(), COL_TIME].head(5).tolist()
            raise ValueError(f"无法解析时间列（示例）: {bad}")
        return file_date + td

    # 如果不是纯时间格式，再尝试完整 datetime
    dt = pd.to_datetime(t, errors="coerce")
    if dt.notna().any():
        return dt

    bad = df.loc[dt.isna(), COL_TIME].head(5).tolist()
    raise ValueError(f"无法解析时间列（示例）: {bad}")


def _fix_cumulative_rollover(series: pd.Series, drop_tol: float = 0.5) -> pd.Series:
    """
    处理电表读数跳零/回退（如 152 -> 0），生成“单调累积”序列：
    - 只累加正向增量；明显回落（>drop_tol）视为重置，负增量不计入。
    - 结果序列用于差分，避免跨多次重置造成重复计量。
    """
    s = pd.to_numeric(series, errors="coerce")
    if s.isna().all():
        return s
    out = []
    prev_raw = None
    cum = 0.0  # 以首个读数为基准，后续仅累加正向增量
    for v in s.tolist():
        if pd.isna(v):
            out.append(np.nan)
            continue
        if prev_raw is None:
            prev_raw = v
            out.append(cum)
            continue
        diff = v - prev_raw
        if diff < -drop_tol:
            diff = 0.0
        elif diff < 0:
            diff = 0.0
        cum += diff
        out.append(cum)
        prev_raw = v
    return pd.Series(out, index=series.index)


def load_tables_from_dir(
    input_dir: str,
    extra_filenames: Optional[List[str]] = None,
    fallback_year: Optional[str] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    读取 input_dir 下所有 CSV table，返回：
    - df_all: 拼接后的长表（按 timestamp 排序）
    - file_index: 每个文件的行数/日期信息
    """
    mmdd_year_map = _build_mmdd_year_map(input_dir, extra_filenames=extra_filenames)
    if not mmdd_year_map and fallback_year is None:
        fallback_year = _guess_fallback_year(input_dir, extra_paths=extra_filenames)
    files = [
        os.path.join(input_dir, f)
        for f in os.listdir(input_dir)
        if f.lower().endswith(".csv")
    ]
    if not files:
        raise FileNotFoundError(f"目录下没有CSV文件: {input_dir}")

    frames = []
    index_rows = []

    for path in sorted(files):
        fname = os.path.basename(path)
        file_date = _extract_date_from_filename(fname, mmdd_year_map=mmdd_year_map, fallback_year=fallback_year)
        if file_date is None or pd.isna(file_date):
            # 没日期就跳过，避免拼不出 timestamp
            index_rows.append({"file": fname, "status": "SKIP(no YYYYMMDD)", "rows": 0, "date": None})
            continue

        df = _read_csv_with_fallback(path)

        missing = [c for c in REQUIRED_COLS if c not in df.columns]
        if missing:
            index_rows.append({"file": fname, "status": f"SKIP(missing cols: {missing})", "rows": len(df), "date": str(file_date.date())})
            continue

        df = df.copy()
        df["timestamp"] = _parse_timestamp(df, file_date)
        df["source_file"] = fname

        # 强制数值列转 numeric
        for c in df.columns:
            if c in (COL_TIME, "timestamp", "source_file"):
                continue
            df[c] = pd.to_numeric(df[c], errors="coerce")

        frames.append(df)
        index_rows.append({"file": fname, "status": "OK", "rows": len(df), "date": str(file_date.date())})

    if not frames:
        raise ValueError("没有可用的CSV（要么缺日期，要么缺必要列）")

    df_all = pd.concat(frames, ignore_index=True).sort_values("timestamp").reset_index(drop=True)
    file_index = pd.DataFrame(index_rows)
    return df_all, file_index


# ========= Segment detection & boundary selection =========
def detect_segments(df: pd.DataFrame, p_col: str, thresh: float, min_len: int) -> pd.DataFrame:
    """
    用功率符号识别活动段：
    - p > +thresh -> charge
    - p < -thresh -> discharge
    """
    p = df[p_col].astype(float).values
    mode = np.where(p > thresh, 1, np.where(p < -thresh, -1, 0))

    segs: List[Tuple[int, int, int]] = []
    start = None
    cur = None

    for i, m in enumerate(mode):
        if m == 0:
            if cur is not None:
                end = i - 1
                if end - start + 1 >= min_len:
                    segs.append((cur, start, end))
                start, cur = None, None
        else:
            if cur is None:
                cur, start = m, i
            elif m != cur:
                end = i - 1
                if end - start + 1 >= min_len:
                    segs.append((cur, start, end))
                cur, start = m, i

    if cur is not None:
        end = len(mode) - 1
        if end - start + 1 >= min_len:
            segs.append((cur, start, end))

    out = []
    for cur, s, e in segs:
        block = df.iloc[s : e + 1]
        out.append(
            dict(
                type=("charge" if cur == 1 else "discharge"),
                start_idx=int(s),
                end_idx=int(e),
                start_time=df.iloc[s]["timestamp"],
                end_time=df.iloc[e]["timestamp"],
                points=int(e - s + 1),
                line_p_mean_kw=float(block[p_col].mean()),
                line_p_min_kw=float(block[p_col].min()),
                line_p_max_kw=float(block[p_col].max()),
                dc_p_mean_kw=float(block[DC_P].mean()) if DC_P in block.columns else np.nan,
                vdc_min_v=float(block[VDC].min()) if VDC in block.columns else np.nan,
                vdc_max_v=float(block[VDC].max()) if VDC in block.columns else np.nan,
            )
        )
    return pd.DataFrame(out).sort_values("start_time").reset_index(drop=True)


def _seg_record_from_subsegments(df: pd.DataFrame, seg_type: str, pairs: List[Tuple[int, int]], p_col: str) -> Dict[str, object]:
    """根据多个子段合并出一条记录，统计时只用子段内的数据（跳过中断）。"""
    if not pairs:
        return {}
    start_idx = int(pairs[0][0])
    end_idx = int(pairs[-1][1])
    frames = [df.iloc[s:e + 1] for s, e in pairs]
    block = pd.concat(frames, axis=0) if frames else pd.DataFrame()
    start_time = df.iloc[start_idx]["timestamp"]
    end_time = df.iloc[end_idx]["timestamp"]
    active_seconds = 0.0
    for s, e in pairs:
        try:
            t0 = pd.to_datetime(df.iloc[s]["timestamp"])
            t1 = pd.to_datetime(df.iloc[e]["timestamp"])
            if pd.notna(t0) and pd.notna(t1):
                active_seconds += max(0.0, (t1 - t0).total_seconds())
        except Exception:
            continue
    return dict(
        type=seg_type,
        start_idx=start_idx,
        end_idx=end_idx,
        start_time=start_time,
        end_time=end_time,
        points=int(sum((e - s + 1) for s, e in pairs)),
        active_duration_h=active_seconds / 3600.0 if active_seconds else np.nan,
        line_p_mean_kw=float(block[p_col].mean()) if not block.empty else np.nan,
        line_p_min_kw=float(block[p_col].min()) if not block.empty else np.nan,
        line_p_max_kw=float(block[p_col].max()) if not block.empty else np.nan,
        dc_p_mean_kw=float(block[DC_P].mean()) if (DC_P in block.columns and not block.empty) else np.nan,
        vdc_min_v=float(block[VDC].min()) if (VDC in block.columns and not block.empty) else np.nan,
        vdc_max_v=float(block[VDC].max()) if (VDC in block.columns and not block.empty) else np.nan,
    )


def merge_same_phase_segments(df: pd.DataFrame, seg_df: pd.DataFrame, max_gap_hours: float, p_col: str = AC_P) -> pd.DataFrame:
    """
    将相同方向（charge 或 discharge）的相邻段在间隔 <= max_gap_hours 内合并，视为“中断→继续”。
    """
    if seg_df is None or not len(seg_df):
        return seg_df
    seg_df = seg_df.sort_values("start_time").reset_index(drop=True)
    gap = pd.Timedelta(hours=float(max_gap_hours))
    merged: List[Dict[str, object]] = []

    cur_type = str(seg_df.iloc[0]["type"])
    cur_pairs: List[Tuple[int, int]] = [(int(seg_df.iloc[0]["start_idx"]), int(seg_df.iloc[0]["end_idx"]))]
    cur_end_time = pd.to_datetime(seg_df.iloc[0]["end_time"])

    for _, seg in seg_df.iloc[1:].iterrows():
        seg_type = str(seg["type"])
        seg_start = int(seg["start_idx"])
        seg_end = int(seg["end_idx"])
        seg_st = pd.to_datetime(seg["start_time"])
        if (
            seg_type == cur_type
            and pd.notna(seg_st)
            and pd.notna(cur_end_time)
            and (seg_st - cur_end_time) <= gap
        ):
            cur_pairs.append((seg_start, seg_end))
            cur_end_time = pd.to_datetime(seg["end_time"])
            continue
        merged.append(_seg_record_from_subsegments(df, cur_type, cur_pairs, p_col))
        cur_type = seg_type
        cur_pairs = [(seg_start, seg_end)]
        cur_end_time = pd.to_datetime(seg["end_time"])

    merged.append(_seg_record_from_subsegments(df, cur_type, cur_pairs, p_col))
    return pd.DataFrame(merged).sort_values("start_time").reset_index(drop=True)


def add_read_boundaries(
    df: pd.DataFrame,
    seg_df: pd.DataFrame,
    dc_idle_thresh: float,
    idle_consec: int,
) -> pd.DataFrame:
    """
    Excel-style取读数点：
    - read_start_idx = start_idx - 1
    - read_end_idx：段结束后，找到 DC_P 连续 idle_consec 点都在阈值内的第一个点
      搜索窗口到下一个 segment start_idx 之前
    """
    seg_df = seg_df.copy()
    rs_list, re_list = [], []

    for i, seg in seg_df.iterrows():
        s = int(seg["start_idx"])
        e = int(seg["end_idx"])
        rs = max(s - 1, 0)

        next_s = int(seg_df.loc[i + 1, "start_idx"]) if i < len(seg_df) - 1 else None

        re_idx = None
        for j in range(e + 1, len(df)):
            if next_s is not None and j >= next_s:
                break

            # 如果距离下一个活动段不够 idle_consec，就按剩余窗口缩短要求
            if next_s is None:
                req = idle_consec
            else:
                remaining = next_s - j
                req = min(idle_consec, max(1, remaining))

            req = min(req, len(df) - j)
            vals = df.loc[j : j + req - 1, DC_P].astype(float).values
            if np.all(np.abs(vals) <= dc_idle_thresh):
                re_idx = j
                break

        if re_idx is None:
            re_idx = min(e + 1, len(df) - 1)

        rs_list.append(rs)
        re_list.append(re_idx)

    seg_df["read_start_idx"] = rs_list
    seg_df["read_end_idx"] = re_list
    seg_df["read_start_time"] = df.loc[rs_list, "timestamp"].values
    seg_df["read_end_time"] = df.loc[re_list, "timestamp"].values
    seg_df["read_duration_h"] = (
        pd.to_datetime(seg_df["read_end_time"]) - pd.to_datetime(seg_df["read_start_time"])
    ).dt.total_seconds() / 3600.0
    return seg_df


def pair_cycles(seg_df: pd.DataFrame, max_gap_h: float) -> List[Dict[str, Optional[pd.Series]]]:
    """
    将 charge 后面的 discharge 配成一个 cycle（gap<=max_gap_h）。
    """
    cycles = []
    pending_charge: Optional[pd.Series] = None

    for _, seg in seg_df.iterrows():
        if seg["type"] == "charge":
            if pending_charge is not None:
                cycles.append({"charge": pending_charge, "discharge": None})
            pending_charge = seg
            continue

        # discharge
        if pending_charge is None:
            cycles.append({"charge": None, "discharge": seg})
            continue

        gap_h = (pd.to_datetime(seg["read_start_time"]) - pd.to_datetime(pending_charge["read_end_time"])).total_seconds() / 3600.0
        if gap_h <= max_gap_h:
            cycles.append({"charge": pending_charge, "discharge": seg})
            pending_charge = None
        else:
            cycles.append({"charge": pending_charge, "discharge": None})
            cycles.append({"charge": None, "discharge": seg})
            pending_charge = None

    if pending_charge is not None:
        cycles.append({"charge": pending_charge, "discharge": None})

    return cycles


# ========= Reporting =========
def point_row(df: pd.DataFrame, idx: int) -> Dict[str, object]:
    r = df.iloc[int(idx)]
    out = {
        "timestamp": r["timestamp"],
        "source_file": r.get("source_file", None),

        "ac_pos_kwh": r.get(AC_POS, np.nan),
        "ac_neg_kwh": r.get(AC_NEG, np.nan),
        "aux_pos_kwh": r.get(AUX_POS, np.nan),

        "line_p_kw": r.get(AC_P, np.nan),
        "dc_p_kw": r.get(DC_P, np.nan),
    }
    for c, k in [(VDC, "vdc_v"), (IDC, "idc_a"), (PCS_P, "pcs_active_kw"), (PCS_DAY_CHG, "pcs_day_charge_kwh"), (PCS_DAY_DIS, "pcs_day_discharge_kwh")]:
        if c in df.columns:
            out[k] = r.get(c, np.nan)
    return out


def choose_charge_std_hours(cfg: Config, charge_duration_h: float) -> float:
    if cfg.charge_std_hours != "auto":
        try:
            return float(cfg.charge_std_hours)
        except Exception:
            return 5.0
    return 2.5 if charge_duration_h <= cfg.auto_charge_cutoff_hours else 5.0


def summarize_cycles(df: pd.DataFrame, cycles: List[Dict[str, Optional[pd.Series]]], cfg: Config) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    返回：
    - cycle_summary: 每个 cycle 的统计
    - cycle_points: 四个边界点明细
    """
    summary_rows = []
    point_rows = []

    for i, cy in enumerate(cycles, start=1):
        ch, dis = cy["charge"], cy["discharge"]

        # 生成一个像你“1203-1204”那样的标签
        if ch is not None and dis is not None:
            label = f"{pd.Timestamp(ch['read_start_time']).strftime('%m%d')}-{pd.Timestamp(dis['read_end_time']).strftime('%m%d')}"
        elif dis is not None:
            label = f"unknown-{pd.Timestamp(dis['read_end_time']).strftime('%m%d')}"
        else:
            label = f"{pd.Timestamp(ch['read_start_time']).strftime('%m%d')}-unknown"

        row = {"cycle_index": i, "cycle_label": label}

        # 充电侧
        if ch is not None:
            ch_s_idx = int(ch["read_start_idx"])
            ch_e_idx = int(ch["read_end_idx"])
            ch_s = point_row(df, ch_s_idx)
            ch_e = point_row(df, ch_e_idx)

            row["charge_start"] = ch_s["timestamp"]
            row["charge_end"] = ch_e["timestamp"]
            active_h = ch.get("active_duration_h")
            row["charge_duration_h"] = float(active_h) if pd.notna(active_h) else (ch_e["timestamp"] - ch_s["timestamp"]).total_seconds() / 3600.0

            row["ac_charge_kwh"] = _energy_span(df, ch_s_idx, ch_e_idx, AC_POS, zero_run_reset=1)
            row["aux_charge_kwh"] = _energy_span(df, ch_s_idx, ch_e_idx, AUX_POS, zero_run_reset=1)

            row["charge_line_p_mean_kw"] = float(ch["line_p_mean_kw"])
            row["charge_line_p_min_kw"] = float(ch["line_p_min_kw"])
            row["charge_line_p_max_kw"] = float(ch["line_p_max_kw"])

            row["charge_vdc_min_v"] = float(ch.get("vdc_min_v", np.nan))
            row["charge_vdc_max_v"] = float(ch.get("vdc_max_v", np.nan))

            # 实际平均功率
            row["aux_charge_avg_kw_actual"] = row["aux_charge_kwh"] / row["charge_duration_h"] if row["charge_duration_h"] else np.nan
            # 现在标准列也用实际时长
            row["charge_std_hours"] = row["charge_duration_h"]
            row["aux_charge_avg_kw_std"] = row["aux_charge_avg_kw_actual"]

            # 点明细
            for stage, d in [("charge_start", ch_s), ("charge_end", ch_e)]:
                point_rows.append({"cycle_index": i, "cycle_label": label, "stage": stage, **d})
        else:
            row.update({
                "charge_start": pd.NaT, "charge_end": pd.NaT, "charge_duration_h": np.nan,
                "ac_charge_kwh": np.nan, "aux_charge_kwh": np.nan,
                "aux_charge_avg_kw_actual": np.nan, "aux_charge_avg_kw_std": np.nan,
                "charge_std_hours": np.nan
            })

        # 放电侧
        if dis is not None:
            dis_s_idx = int(dis["read_start_idx"])
            dis_e_idx = int(dis["read_end_idx"])
            dis_s = point_row(df, dis_s_idx)
            dis_e = point_row(df, dis_e_idx)

            row["discharge_start"] = dis_s["timestamp"]
            row["discharge_end"] = dis_e["timestamp"]
            active_h = dis.get("active_duration_h")
            row["discharge_duration_h"] = float(active_h) if pd.notna(active_h) else (dis_e["timestamp"] - dis_s["timestamp"]).total_seconds() / 3600.0

            row["ac_discharge_kwh"] = _energy_span(df, dis_s_idx, dis_e_idx, AC_NEG, zero_run_reset=1)
            row["aux_discharge_kwh"] = _energy_span(df, dis_s_idx, dis_e_idx, AUX_POS, zero_run_reset=1)

            row["discharge_line_p_mean_kw"] = float(dis["line_p_mean_kw"])
            row["discharge_line_p_min_kw"] = float(dis["line_p_min_kw"])
            row["discharge_line_p_max_kw"] = float(dis["line_p_max_kw"])

            row["discharge_vdc_min_v"] = float(dis.get("vdc_min_v", np.nan))
            row["discharge_vdc_max_v"] = float(dis.get("vdc_max_v", np.nan))

            row["aux_discharge_avg_kw_actual"] = row["aux_discharge_kwh"] / row["discharge_duration_h"] if row["discharge_duration_h"] else np.nan
            # 标准列也用实际时长
            row["aux_discharge_avg_kw_std"] = row["aux_discharge_avg_kw_actual"]

            for stage, d in [("discharge_start", dis_s), ("discharge_end", dis_e)]:
                point_rows.append({"cycle_index": i, "cycle_label": label, "stage": stage, **d})
        else:
            row.update({
                "discharge_start": pd.NaT, "discharge_end": pd.NaT, "discharge_duration_h": np.nan,
                "ac_discharge_kwh": np.nan, "aux_discharge_kwh": np.nan,
                "aux_discharge_avg_kw_actual": np.nan, "aux_discharge_avg_kw_std": np.nan
            })

        # 完整 cycle 指标
        if ch is not None and dis is not None:
            row["cycle_start"] = row["charge_start"]
            row["cycle_end"] = row["discharge_end"]
            row["cycle_duration_h"] = (row["cycle_end"] - row["cycle_start"]).total_seconds() / 3600.0
            row["idle_gap_h"] = (row["discharge_start"] - row["charge_end"]).total_seconds() / 3600.0

            # Excel式总辅助：从charge_start读数到discharge_end读数
            aux_total_kwh = (row.get("aux_charge_kwh") or 0) + (row.get("aux_discharge_kwh") or 0)
            row["aux_total_kwh"] = aux_total_kwh
            row["aux_total_avg_kw_actual"] = aux_total_kwh / row["cycle_duration_h"] if row["cycle_duration_h"] else np.nan

            # 总“标准”小时改为实际总时长
            row["cycle_std_hours"] = row["cycle_duration_h"]
            row["aux_total_avg_kw_std"] = row["aux_total_avg_kw_actual"]

            row["system_ee"] = row["ac_discharge_kwh"] / row["ac_charge_kwh"] if row["ac_charge_kwh"] else np.nan
            row["system_loss_kwh"] = row["ac_charge_kwh"] - row["ac_discharge_kwh"]

            row["aux_pct_of_charge"] = aux_total_kwh / row["ac_charge_kwh"] * 100.0 if row["ac_charge_kwh"] else np.nan
            row["aux_pct_of_loss"] = aux_total_kwh / row["system_loss_kwh"] * 100.0 if row["system_loss_kwh"] else np.nan

        else:
            row["cycle_start"] = row.get("discharge_start", row.get("charge_start"))
            row["cycle_end"] = row.get("discharge_end", row.get("charge_end"))
            row["cycle_duration_h"] = np.nan
            row["idle_gap_h"] = np.nan
            row["aux_total_kwh"] = np.nan
            row["aux_total_avg_kw_actual"] = np.nan
            row["aux_total_avg_kw_std"] = np.nan
            row["cycle_std_hours"] = np.nan
            row["system_ee"] = np.nan
            row["system_loss_kwh"] = np.nan
            row["aux_pct_of_charge"] = np.nan
            row["aux_pct_of_loss"] = np.nan

        summary_rows.append(row)

    cycle_summary = pd.DataFrame(summary_rows)
    cycle_points = pd.DataFrame(point_rows)

    return cycle_summary, cycle_points


def make_day_summary(cycle_summary: pd.DataFrame) -> pd.DataFrame:
    """
    额外提供：按 cycle_label 汇总（类似你“汇总”sheet的一部分）
    """
    df = cycle_summary.copy()
    df = df[df["system_ee"].notna()].copy()
    if df.empty:
        return pd.DataFrame()

    g = df.groupby("cycle_label", as_index=False).agg(
        cycles=("cycle_index", "count"),
        ac_charge_kwh=("ac_charge_kwh", "sum"),
        ac_discharge_kwh=("ac_discharge_kwh", "sum"),
        aux_total_kwh=("aux_total_kwh", "sum"),
        system_ee=("system_ee", "mean"),
        system_loss_kwh=("system_loss_kwh", "sum"),
        aux_pct_of_charge=("aux_pct_of_charge", "mean"),
        aux_pct_of_loss=("aux_pct_of_loss", "mean"),
        cycle_duration_h=("cycle_duration_h", "sum"),
    )
    g["aux_total_avg_kw_actual"] = g["aux_total_kwh"] / g["cycle_duration_h"]
    return g


def round_report(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    out = df.copy()
    round_cols = [
        "ac_charge_kwh", "ac_discharge_kwh", "system_ee",
        "aux_charge_kwh", "aux_discharge_kwh", "aux_total_kwh",
        "aux_charge_avg_kw_actual", "aux_discharge_avg_kw_actual", "aux_total_avg_kw_actual",
        "aux_charge_avg_kw_std", "aux_discharge_avg_kw_std", "aux_total_avg_kw_std",
        "charge_duration_h", "discharge_duration_h", "cycle_duration_h", "idle_gap_h",
        "system_loss_kwh", "aux_pct_of_charge", "aux_pct_of_loss",
        "charge_line_p_mean_kw", "discharge_line_p_mean_kw",
    ]
    for c in round_cols:
        if c in out.columns:
            out[c] = pd.to_numeric(out[c], errors="coerce").round(4)
    return out


def write_excel(
    output_path: str,
    cycle_summary: pd.DataFrame,
    cycle_points: pd.DataFrame,
    segments_debug: pd.DataFrame,
    file_index: pd.DataFrame,
    day_summary: pd.DataFrame,
) -> None:
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with pd.ExcelWriter(output_path, engine="xlsxwriter", datetime_format="yyyy-mm-dd hh:mm:ss") as writer:
        round_report(cycle_summary).to_excel(writer, sheet_name="cycle_summary", index=False)
        cycle_points.to_excel(writer, sheet_name="cycle_points", index=False)
        segments_debug.to_excel(writer, sheet_name="segments_debug", index=False)
        file_index.to_excel(writer, sheet_name="file_index", index=False)
        if day_summary is not None and not day_summary.empty:
            round_report(day_summary).to_excel(writer, sheet_name="day_summary", index=False)


# ========= HTML Reporting =========
def _fig_to_base64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    buf.seek(0)
    data = base64.b64encode(buf.read()).decode("ascii")
    buf.close()
    return f"data:image/png;base64,{data}"


def _bar_plot(df: pd.DataFrame, x_col: str, y_cols: List[str], labels: List[str], title: str) -> Optional[str]:
    try:
        import matplotlib.pyplot as plt  # type: ignore
    except ImportError:
        print("Warning: matplotlib not installed, HTML图表将跳过")
        return None

    df = df.copy()
    for c in y_cols:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=y_cols)
    if df.empty:
        return None

    x_vals = df[x_col].astype(str).tolist()
    x_pos = np.arange(len(x_vals))
    width = 0.4 / max(1, len(y_cols))

    fig, ax = plt.subplots(figsize=(8, 4))
    for i, (c, label) in enumerate(zip(y_cols, labels)):
        ax.bar(x_pos + (i - len(y_cols) / 2) * width * 1.2, df[c], width, label=label)

    ax.set_title(title)
    ax.set_xticks(x_pos)
    ax.set_xticklabels(x_vals, rotation=30, ha="right")
    ax.grid(True, axis="y", linestyle="--", alpha=0.5)
    ax.legend()
    fig.tight_layout()
    src = _fig_to_base64(fig)
    plt.close(fig)
    return src


def _line_plot(df: pd.DataFrame, x_col: str, y_cols: List[str], labels: List[str], title: str) -> Optional[str]:
    try:
        import matplotlib.pyplot as plt  # type: ignore
    except ImportError:
        print("Warning: matplotlib not installed, HTML图表将跳过")
        return None

    df = df.copy()
    for c in y_cols:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=y_cols)
    if df.empty:
        return None

    x_vals = df[x_col].astype(str).tolist()
    x_pos = np.arange(len(x_vals))

    fig, ax = plt.subplots(figsize=(8, 4))
    for c, label in zip(y_cols, labels):
        ax.plot(x_pos, df[c], marker="o", label=label)

    ax.set_title(title)
    ax.set_xticks(x_pos)
    ax.set_xticklabels(x_vals, rotation=30, ha="right")
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.legend()
    fig.tight_layout()
    src = _fig_to_base64(fig)
    plt.close(fig)
    return src


def generate_html_report(cfg: Config, cycle_summary: pd.DataFrame, day_summary: pd.DataFrame) -> None:
    """生成简易 HTML 报告，包含关键表格和图表。"""
    if cfg.output_html is None:
        return

    os.makedirs(os.path.dirname(cfg.output_html) or ".", exist_ok=True)

    cs = round_report(cycle_summary)
    ds = round_report(day_summary) if day_summary is not None else pd.DataFrame()

    full_cycles = cs[cs["system_ee"].notna()]
    key_stats = {
        "cycles": len(cs),
        "full_cycles": len(full_cycles),
        "avg_system_ee": round(full_cycles["system_ee"].mean(), 4) if not full_cycles.empty else None,
        "total_aux_kwh": round(full_cycles["aux_total_kwh"].sum(), 4) if "aux_total_kwh" in full_cycles else None,
    }

    # 图表
    energy_chart = None
    energy_line = None
    aux_chart = None
    if not full_cycles.empty:
        energy_chart = _bar_plot(
            full_cycles,
            "cycle_label",
            ["ac_charge_kwh", "ac_discharge_kwh"],
            ["AC charge kWh", "AC discharge kWh"],
            "Cycle energy",
        )
        energy_line = _line_plot(
            full_cycles,
            "cycle_label",
            ["ac_charge_kwh", "ac_discharge_kwh"],
            ["AC charge kWh", "AC discharge kWh"],
            "Cycle energy (trend)",
        )
        aux_chart = _bar_plot(
            full_cycles,
            "cycle_label",
            ["aux_total_avg_kw_actual"],
            ["Aux avg kW"],
            "Aux average power (actual)",
        )

    def _format_percent_columns(df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            return df
        df = df.copy()
        for c in df.columns:
            if not pd.api.types.is_numeric_dtype(df[c]):
                continue
            lower = c.lower()
            if "pct" in lower:
                df[c] = df[c].apply(lambda x: f"{x:.2f}%" if pd.notna(x) else "—")
            elif "ee" in lower:
                df[c] = df[c].apply(lambda x: f"{x * 100:.2f}%" if pd.notna(x) else "—")
        return df

    cs_display = _format_percent_columns(cs)
    ds_display = _format_percent_columns(ds)

    def _table_html(df: pd.DataFrame) -> str:
        if df is None or df.empty:
            return "<p>No data</p>"
        return df.to_html(index=False, border=0, classes="table table-sm", na_rep="—")

    avg_ee_card = f"{key_stats['avg_system_ee']*100:.2f}%" if key_stats["avg_system_ee"] is not None else "—"

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<title>Efficiency Report</title>
<style>
body {{ font-family: Arial, sans-serif; margin: 20px; }}
h1 {{ margin-bottom: 8px; }}
.section {{ margin-bottom: 32px; }}
.cards {{ display: flex; gap: 16px; flex-wrap: wrap; }}
.card {{ border: 1px solid #ddd; padding: 12px 16px; border-radius: 8px; min-width: 160px; }}
.table {{ border-collapse: collapse; width: 100%; }}
.table th, .table td {{ border: 1px solid #e5e5e5; padding: 6px 8px; text-align: left; }}
.table th {{ background: #f5f5f5; }}
img {{ max-width: 100%; height: auto; }}
</style>
</head>
<body>
<h1>Efficiency Report</h1>
<div class="cards">
  <div class="card"><b>Full cycles</b><div>{key_stats['full_cycles']}</div></div>
  <div class="card"><b>All cycles</b><div>{key_stats['cycles']}</div></div>
  <div class="card"><b>Avg system EE</b><div>{avg_ee_card}</div></div>
  <div class="card"><b>Total aux kWh</b><div>{key_stats['total_aux_kwh'] if key_stats['total_aux_kwh'] is not None else '—'}</div></div>
</div>

<div class="section">
  <h2>Cycle summary</h2>
  {_table_html(cs_display)}
</div>

<div class="section">
  <h2>Day summary</h2>
  {_table_html(ds_display)}
</div>

<div class="section">
  <h2>Charts</h2>
  {"<p>No charts</p>" if not (energy_chart or energy_line or aux_chart) else ""}
  {f'<div><h3>Energy (bar)</h3><img src=\"{energy_chart}\" /></div>' if energy_chart else ""}
  {f'<div><h3>Energy (trend)</h3><img src=\"{energy_line}\" /></div>' if energy_line else ""}
  {f'<div><h3>Aux average power</h3><img src=\"{aux_chart}\" /></div>' if aux_chart else ""}
</div>
</body>
</html>
"""
    with open(cfg.output_html, "w", encoding="utf-8") as f:
        f.write(html)


# ========= Main =========
def main():
    ap = argparse.ArgumentParser(description="从多个 table CSV 生成储能效率分析报告（Excel）。")
    ap.add_argument("--input_dir", required=True, help="包含多个 table CSV 的文件夹")
    ap.add_argument("--output", default=None, help="输出Excel路径（默认：input_dir/效率分析报告.xlsx）")
    ap.add_argument("--html_output", default=None, help="输出HTML路径（默认：和Excel同名，扩展名为 .html）")

    ap.add_argument("--power_threshold_kw", type=float, default=5.0)
    ap.add_argument("--min_segment_points", type=int, default=3)
    ap.add_argument("--merge_gap_hours", type=float, default=12.0, help="同向段之间小于该间隔视为中断→继续，进行合并")

    ap.add_argument("--dc_idle_threshold_kw", type=float, default=0.05)
    ap.add_argument("--idle_consecutive_points", type=int, default=10)

    ap.add_argument("--max_pair_gap_hours", type=float, default=12.0)

    ap.add_argument("--charge_std_hours", default="auto", help='标准充电小时数，默认 auto（2.5/5 自动），也可填数字如 "5"')
    ap.add_argument("--discharge_std_hours", type=float, default=4.5)
    ap.add_argument("--auto_charge_cutoff_hours", type=float, default=3.25)

    args = ap.parse_args()

    out = args.output or os.path.join(args.input_dir, "效率分析报告.xlsx")
    html_out = args.html_output or os.path.splitext(out)[0] + ".html"
    cfg = Config(
        input_dir=args.input_dir,
        output_xlsx=out,
        output_html=html_out,
        power_threshold_kw=args.power_threshold_kw,
        min_segment_points=args.min_segment_points,
        merge_gap_hours=args.merge_gap_hours,
        dc_idle_threshold_kw=args.dc_idle_threshold_kw,
        idle_consecutive_points=args.idle_consecutive_points,
        max_pair_gap_hours=args.max_pair_gap_hours,
        charge_std_hours=str(args.charge_std_hours),
        discharge_std_hours=args.discharge_std_hours,
        auto_charge_cutoff_hours=args.auto_charge_cutoff_hours,
    )

    df_all, file_index = load_tables_from_dir(cfg.input_dir)

    segments = detect_segments(df_all, AC_P, cfg.power_threshold_kw, cfg.min_segment_points)
    segments = merge_same_phase_segments(df_all, segments, cfg.merge_gap_hours, p_col=AC_P)
    segments = add_read_boundaries(df_all, segments, cfg.dc_idle_threshold_kw, cfg.idle_consecutive_points)

    cycles = pair_cycles(segments, cfg.max_pair_gap_hours)
    cycle_summary, cycle_points = summarize_cycles(df_all, cycles, cfg)

    # 只保留完整充放电 cycle 做主报表（与你“统计EE”的习惯一致）
    # 但 Excel 里仍会包含所有 cycle（含残段），你可自行筛选。
    day_summary = make_day_summary(cycle_summary)

    write_excel(cfg.output_xlsx, cycle_summary, cycle_points, segments, file_index, day_summary)
    generate_html_report(cfg, cycle_summary, day_summary)

    # 控制台提示
    full_cycles = int(cycle_summary["system_ee"].notna().sum())
    print(f"OK: 输出 {cfg.output_xlsx}")
    if cfg.output_html:
        print(f"OK: 输出 {cfg.output_html}")
    print(f"识别到 segments={len(segments)}，完整充放电 cycles={full_cycles}")


if __name__ == "__main__":
    main()
