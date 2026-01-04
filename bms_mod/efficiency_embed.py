# -*- coding: utf-8 -*-
"""
efficiency_embed.py

在 RackEye 报告中嵌入表计“系统效率”分析：
- 检测数据根目录下的 table CSV（如 20251203-001table_3.csv）
- 复用 efficiency_report.py 的逻辑计算充/放电能量、系统效率、辅助耗电
- 将表计周期与 RackEye 事件周期按时间近似（默认 ±15 分钟）匹配后输出卡片

若未检测到 table 文件，或缺少 efficiency_report，则保持默认不添加卡片。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import importlib
import importlib.util
import sys
import re
import shutil
import pandas as pd
import numpy as np

# 兼容两种命名：YYYYMMDD-001table_3.csv 与 1202table_25.csv（缺年份）
TABLE_PATTERN = re.compile(r"(\d{4}(?:\d{4})?(?:-\d{3})?table_\d+\.csv)$", re.IGNORECASE)
MATCH_TOLERANCE_MIN = 15.0  # RackEye 事件与表计时间的容忍偏差（分钟）

_LAST_EFF_ERR: Optional[str] = None


# --------- 基础工具 ---------
def _guess_dataset_root(cells_res: Optional[Dict[str, object]], aux_res: Optional[Dict[str, object]]) -> Optional[Path]:
    """尽力从 cells/aux 结果中推断数据根目录。"""
    for obj in (cells_res, aux_res):
        if not isinstance(obj, dict):
            continue
        root = obj.get("dataset_root")
        if root:
            return Path(root)
        folder = obj.get("cells_folder") or obj.get("aux_folder")
        if folder:
            try:
                return Path(folder).resolve().parent
            except Exception:
                continue
    return None


def _list_table_files(root: Path) -> List[Path]:
    return sorted([p for p in root.glob("*.csv") if TABLE_PATTERN.search(p.name)], key=lambda p: p.name.lower())


def _collect_extra_tables(cells_res: Optional[Dict[str, object]], aux_res: Optional[Dict[str, object]]) -> List[Path]:
    """从 cells/aux 结果中提取用户额外指定的表计 CSV 路径。"""
    paths: List[Path] = []
    for obj in (cells_res, aux_res):
        if not isinstance(obj, dict):
            continue
        extra = obj.get("extra_table_files")
        if isinstance(extra, (list, tuple)):
            for item in extra:
                try:
                    p = Path(item)
                except Exception:
                    continue
                if p.exists() and p.is_file():
                    paths.append(p.resolve())
    # 去重并保持顺序
    seen = set()
    uniq: List[Path] = []
    for p in paths:
        if p in seen:
            continue
        seen.add(p)
        uniq.append(p)
    return uniq


def _set_last_error(msg: Optional[str]) -> None:
    """记录最近一次效率分析错误，便于在卡片中展示。"""
    global _LAST_EFF_ERR
    _LAST_EFF_ERR = msg


def _get_last_error() -> Optional[str]:
    return _LAST_EFF_ERR


def _try_import_efficiency() -> Optional[object]:
    """尝试导入 efficiency_report 模块，记录失败原因以便回显。"""
    try:
        import efficiency_report as mod  # type: ignore
        _set_last_error(None)
        return mod
    except Exception as exc:
        _set_last_error(f"import efficiency_report failed: {exc}")

    here = Path(__file__).resolve()
    candidates: List[Path] = []
    for parent in here.parents:
        candidates.append(parent / "efficiency_report.py")
        candidates.append(parent / "efficiency" / "efficiency_report.py")

    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen or not candidate.exists():
            continue
        seen.add(candidate)
        try:
            spec = importlib.util.spec_from_file_location("efficiency_report_embed", candidate)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                sys.modules.setdefault("efficiency_report_embed", mod)
                spec.loader.exec_module(mod)  # type: ignore
                _set_last_error(None)
                return mod
        except Exception as exc:
            _set_last_error(f"load {candidate.name} failed: {exc}")
            continue
    return None


# --------- 表计计算与匹配 ---------
def _analyze_efficiency(root: Path, extra_tables: Optional[List[Path]] = None) -> Optional[Dict[str, object]]:
    _set_last_error(None)
    eff = _try_import_efficiency()
    if eff is None:
        return None
    tmpdir = None
    eff_root = root
    # 若用户额外指定表计文件，创建临时目录并软链/拷贝到一起分析
    extra_paths: List[Path] = [p for p in (extra_tables or []) if isinstance(p, Path) and p.exists() and p.is_file()]
    if extra_paths:
        try:
            import tempfile
            tmpdir = tempfile.TemporaryDirectory()
            eff_root = Path(tmpdir.name)
            # 链接原有表计文件
            for p in _list_table_files(root):
                target = eff_root / p.name
                try:
                    target.symlink_to(p)
                except Exception:
                    shutil.copy2(p, target)
            # 链接额外文件（若同名则跳过已有）
            for p in extra_paths:
                target = eff_root / p.name
                if target.exists():
                    continue
                try:
                    target.symlink_to(p)
                except Exception:
                    shutil.copy2(p, target)
        except Exception:
            eff_root = root
            tmpdir = None
    try:
        cfg = eff.Config(input_dir=str(eff_root), output_xlsx="", output_html=None)  # type: ignore
        # 若新版本支持 merge_same_phase_segments，则确保有合并间隔配置（默认 12h）
        if not hasattr(cfg, "merge_gap_hours"):
            try:
                cfg.merge_gap_hours = 12.0  # type: ignore
            except Exception:
                pass
        extra_names: List[str] = []
        try:
            extra_names = os.listdir(root)
        except Exception:
            extra_names = []
        # 额外包含表计所在目录的文件名（常带 YYYYMMDD 的 zip，可帮助推断年份）
        try:
            parent_lists = []
            for p in extra_paths:
                try:
                    parent_lists.extend(os.listdir(p.parent))
                except Exception:
                    continue
            if parent_lists:
                extra_names = extra_names + parent_lists
        except Exception:
            pass

        fallback_year = None
        if hasattr(eff, "_guess_fallback_year"):
            try:
                fallback_year = eff._guess_fallback_year(cfg.input_dir, extra_paths=extra_names)  # type: ignore
            except Exception:
                fallback_year = None
        df_all, file_index = eff.load_tables_from_dir(  # type: ignore
            cfg.input_dir,
            extra_filenames=extra_names,
            fallback_year=fallback_year,
        )
        segments = eff.detect_segments(df_all, eff.AC_P, cfg.power_threshold_kw, cfg.min_segment_points)  # type: ignore
        if hasattr(eff, "merge_same_phase_segments"):
            try:
                segments = eff.merge_same_phase_segments(df_all, segments, getattr(cfg, "merge_gap_hours", 12.0), p_col=eff.AC_P)  # type: ignore
            except Exception:
                pass
        segments = eff.add_read_boundaries(df_all, segments, cfg.dc_idle_threshold_kw, cfg.idle_consecutive_points)  # type: ignore
        cycles = eff.pair_cycles(segments, cfg.max_pair_gap_hours)  # type: ignore
        cycle_summary, cycle_points = eff.summarize_cycles(df_all, cycles, cfg)  # type: ignore
        day_summary = eff.make_day_summary(cycle_summary)  # type: ignore
        return {
            "cfg": cfg,
            "df_all": df_all,
            "file_index": file_index,
            "segments": segments,
            "cycles": cycles,
            "cycle_summary": cycle_summary,
            "cycle_points": cycle_points,
            "day_summary": day_summary,
        }
    except Exception as exc:
        _set_last_error(f"效率分析失败: {exc}")
        return None
    finally:
        if tmpdir is not None:
            try:
                tmpdir.cleanup()
            except Exception:
                pass


def _pair_events(ev: pd.DataFrame, kind: str) -> List[Tuple[pd.Timestamp, pd.Timestamp]]:
    """将 start/end 事件配成段。"""
    ev_kind = ev[ev["event_type"].str.lower() == f"{kind}_start"].copy()
    starts = sorted(pd.to_datetime(ev_kind["time"], errors="coerce").dropna().tolist())
    ev_end = ev[ev["event_type"].str.lower() == f"{kind}_end"].copy()
    ends = sorted(pd.to_datetime(ev_end["time"], errors="coerce").dropna().tolist())
    pairs: List[Tuple[pd.Timestamp, pd.Timestamp]] = []
    i = j = 0
    while i < len(starts) and j < len(ends):
        if starts[i] <= ends[j]:
            pairs.append((starts[i], ends[j]))
            i += 1
            j += 1
        else:
            j += 1
    return pairs


def _bms_cycles(events_df: Optional[pd.DataFrame], max_gap_h: float) -> List[Dict[str, object]]:
    """基于 RackEye 事件配对充→放周期。"""
    if events_df is None or not isinstance(events_df, pd.DataFrame) or len(events_df) == 0:
        return []
    ev = events_df.copy()
    ev["time"] = pd.to_datetime(ev["time"], errors="coerce")
    ev = ev.dropna(subset=["time"]).sort_values("time")
    seg_rows = []
    for kind in ("charge", "discharge"):
        for s, e in _pair_events(ev, kind):
            seg_rows.append({"type": kind, "start": s, "end": e})
    if not seg_rows:
        return []
    seg_df = pd.DataFrame(seg_rows).sort_values("start")
    cycles = []
    pending: Optional[Dict[str, pd.Timestamp]] = None
    cid = 1
    for _, seg in seg_df.iterrows():
        if seg["type"] == "charge":
            if pending is not None:
                cycles.append({"cycle_id": cid, "charge": pending, "discharge": None})
                cid += 1
            pending = {"start": seg["start"], "end": seg["end"]}
            continue
        # discharge
        if pending is None:
            cycles.append({"cycle_id": cid, "charge": None, "discharge": {"start": seg["start"], "end": seg["end"]}})
            cid += 1
            continue
        gap_h = (seg["start"] - pending["end"]).total_seconds() / 3600.0
        if gap_h <= max_gap_h:
            cycles.append({"cycle_id": cid, "charge": pending, "discharge": {"start": seg["start"], "end": seg["end"]}})
            cid += 1
            pending = None
        else:
            cycles.append({"cycle_id": cid, "charge": pending, "discharge": None})
            cid += 1
            cycles.append({"cycle_id": cid, "charge": None, "discharge": {"start": seg["start"], "end": seg["end"]}})
            cid += 1
            pending = None
    if pending is not None:
        cycles.append({"cycle_id": cid, "charge": pending, "discharge": None})
    return cycles


def _cycle_distance_minutes(bms_cycle: Dict[str, object], eff_row: pd.Series) -> Optional[float]:
    """返回匹配用的最小时间差（分钟）。"""
    times: List[float] = []
    for key in ("charge_start", "discharge_start"):
        b_seg = bms_cycle.get("charge" if key.startswith("charge") else "discharge")
        b_t = b_seg.get("start") if isinstance(b_seg, dict) else None
        e_t = eff_row.get(key)
        if pd.notna(b_t) and pd.notna(e_t):
            diff = abs((pd.to_datetime(e_t) - pd.to_datetime(b_t)).total_seconds()) / 60.0
            times.append(diff)
    if not times:
        return None
    return min(times)


def _time_offset_min(b_t: Optional[pd.Timestamp], e_t: Optional[pd.Timestamp]) -> Optional[float]:
    if b_t is None or pd.isna(b_t) or e_t is None or pd.isna(e_t):
        return None
    return (pd.to_datetime(e_t) - pd.to_datetime(b_t)).total_seconds() / 60.0


def _fmt_time(ts: object) -> str:
    if ts is None or pd.isna(ts):
        return "—"
    try:
        return pd.to_datetime(ts).strftime("%m-%d %H:%M")
    except Exception:
        return str(ts)


def _fmt_num(val: object, digits: int = 2, suffix: str = "") -> str:
    try:
        v = float(val)
        if not np.isfinite(v):
            return "—"
        return f"{v:.{digits}f}{suffix}"
    except Exception:
        return "—"


def _fmt_offset(val: Optional[float]) -> str:
    if val is None or not np.isfinite(val):
        return "—"
    sign = "+" if val >= 0 else "-"
    return f"{sign}{abs(val):.1f}"


def _fmt_duration_hm(hours_val: object) -> str:
    """将小时数格式化为“XhYm”。"""
    try:
        h = float(hours_val)
    except Exception:
        return "—"
    if not np.isfinite(h):
        return "—"
    total_min = int(round(h * 60))
    hh, mm = divmod(total_min, 60)
    return f"{hh}h{mm:02d}m"


def _build_matched_rows(bms_cycles: List[Dict[str, object]], eff_df: pd.DataFrame) -> List[Dict[str, str]]:
    """将表计周期与 RackEye 周期匹配并组织展示行。"""
    used: set[int] = set()
    rows: List[Dict[str, str]] = []
    for cyc in bms_cycles:
        best_idx = None
        best_dist = None
        for idx, row in eff_df.iterrows():
            if idx in used:
                continue
            dist = _cycle_distance_minutes(cyc, row)
            if dist is None or dist > MATCH_TOLERANCE_MIN:
                continue
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best_idx = idx
        eff_row = eff_df.loc[best_idx] if best_idx is not None else None
        if best_idx is not None:
            used.add(best_idx)
        charge_off = _fmt_offset(_time_offset_min(cyc.get("charge", {}).get("start") if cyc.get("charge") else None,
                                                  eff_row.get("charge_start") if eff_row is not None else None))
        dis_off = _fmt_offset(_time_offset_min(cyc.get("discharge", {}).get("start") if cyc.get("discharge") else None,
                                               eff_row.get("discharge_start") if eff_row is not None else None))
        rows.append({
            "cycle": f"{cyc.get('cycle_id')}",
            "rackeye_window": f"{_fmt_time(cyc.get('charge', {}).get('start') if cyc.get('charge') else None)}~{_fmt_time(cyc.get('charge', {}).get('end') if cyc.get('charge') else None)} / "
                              f"{_fmt_time(cyc.get('discharge', {}).get('start') if cyc.get('discharge') else None)}~{_fmt_time(cyc.get('discharge', {}).get('end') if cyc.get('discharge') else None)}",
            "eff_window": f"{_fmt_time(eff_row.get('charge_start') if eff_row is not None else None)}~{_fmt_time(eff_row.get('charge_end') if eff_row is not None else None)} / "
                          f"{_fmt_time(eff_row.get('discharge_start') if eff_row is not None else None)}~{_fmt_time(eff_row.get('discharge_end') if eff_row is not None else None)}",
            "offset": f"充{charge_off} | 放{dis_off}",
            "ac_charge": _fmt_num(eff_row.get("ac_charge_kwh")) if eff_row is not None else "—",
            "ac_discharge": _fmt_num(eff_row.get("ac_discharge_kwh")) if eff_row is not None else "—",
            "aux_charge": _fmt_num(eff_row.get("aux_charge_kwh")) if eff_row is not None else "—",
            "aux_charge_avg_kw": _fmt_num(eff_row.get("aux_charge_avg_kw_actual")) if eff_row is not None else "—",
            "aux_discharge": _fmt_num(eff_row.get("aux_discharge_kwh")) if eff_row is not None else "—",
            "aux_discharge_avg_kw": _fmt_num(eff_row.get("aux_discharge_avg_kw_actual")) if eff_row is not None else "—",
            "charge_duration_h": _fmt_duration_hm(eff_row.get("charge_duration_h")) if eff_row is not None else "—",
            "discharge_duration_h": _fmt_duration_hm(eff_row.get("discharge_duration_h")) if eff_row is not None else "—",
            "idle_gap_h": _fmt_duration_hm(eff_row.get("idle_gap_h")) if eff_row is not None else "—",
            "system_ee": _fmt_num(eff_row.get("system_ee") * 100.0 if eff_row is not None else None, digits=2, suffix="%"),
            "system_loss": _fmt_num(eff_row.get("system_loss_kwh") if eff_row is not None else None),
            "aux_pct_of_loss": _fmt_num(eff_row.get("aux_pct_of_loss") if eff_row is not None else None, digits=2, suffix="%"),
            "aux_total": _fmt_num(eff_row.get("aux_total_kwh") if eff_row is not None else None),
        })
    return rows


# --------- HTML 渲染 ---------
def _render_table(rows: List[Dict[str, str]], headers: List[Tuple[str, str]]) -> str:
    if not rows:
        return "<p class='note'>无匹配数据。</p>"
    ths = "".join(f"<th>{title}</th>" for key, title in headers)
    trs: List[str] = []
    for r in rows:
        tds = "".join(f"<td>{r.get(key, '—')}</td>" for key, _ in headers)
        trs.append(f"<tr>{tds}</tr>")
    return "<table class='eff-table'><thead><tr>" + ths + "</tr></thead><tbody>" + "".join(trs) + "</tbody></table>"


def render_efficiency_card(cells_res: Optional[Dict[str, object]], aux_res: Optional[Dict[str, object]]) -> Optional[str]:
    """生成“系统效率（表计）”卡片；若无表计数据则返回 None。"""
    root = _guess_dataset_root(cells_res, aux_res)
    if root is None or not root.exists():
        return None
    table_files = _list_table_files(root)
    extra_tables = _collect_extra_tables(cells_res, aux_res)
    table_files = table_files + [p for p in extra_tables if p not in table_files]
    if not table_files:
        return (
            "<div class='card'><h2>系统效率（表计）</h2>"
            "<p class='note'>未在数据根目录找到 table CSV（形如 20251203-001table_3.csv），已跳过表计效率。</p></div>"
        )
    eff_res = _analyze_efficiency(root, extra_tables=extra_tables)
    if eff_res is None:
        err = _get_last_error()
        detail = f"（原因：{err}）" if err else ""
        return "<div class='card'><h2>系统效率（表计）</h2><p class='note'>检测到 table 文件，但效率分析失败，未生成效率卡片。" + detail + "</p></div>"

    cycle_summary: pd.DataFrame = eff_res["cycle_summary"]
    bms_ev = None
    if isinstance(cells_res, dict):
        bms_ev = cells_res.get("events")
    if bms_ev is None and isinstance(aux_res, dict):
        bms_ev = aux_res.get("aux_events")
    bms_cycles = _bms_cycles(bms_ev, getattr(eff_res["cfg"], "max_pair_gap_hours", 12.0))
    rows = _build_matched_rows(bms_cycles, cycle_summary if isinstance(cycle_summary, pd.DataFrame) else pd.DataFrame())

    headers = [
        ("cycle", "RackEye 周期"),
        ("rackeye_window", "RackEye 充/放"),
        ("eff_window", "表计 充/放"),
        ("offset", "时间差(min)"),
        ("ac_charge", "AC充电(kWh)"),
        ("ac_discharge", "AC放电(kWh)"),
        ("system_ee", "系统EE"),
        ("aux_charge", "辅助充(kWh)"),
        ("aux_charge_avg_kw", "辅助充均功率(kW)"),
        ("aux_discharge", "辅助放(kWh)"),
        ("aux_discharge_avg_kw", "辅助放均功率(kW)"),
        ("charge_duration_h", "充电时长"),
        ("discharge_duration_h", "放电时长"),
        ("idle_gap_h", "静置时长"),
        ("system_loss", "系统损耗(kWh)"),
        ("aux_pct_of_loss", "辅助占损耗(%)"),
        ("aux_total", "辅助总电(kWh)"),
    ]
    html_parts = [
        "<div class='card'>",
        "<h2>系统效率（表计）</h2>",
        f"<p class='note'>检测到 {len(table_files)} 个 table 文件：{', '.join(p.name for p in table_files)}。"
        f" 按 RackEye 事件配对表计充放电周期（容忍 ±{MATCH_TOLERANCE_MIN:.0f} 分钟）。</p>",
        "<style>.eff-table{border-collapse:collapse;width:100%;font-size:12px;} .eff-table th,.eff-table td{border:1px solid #e5e5e5;padding:4px 6px;text-align:left;} .eff-table th{background:#f7f7f7;}</style>",
        _render_table(rows, headers),
    ]
    html_parts.append("</div>")
    return "".join(html_parts)
