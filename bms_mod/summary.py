from __future__ import annotations
from typing import Dict, Optional, Tuple, List, Any
from collections import deque
import os
import json as _json
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname
import pandas as pd
import numpy as np

try:  # openpyxl is required for Excel formatting; keep optional import resilient
    from openpyxl import load_workbook  # type: ignore
    from openpyxl.utils import get_column_letter  # type: ignore
    from openpyxl.styles import Font  # type: ignore
except Exception:  # pragma: no cover - openpyxl should exist but fail safe
    load_workbook = None  # type: ignore
    get_column_letter = None  # type: ignore
    Font = None  # type: ignore

from . import cycles as _cycles
from .legacy_cells_aux import classify_segment_operation, _approximate_power_level, _approximate_current_level
try:
    from . import legacy_temps as _lt
except Exception:  # pragma: no cover - tolerate missing optional module
    _lt = None
try:
    from . import efficiency_embed as _eff_embed
except Exception:  # pragma: no cover
    _eff_embed = None


def _safe_float(value) -> float:
    try:
        val = float(value)
        return val if np.isfinite(val) else float("nan")
    except Exception:
        return float("nan")


def _per_cell_voltage_snapshot(cells_res: Dict[str, object], ts: Optional[pd.Timestamp]) -> Optional[Dict[str, float]]:
    """Grab nearest per-cell voltage snapshot at a given timestamp from cells_res['data']."""
    if ts is None or not isinstance(cells_res, dict):
        return None
    try:
        df = cells_res.get("data")
        if not isinstance(df, pd.DataFrame) or "_Time" not in df.columns:
            return None
        df = df.copy()
        df["_Time"] = pd.to_datetime(df["_Time"], errors="coerce")
        df = df.dropna(subset=["_Time"])
        if df.empty:
            return None
        ts_ref = pd.to_datetime(ts)
        idx = (df["_Time"] - ts_ref).abs().idxmin()
        row = df.loc[idx]
        vals: Dict[str, float] = {}
        for col in df.columns:
            if col == "_Time":
                continue
            col_str = str(col)
            # 支持 V1/1/Cell1 等形式
            import re
            if re.search(r"(?:^|[^\\d])(\\d+)$", col_str) or col_str.upper().startswith("V"):
                try:
                    v = float(pd.to_numeric(row[col], errors="coerce"))
                    if pd.notna(v):
                        vals[col_str] = v
                except Exception:
                    continue
        return vals or None
    except Exception:
        return None


def _per_cell_temp_snapshot(aux_res: Optional[Dict[str, object]],
                            ts: Optional[pd.Timestamp],
                            dataset_root: Optional[str]) -> Optional[Dict[str, float]]:
    """Grab nearest per-cell temperature snapshot at a given timestamp."""
    if ts is None:
        return None

    # First try aux_data if其中包含温度列
    if isinstance(aux_res, dict):
        try:
            df = aux_res.get("aux_data")
            if isinstance(df, pd.DataFrame):
                df = df.copy()
                time_col = "_Time" if "_Time" in df.columns else ("Time" if "Time" in df.columns else None)
                if time_col:
                    df[time_col] = pd.to_datetime(df[time_col], errors="coerce")
                    df = df.dropna(subset=[time_col])
                    if not df.empty:
                        ts_ref = pd.to_datetime(ts)
                        idx = (df[time_col] - ts_ref).abs().idxmin()
                        row = df.loc[idx]
                        vals: Dict[str, float] = {}
                        for col in df.columns:
                            col_str = str(col)
                            if col_str.lower().startswith("temp") or col_str.upper().startswith("T"):
                                try:
                                    v = float(pd.to_numeric(row[col], errors="coerce"))
                                    if pd.notna(v):
                                        vals[f"Aux_{col_str}"] = v
                                except Exception:
                                    continue
                        if vals:
                            return vals
        except Exception:
            pass

    # Fallback: read temperature logs (Temp1/2/3Logs)
    root: Optional[Path] = None
    try:
        if dataset_root:
            root = Path(dataset_root)
    except Exception:
        root = None
    if root is None or not root.exists():
        try:
            if isinstance(aux_res, dict):
                aux_folder = aux_res.get("aux_folder")
                if aux_folder:
                    root = Path(aux_folder).resolve().parent
        except Exception:
            root = None
    if root is None or not root.exists():
        return None

    def _best_row_from_folder(folder: Path) -> Optional[pd.Series]:
        best = None
        best_delta = None
        if not folder.is_dir():
            return None
        for f in sorted(folder.glob("*.csv")):
            try:
                df = pd.read_csv(f, index_col=False)
                if "Time" not in df.columns and not isinstance(df.index, pd.RangeIndex):
                    # If pandas used first column as index, bring it back
                    df = df.reset_index()
            except Exception:
                continue
            # try detect time column
            time_col = None
            for cand in ("Time", "Timestamp", "_Time"):
                if cand in df.columns:
                    time_col = cand
                    break
            if time_col is None:
                # assume first column is time
                time_col = df.columns[0]
            try:
                df[time_col] = pd.to_datetime(df[time_col], errors="coerce")
                df = df.dropna(subset=[time_col])
                if df.empty:
                    continue
                ts_ref = pd.to_datetime(ts)
                idx = (df[time_col] - ts_ref).abs().idxmin()
                delta = abs((df.loc[idx, time_col] - ts_ref).total_seconds())
                if (best_delta is None) or (delta < best_delta):
                    best_delta = delta
                    best = df.loc[idx]
            except Exception:
                continue
        return best

    vals: Dict[str, float] = {}
    for sub in ("Temp1Logs", "Temp2Logs", "Temp3Logs"):
        row = _best_row_from_folder(root / sub)
        if row is None:
            continue
        prefix = sub.replace("Logs", "")
        for col in row.index:
            col_str = str(col)
            if col_str.lower().startswith("time"):
                continue
            try:
                v = float(pd.to_numeric(row[col], errors="coerce"))
                if pd.notna(v):
                    vals[f"{prefix}_{col_str}"] = v
            except Exception:
                continue
    return vals or None


def _hours_to_timedelta(value):
    try:
        return pd.to_timedelta(value, unit='h')
    except Exception:
        return pd.NaT


def _timedelta_to_hms(value) -> str:
    try:
        td = pd.to_timedelta(value, errors='coerce')
    except Exception:
        td = pd.NaT
    if pd.isna(td):
        return ''
    total_seconds = int(td.total_seconds())
    sign = '-' if total_seconds < 0 else ''
    total_seconds = abs(total_seconds)
    h = total_seconds // 3600
    m = (total_seconds % 3600) // 60
    s = total_seconds % 60
    return f"{sign}{h}:{m:02d}:{s:02d}"


def _dataset_root_guess(cells_res: Optional[dict], aux_res: Optional[dict]) -> Optional[str]:
    try:
        for obj in (cells_res, aux_res):
            if not isinstance(obj, dict):
                continue
            root = obj.get("dataset_root")
            if root:
                return os.path.abspath(root)
            folder = obj.get("cells_folder") or obj.get("aux_folder")
            if isinstance(folder, str) and folder:
                return os.path.abspath(os.path.join(folder, os.pardir))
    except Exception:
        return None
    return None


def _efficiency_summary(dataset_root: Optional[str],
                        cycle_count: Optional[int] = None,
                        cells_res: Optional[dict] = None,
                        aux_res: Optional[dict] = None) -> Dict[str, float]:
    """Best-effort meter-based efficiency summary from efficiency_report outputs.
    - 当存在多循环(sum)时做汇总（能量求和，效率均值）。
    - 当仅单循环分析时，优先匹配该循环的表计周期；若无匹配则回退到能量最大的表计周期。
    """
    out: Dict[str, float] = {}
    if _eff_embed is None or not dataset_root:
        return out
    extra_tables: List[Path] = []
    try:
        extra_tables = _eff_embed._collect_extra_tables(cells_res, aux_res)  # type: ignore
    except Exception:
        extra_tables = []
    try:
        res = _eff_embed._analyze_efficiency(Path(dataset_root), extra_tables=extra_tables)  # type: ignore
    except Exception:
        return out
    if not res:
        return out
    cs = res.get("cycle_summary")
    if cs is None or not isinstance(cs, pd.DataFrame) or cs.empty:
        return out
    df = cs.copy()
    df = df[pd.to_numeric(df.get("system_ee"), errors="coerce").notna()].copy()
    if df.empty:
        return out

    # sum 场景：能量求和，效率/功率/时长取均值
    if cycle_count is not None and cycle_count >= 2:
        def num(col):
            return pd.to_numeric(df.get(col), errors="coerce")
        out["ac_charge_kwh"] = float(num("ac_charge_kwh").sum())
        out["ac_discharge_kwh"] = float(num("ac_discharge_kwh").sum())
        out["system_ee_pct"] = float(num("system_ee").mean() * 100.0)
        out["aux_charge_kwh"] = float(num("aux_charge_kwh").sum())
        out["aux_charge_avg_kw"] = float(num("aux_charge_avg_kw_actual").mean())
        out["aux_discharge_kwh"] = float(num("aux_discharge_kwh").sum())
        out["aux_discharge_avg_kw"] = float(num("aux_discharge_avg_kw_actual").mean())
        out["charge_duration_h"] = float(num("charge_duration_h").mean())
        out["discharge_duration_h"] = float(num("discharge_duration_h").mean())
        out["idle_gap_h"] = float(num("idle_gap_h").mean())
        out["system_loss_kwh"] = float(num("system_loss_kwh").sum())
        out["aux_pct_of_loss"] = float(num("aux_pct_of_loss").mean())
        out["aux_total_kwh"] = float(num("aux_total_kwh").sum())
        return out

    # 单循环场景：优先基于事件匹配的表计周期
    eff_row = None
    try:
        bms_ev = None
        if isinstance(cells_res, dict):
            bms_ev = cells_res.get("events")
        if bms_ev is None and isinstance(aux_res, dict):
            bms_ev = aux_res.get("aux_events")
        if bms_ev is not None and hasattr(_eff_embed, "_bms_cycles") and hasattr(_eff_embed, "_cycle_distance_minutes"):
            eff_df = df.copy()
            # 确保时间列可比较
            for col in ("charge_start", "charge_end", "discharge_start", "discharge_end"):
                if col in eff_df.columns:
                    eff_df[col] = pd.to_datetime(eff_df[col], errors="coerce")
            bms_cycles = _eff_embed._bms_cycles(bms_ev, getattr(res.get("cfg"), "max_pair_gap_hours", 12.0))  # type: ignore
            tol = getattr(_eff_embed, "MATCH_TOLERANCE_MIN", 15.0)
            for cyc in bms_cycles:
                best_idx = None
                best_dist = None
                for idx, row in eff_df.iterrows():
                    dist = _eff_embed._cycle_distance_minutes(cyc, row)
                    if dist is None or dist > tol:
                        continue
                    if best_dist is None or dist < best_dist:
                        best_dist = dist
                        best_idx = idx
                if best_idx is not None:
                    eff_row = eff_df.loc[best_idx]
                    break
    except Exception:
        eff_row = None
    # 若未匹配到则放弃（不填表计数据）
    if eff_row is None:
        return out

    def _num(row, col):
        try:
            return float(pd.to_numeric(row.get(col), errors="coerce"))
        except Exception:
            return float("nan")

    out["ac_charge_kwh"] = _num(eff_row, "ac_charge_kwh")
    out["ac_discharge_kwh"] = _num(eff_row, "ac_discharge_kwh")
    out["system_ee_pct"] = _num(eff_row, "system_ee") * 100.0
    out["aux_charge_kwh"] = _num(eff_row, "aux_charge_kwh")
    out["aux_charge_avg_kw"] = _num(eff_row, "aux_charge_avg_kw_actual")
    out["aux_discharge_kwh"] = _num(eff_row, "aux_discharge_kwh")
    out["aux_discharge_avg_kw"] = _num(eff_row, "aux_discharge_avg_kw_actual")
    out["charge_duration_h"] = _num(eff_row, "charge_duration_h")
    out["discharge_duration_h"] = _num(eff_row, "discharge_duration_h")
    out["idle_gap_h"] = _num(eff_row, "idle_gap_h")
    out["system_loss_kwh"] = _num(eff_row, "system_loss_kwh")
    out["aux_pct_of_loss"] = _num(eff_row, "aux_pct_of_loss")
    out["aux_total_kwh"] = _num(eff_row, "aux_total_kwh")
    return out



def _rack_meta_from_stats(stats: Optional[dict]) -> Optional[Dict[str, float]]:
    if not isinstance(stats, dict):
        return None
    cell_count_val = stats.get('cell_cols')
    try:
        cell_count_int = int(cell_count_val)
    except (TypeError, ValueError):
        cell_count_int = 0
    if cell_count_int <= 0:
        return None
    per_cell_kwh = 3.0
    efficiency = 0.88
    total_discharge_kwh = cell_count_int * per_cell_kwh
    expected_charge_kwh = total_discharge_kwh / efficiency if efficiency else float('nan')
    return {
        'cell_count': float(cell_count_int),
        'per_cell_kwh': per_cell_kwh,
        'total_discharge_kwh': total_discharge_kwh,
        'expected_charge_kwh': expected_charge_kwh,
        'efficiency': efficiency,
    }


def _resolve_excel_hyperlink_target(excel_path: str, target: str) -> str:
    if not target:
        return ''
    try:
        sval = str(target).strip()
    except Exception:
        sval = ''
    if not sval:
        return ''
    low = sval.lower()
    if low.startswith('file://') or low.startswith('http://') or low.startswith('https://'):
        return sval
    if os.path.isabs(sval) or sval.startswith('\\'):
        return os.path.normpath(sval)
    base_dir = os.path.dirname(os.path.abspath(excel_path))
    resolved = os.path.normpath(os.path.join(base_dir, sval)) if base_dir else sval
    return resolved


def _extract_hyperlink_targets(excel_path: str, column_name: str, expected_count: int | None = None) -> List[str]:
    if not column_name or load_workbook is None:
        return []
    try:
        wb = load_workbook(excel_path, read_only=True, data_only=False)
        ws = wb.active
        header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), [])
        header = list(header_row)
        if column_name not in header:
            wb.close()
            return []
        col_idx = header.index(column_name) + 1
        targets: List[str] = []
        max_row = (expected_count + 1) if expected_count is not None else ws.max_row
        for row in ws.iter_rows(min_row=2, max_row=max_row, min_col=col_idx, max_col=col_idx, values_only=False):
            cell = row[0]
            target = ''
            hyperlink = getattr(cell, 'hyperlink', None)
            if hyperlink is not None:
                target = getattr(hyperlink, 'target', None) or getattr(hyperlink, 'location', '') or ''
            if not target:
                val = cell.value
                target = str(val).strip() if val is not None else ''
            targets.append(_resolve_excel_hyperlink_target(excel_path, target))
            if expected_count is not None and len(targets) >= expected_count:
                break
        if expected_count is not None and len(targets) < expected_count:
            targets.extend([''] * (expected_count - len(targets)))
        wb.close()
        return targets
    except Exception:
        return []


def _to_file_url(path: str) -> str:
    try:
        if not path:
            return ''
        s = str(path).strip()
        if not s:
            return ''
        if s.lower().startswith('file://'):
            return s
        abs_path = os.path.abspath(s)
        return 'file:///' + abs_path.replace('\\', '/')
    except Exception:
        return ''


def _file_url_to_path(url: str) -> str:
    try:
        if not url:
            return ''
        s = str(url).strip()
        if not s:
            return ''
        if s.lower().startswith('file://'):
            parsed = urlparse(s)
            raw_path = url2pathname(parsed.path or '')
            if parsed.netloc:
                netloc = url2pathname(parsed.netloc)
                if netloc:
                    raw_path = f"//{netloc}{raw_path}"
            return raw_path or ''
        return s
    except Exception:
        return str(url)


def _is_blank(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and np.isnan(value):
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _modernize_summary_df_cn(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return df.copy()
    out = df.copy()

    rename_pairs = {}
    if 'Report Link' in out.columns and '报告链接' not in out.columns:
        rename_pairs['Report Link'] = '报告链接'
    if 'Test Time' in out.columns and '测试时间' not in out.columns:
        rename_pairs['Test Time'] = '测试时间'
    if 'Average Temperature (°C)' in out.columns and '平均温度(°C)' not in out.columns:
        rename_pairs['Average Temperature (°C)'] = '平均温度(°C)'
    if 'Average Temperature (C)' in out.columns and '平均温度(°C)' not in out.columns:
        rename_pairs['Average Temperature (C)'] = '平均温度(°C)'
    if rename_pairs:
        out = out.rename(columns=rename_pairs)

    path_col = '报告链接路径'
    if path_col in out.columns:
        out[path_col] = out[path_col].fillna('').astype(str)
    else:
        base = out.get('报告链接')
        if base is not None:
            base_str = base.astype(str)
            mask = (
                base_str.str.contains(r"\.html?", case=False, na=False)
                | base_str.str.contains(os.sep, na=False, regex=False)
                | base_str.str.contains('file://', case=False, na=False)
            )
            out[path_col] = base_str.where(mask, '')
        else:
            out[path_col] = ''
    out[path_col] = out[path_col].fillna('').astype(str)

    seq_col = '功率段序列'
    if seq_col in out.columns:
        out[seq_col] = out[seq_col].fillna('').astype(str)
    else:
        out[seq_col] = ''

    abs_col = '报告绝对路径'
    if abs_col in out.columns:
        out[abs_col] = out[abs_col].fillna('').astype(str)
    else:
        out[abs_col] = ''

    out[abs_col] = out.apply(
        lambda row: _file_url_to_path(row.get(abs_col)) if not _is_blank(row.get(abs_col))
        else _file_url_to_path(row.get(path_col)),
        axis=1
    ).astype(str)
    out[path_col] = out.apply(
        lambda row: _to_file_url(row.get(abs_col)) if not _is_blank(row.get(abs_col))
        else _to_file_url(row.get(path_col)),
        axis=1
    ).astype(str)

    name_col = '报告名称'
    if name_col in out.columns:
        out[name_col] = out[name_col].fillna('').astype(str)
    else:
        out[name_col] = ''

    def _row_display_name(row):
        try:
            label = _link_display_value_cn_from_row(row)
        except Exception:
            label = ''
        if label:
            return str(label)
        raw_abs = row.get(abs_col, '')
        raw_link = row.get('报告链接', '')
        for candidate in (raw_abs, raw_link):
            if candidate and isinstance(candidate, str):
                base = os.path.basename(candidate.strip())
                if base:
                    return base
        return ''

    mask = out[name_col].apply(lambda x: not isinstance(x, str) or not x.strip())
    if mask.any():
        out.loc[mask, name_col] = out.loc[mask].apply(_row_display_name, axis=1)

    link_col = '报告链接'

    def _row_link_value(row):
        abs_val = row.get(abs_col) if abs_col in row.index else None
        if not _is_blank(abs_val):
            return str(abs_val)
        path_val = row.get(path_col) if path_col in row.index else None
        if not _is_blank(path_val):
            return str(path_val)
        existing = row.get(link_col, '') if link_col in row.index else ''
        if _is_blank(existing):
            return ''
        return str(existing)

    out[link_col] = out.apply(_row_link_value, axis=1).astype(str)

    drop_cols = ['报告链接路径', '报告绝对路径', '功率段序列',
                 'Report Link Path', 'Absolute Report Path', 'Power Segment Sequence']
    out = out.drop(columns=[col for col in drop_cols if col in out.columns], errors='ignore')

    # Energy (kWh) conversions
    if '总充电能量(kWh)' in out.columns:
        out['总充电能量(kWh)'] = pd.to_numeric(out['总充电能量(kWh)'], errors='coerce')
    if '总放电能量(kWh)' in out.columns:
        out['总放电能量(kWh)'] = pd.to_numeric(out['总放电能量(kWh)'], errors='coerce')
    if '总充电能量(kWh)' not in out.columns and '总充电能量(Wh)' in out.columns:
        out['总充电能量(kWh)'] = pd.to_numeric(out['总充电能量(Wh)'], errors='coerce') / 1000.0
    if '总放电能量(kWh)' not in out.columns and '总放电能量(Wh)' in out.columns:
        out['总放电能量(kWh)'] = pd.to_numeric(out['总放电能量(Wh)'], errors='coerce') / 1000.0

    # Efficiency columns as 0-1 decimals (displayed as % later)
    if '总容量效率(%)' in out.columns:
        out['总容量效率(%)'] = pd.to_numeric(out['总容量效率(%)'], errors='coerce')
    elif '总容量效率(0-1)' in out.columns:
        out['总容量效率(%)'] = pd.to_numeric(out['总容量效率(0-1)'], errors='coerce')
    if '总能量效率(%)' in out.columns:
        out['总能量效率(%)'] = pd.to_numeric(out['总能量效率(%)'], errors='coerce')
    elif '总能量效率(0-1)' in out.columns:
        out['总能量效率(%)'] = pd.to_numeric(out['总能量效率(0-1)'], errors='coerce')

    # Average power (kW)
    if '平均充电功率(kW)' in out.columns:
        out['平均充电功率(kW)'] = pd.to_numeric(out['平均充电功率(kW)'], errors='coerce')
    elif '充电功率(W)' in out.columns:
        out['平均充电功率(kW)'] = pd.to_numeric(out['充电功率(W)'], errors='coerce') / 1000.0
    if '平均放电功率(kW)' in out.columns:
        out['平均放电功率(kW)'] = pd.to_numeric(out['平均放电功率(kW)'], errors='coerce')
    elif '放电功率(W)' in out.columns:
        out['平均放电功率(kW)'] = pd.to_numeric(out['放电功率(W)'], errors='coerce') / 1000.0

    # Duration columns as timedeltas
    if '充电时长' in out.columns:
        out['充电时长'] = pd.to_timedelta(out['充电时长'], errors='coerce')
    elif '充电时间(h)' in out.columns:
        out['充电时长'] = pd.to_timedelta(out['充电时间(h)'], unit='h', errors='coerce')
    if '充电中断时长' in out.columns:
        out['充电中断时长'] = pd.to_timedelta(out['充电中断时长'], errors='coerce')
    if '放电时长' in out.columns:
        out['放电时长'] = pd.to_timedelta(out['放电时长'], errors='coerce')
    elif '放电时间(h)' in out.columns:
        out['放电时长'] = pd.to_timedelta(out['放电时间(h)'], unit='h', errors='coerce')
    if '放电中断时长' in out.columns:
        out['放电中断时长'] = pd.to_timedelta(out['放电中断时长'], errors='coerce')
    if '静置时长' in out.columns:
        out['静置时长'] = pd.to_timedelta(out['静置时长'], errors='coerce')

    # slope_dev columns -> mV/h
    slope_scale = 1000.0 * 3600.0
    if '全程_slope_dev_值(mV/h)' in out.columns:
        out['全程_slope_dev_值(mV/h)'] = pd.to_numeric(out['全程_slope_dev_值(mV/h)'], errors='coerce')
    elif '全程_slope_dev_值' in out.columns:
        out['全程_slope_dev_值(mV/h)'] = pd.to_numeric(out['全程_slope_dev_值'], errors='coerce') * slope_scale
    if '窗口_slope_dev_值(mV/h)' in out.columns:
        out['窗口_slope_dev_值(mV/h)'] = pd.to_numeric(out['窗口_slope_dev_值(mV/h)'], errors='coerce')
    elif '窗口_slope_dev_值' in out.columns:
        out['窗口_slope_dev_值(mV/h)'] = pd.to_numeric(out['窗口_slope_dev_值'], errors='coerce') * slope_scale

    # Dev columns numeric consistency
    for col in ['全程_deltaV_dev_值', '窗口_deltaV_dev_值', '全程_var_dev_值', '窗口_var_dev_值',
                '全程_z_score_值', '窗口_z_score_值']:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors='coerce')

    # Temperature + voltage columns numeric consistency
    for col in ['满充STD(V)', '放空STD(V)', '最高电压(V)', '最低电压(V)', '最大压差ΔV(V)',
                '压差高值(V)', '压差低值(V)', '最高温度(°C)', '最低温度(°C)',
                '最大温差(°C)', '温差热值(°C)', '温差冷值(°C)']:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors='coerce')

    if '电芯数量' in out.columns:
        out['电芯数量'] = pd.to_numeric(out['电芯数量'], errors='coerce')

    # Ensure key time columns are datetime
    time_cols = ['测试时间', '最高电压时间', '最低电压时间', '最高温度时间', '最低温度时间', '温差时间', '压差时间']
    for col in time_cols:
        if col in out.columns:
            out[col] = pd.to_datetime(out[col], errors='coerce')

    # Hyperlink column keep as string
    if '报告链接' in out.columns:
        out['报告链接'] = out['报告链接'].fillna('').astype(str)

    # Clean legacy columns no longer needed
    legacy_cols = [
        '总充电能量(Wh)', '总放电能量(Wh)', '充电功率(W)', '放电功率(W)',
        '充电时间(h)', '放电时间(h)', '总容量效率(0-1)', '总能量效率(0-1)',
        '全程_slope_dev_值', '窗口_slope_dev_值'
    ]
    out = out.drop(columns=[c for c in legacy_cols if c in out.columns], errors='ignore')

    return out


_PER_CELL_KWH = 3.0
_EXPECTED_CHARGE_EFF = 0.88
_MAX_POWER_DEN = 20


def _cell_count_from_cells_res(cells_res: Dict[str, object]) -> Optional[int]:
    if not isinstance(cells_res, dict):
        return None
    cell_cols = cells_res.get('cell_cols')
    if isinstance(cell_cols, (list, tuple)):
        try:
            cnt = int(len([c for c in cell_cols if c is not None]))
            if cnt > 0:
                return cnt
        except Exception:
            pass
    stats = cells_res.get('stats') if isinstance(cells_res.get('stats'), dict) else None
    if isinstance(stats, dict):
        for key in ('cell_count', 'cell_cols', 'cells'):
            val = stats.get(key)
            try:
                cnt = int(float(val))
                if cnt > 0:
                    return cnt
            except Exception:
                continue
    df = cells_res.get('cells_df')
    try:
        if hasattr(df, 'columns'):
            cnt = int(len(df.columns))
            if cnt > 0:
                return cnt
    except Exception:
        pass
    return None


def _cell_voltage_timeseries(cells_res: Dict[str, object]) -> Optional[pd.DataFrame]:
    try:
        cells_df = cells_res.get('cells_df') if isinstance(cells_res, dict) else None
        if not isinstance(cells_df, pd.DataFrame) or cells_df.empty:
            return None
        data_df = cells_res.get('data') if isinstance(cells_res, dict) else None
        time_series = None
        if isinstance(data_df, pd.DataFrame) and '_Time' in data_df.columns:
            ts = pd.to_datetime(data_df['_Time'], errors='coerce')
            time_series = pd.Series(ts.values, index=data_df.index)
        elif isinstance(cells_df.index, pd.Index):
            time_series = pd.Series(pd.to_datetime(cells_df.index, errors='coerce'), index=cells_df.index)
        if time_series is None:
            return None
        time_series = time_series.reindex(cells_df.index)
        mask = time_series.notna()
        if not mask.any():
            return None
        frame = cells_df.loc[mask].copy()
        frame = frame.apply(pd.to_numeric, errors='coerce')
        frame = frame.dropna(how='all')
        if frame.empty:
            return None
        times = pd.to_datetime(time_series.loc[mask], errors='coerce')
        mask_times = times.notna()
        if not mask_times.any():
            return None
        frame = frame.loc[mask_times]
        times = times.loc[mask_times]
        frame.index = times
        frame = frame.sort_index()
        return frame
    except Exception:
        return None


def _candidate_temperature_roots(cells_res: Dict[str, object],
                                 aux_res: Optional[Dict[str, object]],
                                 report_path: Optional[str]) -> List[str]:
    roots: List[str] = []

    def _push(path: Optional[str]) -> None:
        if not path:
            return
        try:
            ap = os.path.abspath(path)
        except Exception:
            return
        if not os.path.isdir(ap):
            return
        roots.append(ap)

    def _push_from_file(path: Optional[str]) -> None:
        if not path:
            return
        try:
            ap = os.path.abspath(path)
        except Exception:
            return
        current = os.path.dirname(ap)
        for _ in range(4):
            if not current or not os.path.isdir(current):
                break
            base = os.path.basename(current).lower()
            if base in {'cellvoltagelog', 'cellvoltagelogs', 'auxdatalog', 'auxdatalogs', 'temp1logs', 'temp2logs', 'temp3logs'}:
                _push(os.path.dirname(current))
            _push(current)
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent

    if isinstance(cells_res, dict):
        _push(cells_res.get('dataset_root'))
        folder = cells_res.get('cells_folder')
        if isinstance(folder, str) and folder:
            _push(os.path.join(folder, os.pardir))
        try:
            data_df = cells_res.get('data')
            if hasattr(data_df, 'get') and '_source_file' in data_df:
                first = next((v for v in data_df['_source_file'].dropna().tolist() if isinstance(v, str) and v.strip()), None)
                _push_from_file(first)
        except Exception:
            pass
        try:
            events_df = cells_res.get('events')
            if isinstance(events_df, pd.DataFrame) and 'source_file' in events_df.columns:
                first = next((v for v in events_df['source_file'] if isinstance(v, str) and v.strip()), None)
                _push_from_file(first)
        except Exception:
            pass
    if isinstance(aux_res, dict):
        _push(aux_res.get('dataset_root'))
        folder = aux_res.get('aux_folder')
        if isinstance(folder, str) and folder:
            _push(os.path.join(folder, os.pardir))
        try:
            aux_data = aux_res.get('aux_data')
            if hasattr(aux_data, 'get') and '_source_file' in aux_data:
                first = next((v for v in aux_data['_source_file'].dropna().tolist() if isinstance(v, str) and v.strip()), None)
                _push_from_file(first)
        except Exception:
            pass

    try:
        if report_path:
            cur = os.path.abspath(os.path.dirname(report_path))
            for _ in range(4):
                _push(cur)
                parent = os.path.dirname(cur)
                if parent == cur:
                    break
                cur = parent
    except Exception:
        pass

    seen: set[str] = set()
    ordered: List[str] = []
    for root in roots:
        if root not in seen:
            seen.add(root)
            ordered.append(root)
    return ordered


def _temperature_timeseries(cells_res: Dict[str, object],
                            aux_res: Optional[Dict[str, object]],
                            report_path: Optional[str]) -> Optional[pd.DataFrame]:
    def _manual_temp_frame(root: str) -> Optional[pd.DataFrame]:
        if _lt is None:
            return None
        try:
            if not root or not os.path.isdir(root):
                return None
            root_abs = os.path.abspath(root)
            dir_candidates: List[str] = []
            for name in os.listdir(root_abs):
                full = os.path.join(root_abs, name)
                if not os.path.isdir(full):
                    continue
                low = name.lower()
                if 'temp2' in low:
                    dir_candidates.append(full)
            frames_local: List[pd.DataFrame] = []
            for d in sorted(dir_candidates):
                csv_files = [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith('.csv')]
                if not csv_files:
                    continue
                for fp in sorted(csv_files):
                    try:
                        df_raw = _lt._read_csv(fp)
                    except Exception:
                        continue
                    df_shift, _ = _lt._maybe_shift_header_left(df_raw, manual_left=1, group_name='Temp2')
                    df_clean, _ = _lt._clean_dataframe_columns(df_shift)
                    ts, _, _, _ = _lt._build_time_series(df_clean, [fp], dt_sec=1.0)
                    df_clean['_Time'] = ts
                    df_clean = df_clean.sort_values('_Time').dropna(subset=['_Time'])
                    if df_clean.empty:
                        continue
                    df_can = _lt._canonize_temperature_columns(df_clean)
                    if df_can.empty:
                        continue
                    df_can = df_can.rename(columns=lambda c: c if c == '_Time' else f'Temp2_{c}')
                    for col in [c for c in df_can.columns if c != '_Time']:
                        df_can[col] = pd.to_numeric(df_can[col], errors='coerce') / 10.0
                    df_can = df_can.dropna(how='all', subset=[c for c in df_can.columns if c != '_Time'])
                    if df_can.empty:
                        continue
                    df_can = df_can.set_index(pd.to_datetime(df_can['_Time'], errors='coerce'))
                    df_can = df_can.drop(columns=['_Time'], errors='ignore')
                    df_can = df_can.sort_index()
                    frames_local.append(df_can)
            if not frames_local:
                return None
            df_all = pd.concat(frames_local, axis=0).sort_index()
            df_all = df_all[~df_all.index.duplicated(keep='last')]
            return df_all
        except Exception:
            return None

    try:
        aux_meta = aux_res.get('aux_meta') if isinstance(aux_res, dict) and isinstance(aux_res.get('aux_meta'), dict) else None
    except Exception:
        aux_meta = None
    roots = _candidate_temperature_roots(cells_res, aux_res, report_path)
    roots.append(None)  # final fallback to legacy search paths
    temps_groups: Dict[str, pd.DataFrame] = {}
    for root in roots:
        try:
            temps_groups = _cycles._load_temp_groups_best_effort(hint_root=root, aux_meta=aux_meta)
        except Exception:
            temps_groups = {}
        if temps_groups:
            break
    frames: List[pd.DataFrame] = []
    if temps_groups:
        preferred: List[Tuple[str, pd.DataFrame]] = []
        others: List[Tuple[str, pd.DataFrame]] = []
        for group_name, df in temps_groups.items():
            if isinstance(group_name, str) and group_name.lower().startswith('temp2'):
                preferred.append((group_name, df))
            else:
                others.append((group_name, df))
        ordered_groups = preferred if preferred else others
        for group_name, df in ordered_groups:
            if not isinstance(df, pd.DataFrame) or df.empty:
                continue
            g = df.copy()
            time_col = '_Time' if '_Time' in g.columns else None
            if time_col is None:
                continue
            g[time_col] = pd.to_datetime(g[time_col], errors='coerce')
            g = g.dropna(subset=[time_col]).set_index(time_col).sort_index()
            if g.empty:
                continue
            rename_map: Dict[str, str] = {}
            for col in g.columns:
                clean = str(col).strip()
                if not clean:
                    continue
                rename_map[col] = f"{group_name}_{clean}" if group_name else clean
            g = g.rename(columns=rename_map)
            g = g.apply(pd.to_numeric, errors='coerce')
            g = g.dropna(how='all')
            if g.empty:
                continue
            frames.append(g)
    if not frames:
        for root in roots:
            manual = _manual_temp_frame(root) if root else None
            if manual is not None and not manual.empty:
                frames.append(manual)
                break
    if not frames:
        return None
    try:
        combined = pd.concat(frames, axis=1, join='outer').sort_index().apply(pd.to_numeric, errors='coerce')
        combined = combined.dropna(how='all')
        if combined.empty:
            return None
        return combined
    except Exception:
        return None


def _charge_temperature_stats(cells_res: Dict[str, object],
                              aux_res: Optional[Dict[str, object]],
                              report_path: Optional[str]) -> List[Dict[str, object]]:
    """Per-charge temperature stats: segment avg, end avg/max, end max channel."""
    try:
        events = cells_res.get("events") if isinstance(cells_res, dict) else None
        tseries = _time_series_from_cells(cells_res)
        if events is None or tseries is None:
            return []
        temp_frame = _temperature_timeseries(cells_res, aux_res, report_path)
        if temp_frame is None or temp_frame.empty:
            return []
        temp_frame = temp_frame.copy().sort_index()
        ch_segs = _cycles._pair_event_segments_indexed(tseries, events, "charge")
        results: List[Dict[str, object]] = []
        for i0, i1 in ch_segs:
            try:
                start_ts = pd.to_datetime(tseries.iloc[int(i0)], errors="coerce")
                end_ts = pd.to_datetime(tseries.iloc[int(i1)], errors="coerce")
                if pd.isna(start_ts) or pd.isna(end_ts):
                    continue
                window = temp_frame.loc[(temp_frame.index >= start_ts) & (temp_frame.index <= end_ts)]
                if window.empty:
                    continue
                window = window.apply(pd.to_numeric, errors="coerce")
                row_mean = window.mean(axis=1, skipna=True)
                avg_seg = float(np.nanmean(row_mean.to_numpy(dtype=float)))
                end_row = window.iloc[-1]
                end_arr = end_row.to_numpy(dtype=float)
                end_avg = float(np.nanmean(end_arr))
                finite_end = end_arr[np.isfinite(end_arr)]
                end_max = float(np.nanmax(finite_end)) if finite_end.size else float("nan")
                max_cell = ""
                try:
                    max_cell = str(end_row.idxmax())
                except Exception:
                    max_cell = ""
                results.append(
                    {
                        "avg": avg_seg,
                        "end_avg": end_avg,
                        "end_max": end_max,
                        "end_max_cell": max_cell,
                    }
                )
            except Exception:
                continue
        return results
    except Exception:
        return []


def _cells_voltage_snapshot_from_frame(frame: Optional[pd.DataFrame], timestamp, prefer_first_duplicate: bool = False) -> Optional[pd.Series]:
    if frame is None or frame.empty:
        return None
    try:
        ts = pd.to_datetime(timestamp, errors='coerce')
    except Exception:
        return None
    if pd.isna(ts):
        return None
    idx = frame.index
    if idx.empty:
        return None
    try:
        # 优先取目标时间之前的最后一个采样，避免使用与事件时间相同的重复测点
        lt_mask = idx < ts
        if np.any(lt_mask):
            pos = np.flatnonzero(lt_mask)[-1]
            if prefer_first_duplicate:
                base_ts = idx[pos]
                while pos > 0 and idx[pos - 1] == base_ts:
                    pos -= 1
            return frame.iloc[int(pos)]
        ge_mask = idx >= ts
        if np.any(ge_mask):
            pos = np.flatnonzero(ge_mask)[0]
            # 如果不存在更早的点，则使用第一个可用点（可能恰好等于事件时刻）
            return frame.iloc[int(pos)]
    except Exception:
        pass
    return frame.iloc[-1] if len(frame) else None


def _format_cell_voltage_snapshot(snapshot: Optional[pd.Series]) -> Optional[str]:
    if snapshot is None:
        return None
    try:
        payload: Dict[str, Optional[float]] = {}
        for col in snapshot.index:
            val = snapshot[col]
            if pd.isna(val):
                payload[str(col)] = None
            else:
                payload[str(col)] = round(float(val), 4)
        if not payload:
            return None
        return _json.dumps(payload, ensure_ascii=False)
    except Exception:
        return None


def _phase_end_snapshot_columns(frame: Optional[pd.DataFrame],
                                seg_df: pd.DataFrame,
                                events_df: Optional[pd.DataFrame],
                                charge_fmt: str,
                                discharge_fmt: str,
                                charge_time_fmt: str,
                                discharge_time_fmt: str,
                                max_slots: int = 2) -> Tuple[Dict[str, Optional[str]], Dict[str, Optional[pd.Timestamp]]]:
    value_columns: Dict[str, Optional[str]] = {}
    time_columns: Dict[str, Optional[pd.Timestamp]] = {}
    for i in range(max_slots):
        value_columns[charge_fmt.format(i + 1)] = None
        value_columns[discharge_fmt.format(i + 1)] = None
        time_columns[charge_time_fmt.format(i + 1)] = None
        time_columns[discharge_time_fmt.format(i + 1)] = None
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        return value_columns, time_columns

    slots: List[Dict[str, Optional[object]]] = [
        {'charge': None, 'charge_time': None, 'discharge': None, 'discharge_time': None}
        for _ in range(max_slots)
    ]
    used_times = {
        'charge': set(),
        'discharge': set(),
    }
    primary_times: Dict[str, List[pd.Timestamp]] = {'charge': [], 'discharge': []}
    secondary_times: Dict[str, List[pd.Timestamp]] = {'charge': [], 'discharge': []}

    def _append_time(bucket: Dict[str, List[pd.Timestamp]], kind: str, value) -> None:
        if kind not in bucket:
            return
        try:
            ts_dt = pd.to_datetime(value, errors='coerce')
        except Exception:
            return
        if pd.isna(ts_dt):
            return
        bucket[kind].append(ts_dt)

    def _assign(kind: str, ts, preferred_idx: Optional[int] = None) -> bool:
        if ts is None:
            return False
        try:
            ts_dt = pd.to_datetime(ts, errors='coerce')
        except Exception:
            return False
        if pd.isna(ts_dt):
            return False
        used = used_times.setdefault(kind, set())
        if ts_dt in used:
            return False
        formatted = _format_cell_voltage_snapshot(
            _cells_voltage_snapshot_from_frame(
                frame,
                ts_dt,
                prefer_first_duplicate=(kind == 'charge'),
            )
        )
        if not formatted:
            return False
        used.add(ts_dt)
        target_idx = preferred_idx
        if target_idx is None:
            if kind == 'charge':
                for idx, slot in enumerate(slots):
                    if slot['charge'] is None:
                        target_idx = idx
                        break
            else:
                for idx, slot in enumerate(slots):
                    if slot['discharge'] is None:
                        target_idx = idx
                        break
        if target_idx is None or target_idx >= max_slots:
            return False
        slots[target_idx][kind] = formatted
        slots[target_idx][f'{kind}_time'] = ts_dt
        return True

    if isinstance(seg_df, pd.DataFrame) and not seg_df.empty:
        seg_work = seg_df[seg_df['type'].isin(['charge', 'discharge'])].copy()
        if not seg_work.empty:
            seg_work['end_dt'] = pd.to_datetime(seg_work.get('end'), errors='coerce')
            seg_work = seg_work[seg_work['end_dt'].notna()]
            for _, seg in seg_work.iterrows():
                seg_type = str(seg.get('type') or '').strip().lower()
                _append_time(secondary_times, seg_type, seg.get('end_dt'))

    if isinstance(events_df, pd.DataFrame) and not events_df.empty:
        ev = events_df[events_df['event_type'].isin(['charge_end', 'discharge_end'])].copy()
        ev['time_dt'] = pd.to_datetime(ev.get('time'), errors='coerce')
        ev = ev.dropna(subset=['time_dt']).sort_values('time_dt')
        for _, row in ev.iterrows():
            kind = 'charge' if row['event_type'] == 'charge_end' else 'discharge'
            _append_time(primary_times, kind, row['time_dt'])

    def _unique_sorted(seq: List[pd.Timestamp], exclude: Optional[set[pd.Timestamp]] = None) -> List[pd.Timestamp]:
        if not seq:
            return []
        base_exclude = exclude or set()
        out: List[pd.Timestamp] = []
        seen = set(base_exclude)
        for ts in sorted(seq):
            if ts in seen:
                continue
            out.append(ts)
            seen.add(ts)
        return out

    primary_sorted = {kind: _unique_sorted(primary_times[kind]) for kind in primary_times}
    secondary_sorted = {}
    for kind in secondary_times:
        primary_set = set(primary_sorted.get(kind, []))
        secondary_sorted[kind] = _unique_sorted(secondary_times[kind], exclude=primary_set)

    expected_counts = {}
    for kind in ('charge', 'discharge'):
        total_available = len(primary_sorted.get(kind, [])) + len(secondary_sorted.get(kind, []))
        expected_counts[kind] = min(max_slots, total_available)

    assigned_counts = {'charge': 0, 'discharge': 0}
    for kind in ('charge', 'discharge'):
        for ts in primary_sorted.get(kind, []):
            if assigned_counts[kind] >= max_slots:
                break
            if _assign(kind, ts):
                assigned_counts[kind] += 1
    for kind in ('charge', 'discharge'):
        if assigned_counts[kind] >= max_slots:
            continue
        for ts in secondary_sorted.get(kind, []):
            if assigned_counts[kind] >= max_slots:
                break
            if _assign(kind, ts):
                assigned_counts[kind] += 1

    if not frame.empty:
        ordered_index = frame.index.sort_values()
        desc_index = ordered_index[::-1]
        for idx in range(max_slots):
            if idx >= expected_counts.get('charge', 0):
                continue
            if slots[idx]['charge'] is None:
                for ts in desc_index:
                    if ts not in used_times['charge']:
                        _assign('charge', ts, preferred_idx=idx)
                        break
        for idx in range(max_slots):
            if idx >= expected_counts.get('discharge', 0):
                continue
            if slots[idx]['discharge'] is None:
                for ts in ordered_index:
                    if ts not in used_times['discharge']:
                        _assign('discharge', ts, preferred_idx=idx)
                        break

    for idx in range(max_slots):
        value_columns[charge_fmt.format(idx + 1)] = slots[idx]['charge']
        value_columns[discharge_fmt.format(idx + 1)] = slots[idx]['discharge']
        time_columns[charge_time_fmt.format(idx + 1)] = slots[idx]['charge_time']
        time_columns[discharge_time_fmt.format(idx + 1)] = slots[idx]['discharge_time']
    return value_columns, time_columns


def _phase_end_voltage_columns(cells_res: Dict[str, object],
                               seg_df: pd.DataFrame,
                               charge_fmt: str,
                               discharge_fmt: str,
                               max_slots: int = 2) -> Dict[str, Optional[str]]:
    frame = _cell_voltage_timeseries(cells_res)
    events_df = cells_res.get('events') if isinstance(cells_res, dict) else None
    return _phase_end_snapshot_columns(
        frame,
        seg_df,
        events_df,
        charge_fmt,
        discharge_fmt,
        '充电结束时间#{}',
        '放电结束时间#{}',
        max_slots=max_slots
    )


def _phase_end_temperature_columns(cells_res: Dict[str, object],
                                   aux_res: Optional[Dict[str, object]],
                                   seg_df: pd.DataFrame,
                                   charge_fmt: str,
                                   discharge_fmt: str,
                                   max_slots: int = 2,
                                   report_path: Optional[str] = None) -> Dict[str, Optional[str]]:
    frame = _temperature_timeseries(cells_res, aux_res, report_path)
    events_df = cells_res.get('events') if isinstance(cells_res, dict) else None
    return _phase_end_snapshot_columns(
        frame,
        seg_df,
        events_df,
        charge_fmt,
        discharge_fmt,
        '充电结束时间#{}',
        '放电结束时间#{}',
        max_slots=max_slots
    )


def _format_hybrid_soc_snapshot(values: Optional[Dict[object, object]]) -> Optional[str]:
    if not isinstance(values, dict) or not values:
        return None
    payload: Dict[str, Optional[float]] = {}
    for key, val in values.items():
        k = str(key)
        if not k:
            continue
        try:
            v = float(val)
        except Exception:
            continue
        payload[k] = round(v, 3) if np.isfinite(v) else None
    if not payload:
        return None
    try:
        return _json.dumps(payload, ensure_ascii=False)
    except Exception:
        return None


def _hybrid_soc_snapshot_from_meta(hybrid_meta: Optional[Dict[str, object]]) -> Tuple[Optional[Dict[str, object]], Optional[pd.Timestamp]]:
    if not isinstance(hybrid_meta, dict):
        return None, None
    snap = hybrid_meta.get("hybrid_soc_snapshot")
    if not isinstance(snap, dict):
        return None, None
    values = snap.get("values") if isinstance(snap.get("values"), dict) else None
    if values is None:
        values = {k: v for k, v in snap.items() if k not in {"time", "sample_times"}}
    eval_time = None
    if "time" in snap:
        eval_time = pd.to_datetime(snap.get("time"), errors="coerce")
        if eval_time is not None and pd.isna(eval_time):
            eval_time = None
    if eval_time is None and isinstance(snap.get("sample_times"), dict):
        try:
            first_ts = next(iter(snap["sample_times"].values()))
        except Exception:
            first_ts = None
        if first_ts is not None:
            eval_time = pd.to_datetime(first_ts, errors="coerce")
            if eval_time is not None and pd.isna(eval_time):
                eval_time = None
    return values, eval_time


def _expected_power_base(cell_count: Optional[int], phase: str) -> Optional[float]:
    if cell_count is None or cell_count <= 0:
        return None
    total_discharge = float(cell_count) * _PER_CELL_KWH
    if phase == 'charge':
        eff = _EXPECTED_CHARGE_EFF
        if eff:
            return total_discharge / eff
        return None
    if phase == 'discharge':
        return total_discharge
    return None


def _best_power_fraction(power_kw: Optional[float], phase: str, cell_count: Optional[int]) -> Optional[int]:
    try:
        power_val = float(power_kw)
    except Exception:
        return None
    if not np.isfinite(power_val) or power_val <= 0:
        return None
    base = _expected_power_base(cell_count, phase)
    if base is None or not np.isfinite(base) or base <= 0:
        return None
    best_den: Optional[int] = None
    best_err: Optional[float] = None
    for denom in range(1, _MAX_POWER_DEN + 1):
        approx = base / denom
        if approx <= 0:
            continue
        err = abs(approx - power_val)
        if best_err is None or err < best_err:
            best_err = err
            best_den = denom
    return int(best_den) if best_den is not None else None


def _format_month_day_cn(value) -> str:
    try:
        ts = pd.to_datetime(value)
    except Exception:
        return ''
    if pd.isna(ts):
        return ''
    return f"{ts.month}月{ts.day}日"


def _phase_fraction_text_cn(denom: Optional[int], phase_suffix: str, mode: str = 'power') -> str:
    if mode == 'current':
        if denom is None:
            return f"c{phase_suffix}"
        frac = '1' if denom == 1 else f'1/{denom}'
        return f"{frac} c{phase_suffix}"
    if denom is None:
        return f"p{phase_suffix}"
    return f"1/{denom} p{phase_suffix}"


def _segment_power_sequence(seg_df: Optional[pd.DataFrame],
                            aux_res: Optional[Dict[str, object]] = None,
                            rack_meta: Optional[Dict[str, float]] = None) -> list[dict]:
    sequence: list[dict] = []
    if not isinstance(seg_df, pd.DataFrame) or len(seg_df) == 0:
        return sequence
    seg = seg_df.copy()
    if 'start' in seg.columns:
        seg['start'] = pd.to_datetime(seg.get('start'), errors='coerce')
        seg = seg.sort_values('start')

    aux_df = None
    aux_times: Optional[pd.Series] = None
    i_col = None
    v_col = None
    if isinstance(aux_res, dict):
        aux_df = aux_res.get("aux_data")
        meta = aux_res.get("aux_meta", {}) or {}
        i_col = meta.get("current_col")
        v_col = meta.get("voltage_col") or meta.get("voltage_col".replace(" ", "")) if isinstance(meta.get("voltage_col"), str) else meta.get("voltage_col")
        if isinstance(aux_df, pd.DataFrame) and "_Time" in aux_df.columns:
            aux_times = pd.to_datetime(aux_df["_Time"], errors="coerce")

    def _sample_power_current(start: pd.Timestamp, end: pd.Timestamp) -> tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
        if aux_df is None or aux_times is None or i_col is None or i_col not in aux_df.columns:
            return (None, None, None, None)
        mask = (aux_times >= pd.to_datetime(start)) & (aux_times <= pd.to_datetime(end))
        sub = aux_df.loc[mask]
        if sub.empty:
            return (None, None, None, None)
        # 仅使用有效负载样本（|I|>5A，|P|>1kW）并抽取 3~5 个点：段首/段中/段尾
        valid = sub.copy()
        valid["_I"] = pd.to_numeric(valid[i_col], errors="coerce")
        valid["_V"] = pd.to_numeric(valid[v_col], errors="coerce") if v_col and v_col in valid.columns else np.nan
        valid = valid[valid["_I"].abs() > 5]
        if valid.empty:
            return (None, None, None, None)
        valid["_P"] = (valid["_I"] * valid["_V"]) / 1000.0 if "_V" in valid.columns else np.nan
        valid = valid[(valid["_P"].abs() > 1) | valid["_P"].isna()]
        if valid.empty:
            return (None, None, None, None)
        idxs = np.linspace(0, len(valid) - 1, num=min(5, len(valid)), dtype=int)
        samples = valid.iloc[idxs]
        cur_abs = samples["_I"].abs().dropna()
        pow_abs = samples["_P"].abs().dropna() if "_P" in samples.columns else pd.Series(dtype=float)
        median_i = float(cur_abs.median()) if len(cur_abs) else None
        median_p = float(pow_abs.median()) if len(pow_abs) else None
        def _rel_range(s: pd.Series) -> Optional[float]:
            if s is None or len(s) < 2:
                return None
            med = float(s.median())
            if not np.isfinite(med) or med <= 0:
                return None
            return float((s.max() - s.min()) / med)
        rel_p = _rel_range(pow_abs) if len(pow_abs) else None
        rel_i = _rel_range(cur_abs) if len(cur_abs) else None
        return (median_p, median_i, rel_p, rel_i)

    for _, row in seg.iterrows():
        seg_type = str(row.get('type', '')).lower().strip()
        if seg_type not in ('charge', 'discharge'):
            continue
        try:
            duration_s = float(row.get('duration_s', float('nan')))
        except Exception:
            duration_s = float('nan')
        try:
            energy_Wh = float(row.get('energy_Wh', float('nan')))
        except Exception:
            energy_Wh = float('nan')
        # 默认值：用能量/时长推平均功率，avg_I_A 推平均电流
        avg_kw = float('nan')
        avg_current = float('nan')
        if np.isfinite(duration_s) and duration_s > 1:
            hours = duration_s / 3600.0
            if hours > 0:
                avg_kw = energy_Wh / hours / 1000.0 if np.isfinite(energy_Wh) else float('nan')
        try:
            avg_I = float(row.get('avg_I_A', float('nan')))
            if np.isfinite(avg_I):
                avg_current = abs(avg_I)
        except Exception:
            pass
        power_for_class = avg_kw if np.isfinite(avg_kw) else None
        current_for_class = avg_current if np.isfinite(avg_current) else None

        # 如果有 Aux 原始数据，则采样段内起/中/终（最多5点）重新估算功率/电流，并评估波动
        try:
            start_ts = pd.to_datetime(row.get('start'))
            end_ts = pd.to_datetime(row.get('end'))
            if pd.notna(start_ts) and pd.notna(end_ts):
                sample_p, sample_i, rel_p, rel_i = _sample_power_current(start_ts, end_ts)
                # 若功率/电流波动都在 5% 以内，认为该量恒定；否则优先使用波动更小的量
                tol = 0.05
                use_power = rel_p is not None and rel_p <= tol
                use_current = rel_i is not None and rel_i <= tol
                if use_power or (rel_p is not None and (rel_i is None or rel_p < rel_i)):
                    power_for_class = sample_p if sample_p is not None else power_for_class
                if use_current or (rel_i is not None and (rel_p is None or rel_i < rel_p)):
                    current_for_class = sample_i if sample_i is not None else current_for_class
        except Exception:
            pass

        info = classify_segment_operation(seg_type, power_for_class, current_for_class, rack_meta=rack_meta)
        power_info = _approximate_power_level(seg_type, power_for_class, rack_meta)
        current_info = _approximate_current_level(current_for_class)

        mode = str(info.get('mode') or 'unknown').lower()
        label = str(info.get('primary_label') or '')
        power_label = info.get('power_label')
        current_label = info.get('current_label')
        try:
            power_denom_raw = info.get('power_fraction_denom')
            power_denom = int(power_denom_raw) if power_denom_raw not in (None, '', np.nan) else None
        except Exception:
            power_denom = None
        try:
            current_denom_raw = info.get('current_fraction_denom')
            current_denom = int(current_denom_raw) if current_denom_raw not in (None, '', np.nan) else None
        except Exception:
            current_denom = None
        power_rel_err = info.get('power_rel_err')
        current_rel_err = info.get('current_rel_err')

        # 不看拟合误差，直接用波动最小的量判定恒功率/恒流
        if rel_p is not None or rel_i is not None:
            if rel_p is None:
                mode = 'constant-current'
            elif rel_i is None:
                mode = 'constant-power'
            else:
                mode = 'constant-power' if rel_p <= rel_i else 'constant-current'
            if mode == 'constant-power':
                label = power_info.get('label', label)
                power_label = power_info.get('label', power_label)
                power_denom = power_info.get('denom')
                power_rel_err = power_info.get('rel_err')
            else:
                label = current_info.get('label', label)
                current_label = current_info.get('label', current_label)
                current_denom = current_info.get('denom')
                current_rel_err = current_info.get('rel_err')

        # 若拟合误差过大则放弃分数展示，直接用实测值，避免 summary 分数失真
        if power_rel_err is not None and power_rel_err > 0.25:
            power_denom = None
            if power_for_class is not None and np.isfinite(power_for_class):
                power_label = f"{power_for_class:.1f}kW"
            # 避免按 avg_kW 重新推分数
            avg_kw = float('nan')
        if current_rel_err is not None and current_rel_err > 0.25:
            current_denom = None
            if current_for_class is not None and np.isfinite(current_for_class):
                current_label = f"{current_for_class:.1f}A"
        sequence.append({
            'type': seg_type,
            'avg_kW': avg_kw,
            'avg_A': avg_current,
            'mode': mode,
            'label': label,
            'power_label': power_label,
            'current_label': current_label,
            'power_fraction_denom': power_denom,
            'current_fraction_denom': current_denom,
        })
    return sequence


def _load_segment_sequence(value) -> list[dict]:
    if isinstance(value, list):
        data = value
    else:
        sval = str(value).strip() if value is not None else ''
        if not sval:
            return []
        try:
            data = _json.loads(sval)
        except Exception:
            return []
    out: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        seg_type = str(item.get('type', '')).lower().strip()
        try:
            avg_kw = float(item.get('avg_kW', float('nan')))
        except Exception:
            avg_kw = float('nan')
        try:
            avg_a = float(item.get('avg_A', float('nan')))
        except Exception:
            avg_a = float('nan')
        mode = str(item.get('mode', '') or '').lower().strip()
        label = item.get('label')
        power_label = item.get('power_label')
        current_label = item.get('current_label')
        power_denom = item.get('power_fraction_denom')
        current_denom = item.get('current_fraction_denom')
        out.append({
            'type': seg_type,
            'avg_kW': avg_kw,
            'avg_A': avg_a,
            'mode': mode,
            'label': label,
            'power_label': power_label,
            'current_label': current_label,
            'power_fraction_denom': power_denom,
            'current_fraction_denom': current_denom,
        })
    return out


def _link_display_value_cn_from_row(row: Any) -> str:
    try:
        test_time = row.get('测试时间') if hasattr(row, 'get') else None
    except Exception:
        test_time = None
    try:
        charge_power = row.get('平均充电功率(kW)') if hasattr(row, 'get') else None
    except Exception:
        charge_power = None
    try:
        discharge_power = row.get('平均放电功率(kW)') if hasattr(row, 'get') else None
    except Exception:
        discharge_power = None
    try:
        cell_raw = row.get('电芯数量') if hasattr(row, 'get') else None
    except Exception:
        cell_raw = None
    cell_count = None
    if cell_raw is not None and not pd.isna(cell_raw):
        try:
            cell_count = int(float(cell_raw))
            if cell_count <= 0:
                cell_count = None
        except Exception:
            cell_count = None
    denom_ch = _best_power_fraction(charge_power, 'charge', cell_count)
    denom_di = _best_power_fraction(discharge_power, 'discharge', cell_count)
    date_str = _format_month_day_cn(test_time)
    sequence = _load_segment_sequence(row.get('功率段序列'))
    tokens: list[str] = []
    for seg in sequence:
        seg_type = str(seg.get('type', '')).lower()
        if seg_type not in ('charge', 'discharge'):
            continue
        suffix = '充' if seg_type == 'charge' else '放'
        mode = str(seg.get('mode') or '').lower()
        if mode == 'constant-current':
            denom_cur = seg.get('current_fraction_denom')
            try:
                denom_cur = int(denom_cur) if denom_cur not in (None, '', np.nan) else None
            except Exception:
                denom_cur = None
            if denom_cur is not None:
                tokens.append(_phase_fraction_text_cn(int(denom_cur), suffix, mode='current'))
            else:
                label = seg.get('current_label') or seg.get('label')
                if label:
                    tokens.append(f"{label}{suffix}")
        elif mode == 'constant-power':
            denom_pow = seg.get('power_fraction_denom')
            try:
                denom_pow = int(denom_pow) if denom_pow not in (None, '', np.nan) else None
            except Exception:
                denom_pow = None
            if denom_pow is not None:
                tokens.append(_phase_fraction_text_cn(int(denom_pow), suffix, mode='power'))
            else:
                avg_kw = _safe_float(seg.get('avg_kW'))
                if np.isfinite(avg_kw):
                    denom_pow = _best_power_fraction(avg_kw, seg_type, cell_count)
                    tokens.append(_phase_fraction_text_cn(denom_pow, suffix, mode='power'))
                else:
                    label = seg.get('power_label') or seg.get('label')
                    if label:
                        tokens.append(f"{label}恒功率{suffix}")
        else:
            avg_kw = _safe_float(seg.get('avg_kW'))
            if np.isfinite(avg_kw):
                denom = _best_power_fraction(avg_kw, seg_type, cell_count)
                tokens.append(_phase_fraction_text_cn(denom, suffix, mode='power'))
            else:
                label = seg.get('label')
                if label:
                    tokens.append(f"{label}{suffix}")
    if tokens:
        inner = ' '.join(tokens)
        if date_str:
            return f"{date_str}（{inner}）"
        return f"（{inner}）"

    charge_val = _safe_float(charge_power)
    discharge_val = _safe_float(discharge_power)
    fallback_tokens = []
    if np.isfinite(charge_val):
        fallback_tokens.append(_phase_fraction_text_cn(denom_ch, '充', mode='power'))
    if np.isfinite(discharge_val):
        fallback_tokens.append(_phase_fraction_text_cn(denom_di, '放', mode='power'))
    if fallback_tokens:
        inner = ' '.join(fallback_tokens)
        if date_str:
            return f"{date_str}（{inner}）"
        return f"（{inner}）"
    return date_str or ''

def _fmt_ratio(x: float) -> float:
    try:
        return float(x) if np.isfinite(x) else np.nan
    except Exception:
        return np.nan

def _time_series_from_cells(cells_res: Dict[str, object]) -> Optional[pd.Series]:
    try:
        data = cells_res.get("data") if isinstance(cells_res, dict) else None
        if data is None:
            return None
        return pd.to_datetime(data.get("_Time")) if hasattr(data, 'get') else pd.to_datetime(data["_Time"])  # type: ignore
    except Exception:
        return None

def _std_at_charge_discharge_extrema(cells_res: Dict[str, object]) -> Tuple[float, float]:
    # follow cycles.render_cd_overview_card logic: highest single-cell voltage in charge segments, lowest in discharge
    try:
        cells_df = cells_res.get("cells_df") if isinstance(cells_res, dict) else None
        events = cells_res.get("events") if isinstance(cells_res, dict) else None
        tseries = _time_series_from_cells(cells_res)
        if cells_df is None or events is None or tseries is None:
            return float("nan"), float("nan")
        ch_segs = _cycles._pair_event_segments_indexed(tseries, events, "charge")
        di_segs = _cycles._pair_event_segments_indexed(tseries, events, "discharge")
        df_num_all = cells_df.apply(pd.to_numeric, errors='coerce')
        std_ch = float("nan"); std_di = float("nan")
        # charge
        best_v = -1e99; best_label = None
        for i0, i1 in ch_segs:
            sub = df_num_all.iloc[int(i0):int(i1)+1]
            if sub.empty: continue
            row_max = sub.max(axis=1, skipna=True)
            if len(row_max) == 0: continue
            lbl = row_max.idxmax(); v = float(row_max.loc[lbl]) if pd.notna(row_max.loc[lbl]) else float('nan')
            if np.isfinite(v) and v > best_v:
                best_v = v; best_label = lbl
        if best_label is None and len(df_num_all):
            row_max = df_num_all.max(axis=1, skipna=True)
            if len(row_max): best_label = row_max.idxmax()
        if best_label is not None:
            row = pd.to_numeric(cells_df.loc[best_label], errors='coerce').replace([np.inf,-np.inf], np.nan)
            s = float(np.nanstd(row.to_numpy()))
            if np.isfinite(s): std_ch = s
        # discharge
        best_v2 = 1e99; best_label2 = None
        for i0, i1 in di_segs:
            sub = df_num_all.iloc[int(i0):int(i1)+1]
            if sub.empty: continue
            row_min = sub.min(axis=1, skipna=True)
            if len(row_min) == 0: continue
            lbl = row_min.idxmin(); v = float(row_min.loc[lbl]) if pd.notna(row_min.loc[lbl]) else float('nan')
            if np.isfinite(v) and v < best_v2:
                best_v2 = v; best_label2 = lbl
        if best_label2 is None and len(df_num_all):
            row_min = df_num_all.min(axis=1, skipna=True)
            if len(row_min): best_label2 = row_min.idxmin()
        if best_label2 is not None:
            row = pd.to_numeric(cells_df.loc[best_label2], errors='coerce').replace([np.inf,-np.inf], np.nan)
            s = float(np.nanstd(row.to_numpy()))
            if np.isfinite(s): std_di = s
        return std_ch, std_di
    except Exception:
        return float("nan"), float("nan")

def _overall_voltage_extremes(cells_res: Dict[str, object]) -> Dict[str, object]:
    out = {"vmax": np.nan, "vmax_cell": "", "vmax_time": None, "vmin": np.nan, "vmin_cell": "", "vmin_time": None}
    try:
        cells_df = cells_res.get("cells_df") if isinstance(cells_res, dict) else None
        tseries = _time_series_from_cells(cells_res)
        if cells_df is None or tseries is None:
            return out
        v_max = -1e99; v_min = 1e99; cM = cN = None; iM = iN = None
        for i in range(len(cells_df)):
            row = pd.to_numeric(cells_df.iloc[i], errors='coerce').replace([np.inf,-np.inf], np.nan)
            if row.notna().any():
                rmax = float(row.max()); rmin = float(row.min())
                if np.isfinite(rmax) and rmax > v_max:
                    v_max = rmax; cM = str(row.idxmax()); iM = i
                if np.isfinite(rmin) and rmin < v_min:
                    v_min = rmin; cN = str(row.idxmin()); iN = i
        if cM is not None:
            out.update({"vmax": v_max, "vmax_cell": cM, "vmax_time": pd.to_datetime(tseries.iloc[int(iM)])})
        if cN is not None:
            out.update({"vmin": v_min, "vmin_cell": cN, "vmin_time": pd.to_datetime(tseries.iloc[int(iN)])})
    except Exception:
        pass
    return out

def _deltaV_extreme(cells_res: Dict[str, object]) -> Dict[str, object]:
    out = {"dV_max": np.nan, "time": None, "hi_cell": "", "hi_val": np.nan, "lo_cell": "", "lo_val": np.nan}
    try:
        deltaV_t = cells_res.get("deltaV_t") if isinstance(cells_res, dict) else None
        cells_df = cells_res.get("cells_df") if isinstance(cells_res, dict) else None
        tseries = _time_series_from_cells(cells_res)
        if deltaV_t is None or tseries is None or cells_df is None:
            return out
        dv = pd.to_numeric(deltaV_t, errors='coerce').replace([np.inf,-np.inf], np.nan)
        if len(dv):
            j = int(dv.idxmax()) if hasattr(dv, 'idxmax') else int(np.nanargmax(dv.to_numpy()))
            out["dV_max"] = float(dv.iloc[j])
            out["time"] = pd.to_datetime(tseries.iloc[int(j)])
            row = pd.to_numeric(cells_df.iloc[int(j)], errors='coerce').replace([np.inf,-np.inf], np.nan)
            if row.notna().any():
                out["hi_cell"] = str(row.idxmax()); out["lo_cell"] = str(row.idxmin())
                out["hi_val"]  = float(row.max());   out["lo_val"]  = float(row.min())
    except Exception:
        pass
    return out

def _temperature_summary_from_json(aux_res: Optional[Dict[str, object]]) -> Dict[str, object]:
    out = {"tmax": np.nan, "tmax_cell": "", "tmax_time": None,
           "tmin": np.nan, "tmin_cell": "", "tmin_time": None,
           "dT_max": np.nan, "dT_time": None,
           "hot_cell": "", "hot_val": np.nan, "cold_cell": "", "cold_val": np.nan,
           "tavg": np.nan}
    try:
        hint_root = None
        if isinstance(aux_res, dict):
            meta = aux_res.get("aux_meta")
            if isinstance(meta, dict) and isinstance(meta.get("aux_folder"), str):
                hint_root = os.path.abspath(os.path.dirname(meta.get("aux_folder")))
        if hint_root and os.path.isdir(hint_root):
            js = os.path.join(hint_root, "_temps_summary.json")
            if os.path.isfile(js):
                import json as _json
                with open(js, "r", encoding="utf-8") as jf:
                    J = _json.load(jf)
                g = J.get("global", {}) if isinstance(J, dict) else {}
                mx = g.get("max_temp") or {}; mn = g.get("min_temp") or {}; dT = g.get("max_deltaT") or {}
                if mx:
                    out["tmax"] = float(mx.get("value", float("nan")))
                    out["tmax_cell"] = str(mx.get("cell", ""))
                    out["tmax_time"] = pd.to_datetime(mx.get("time"), errors='coerce')
                if mn:
                    out["tmin"] = float(mn.get("value", float("nan")))
                    out["tmin_cell"] = str(mn.get("cell", ""))
                    out["tmin_time"] = pd.to_datetime(mn.get("time"), errors='coerce')
                if dT:
                    out["dT_max"] = float(dT.get("value", float("nan")))
                    out["dT_time"] = pd.to_datetime(dT.get("time"), errors='coerce')
                    out["hot_cell"] = str(dT.get("hot_cell", "")); out["hot_val"] = float(dT.get("hot_val", float("nan")))
                    out["cold_cell"] = str(dT.get("cold_cell", "")); out["cold_val"] = float(dT.get("cold_val", float("nan")))
                avg = g.get("avg_temp")
                if isinstance(avg, dict):
                    try:
                        val = float(avg.get("value", float("nan")))
                        if np.isfinite(val):
                            out["tavg"] = val
                    except Exception:
                        pass
                elif isinstance(avg, (int, float)):
                    val = float(avg)
                    if np.isfinite(val):
                        out["tavg"] = val
    except Exception:
        pass
    return out

def _faults_summary(aux_res: Optional[Dict[str, object]]) -> str:
    try:
        from .legacy_cells_aux import _find_fault_dir_for_report, _load_fault_rows_df
        dataset_root = None
        try:
            if isinstance(aux_res, dict):
                dataset_root = aux_res.get("dataset_root")
                if not dataset_root:
                    folder = aux_res.get("aux_folder")
                    if isinstance(folder, str) and folder:
                        dataset_root = os.path.abspath(os.path.join(folder, os.pardir))
                if not dataset_root:
                    meta = aux_res.get("aux_meta")
                    if isinstance(meta, dict):
                        folder = meta.get("aux_folder")
                        if isinstance(folder, str) and folder:
                            dataset_root = os.path.abspath(os.path.dirname(folder))
        except Exception:
            dataset_root = None
        fdir = _find_fault_dir_for_report(None, dataset_root)
        fdf = _load_fault_rows_df(fdir)
        if fdf is None or len(fdf) == 0:
            return ""
        g = fdf.copy(); g["ts"] = pd.to_datetime(g["ts"], errors='coerce')
        bounds = (g.groupby("fault").agg(first=("ts","min"), last=("ts","max"), occurrences=("ts","size"), level=("level","max")).reset_index())
        bounds["duration"] = bounds["last"] - bounds["first"]
        bounds = bounds.sort_values(["first","fault"])[:20]
        parts = []
        for r in bounds.itertuples(index=False):
            parts.append(f"{getattr(r,'fault')} | {getattr(r,'first')} ~ {getattr(r,'last')} | {getattr(r,'duration')}")
        return "; ".join(parts)
    except Exception:
        return ""

def _segment_outlier_tops(cells_res: Dict[str, object]) -> Dict[str, Tuple[str, float]]:
    out = {
        "win_z": ("", float("nan")),
        "win_s": ("", float("nan")),
        "win_d": ("", float("nan")),
        "win_v": ("", float("nan")),
    }
    try:
        cells_df = cells_res.get("cells_df"); events = cells_res.get("events")
        tseries = _time_series_from_cells(cells_res)
        if cells_df is None or events is None or tseries is None:
            return out
        ch_segs = _cycles._pair_event_segments_indexed(tseries, events, "charge")
        di_segs = _cycles._pair_event_segments_indexed(tseries, events, "discharge")
        segs = list(ch_segs) + list(di_segs)
        best = {"z": ("", -1e99), "s": ("", -1e99), "d": ("", -1e99), "v": ("", -1e99)}
        for (i0, i1) in segs:
            # duration >= 10min
            try:
                dur_s = float((pd.to_datetime(tseries.iloc[int(i1)]) - pd.to_datetime(tseries.iloc[int(i0)])).total_seconds())
            except Exception:
                dur_s = 0.0
            if not (np.isfinite(dur_s) and dur_s >= 600):
                continue
            tsec = (pd.to_datetime(tseries).astype('int64')/1e9).to_numpy()[int(i0):int(i1)+1]
            data_seg = cells_df.iloc[int(i0):int(i1)+1]
            recs = []
            for c in data_seg.columns:
                y = pd.to_numeric(data_seg[c], errors='coerce').replace([np.inf,-np.inf], np.nan).to_numpy(dtype=float)
                if _cycles._lin_slope_std_vs_time is not None:
                    s, _ = _cycles._lin_slope_std_vs_time(y, tsec)
                else:
                    xx = np.arange(len(y)); mask = np.isfinite(y)
                    if mask.sum() >= 2:
                        xm = xx[mask].mean(); ym = np.nanmean(y[mask])
                        denom = ((xx[mask]-xm)**2).sum() or 1.0
                        s = float(((xx[mask]-xm)*(y[mask]-ym)).sum()/denom)
                    else:
                        s = 0.0
                dv = float(y[np.isfinite(y)][-1] - y[np.isfinite(y)][0]) if np.isfinite(y).sum() >= 2 else float('nan')
                var = float(np.nanvar(y))
                recs.append((c, s, dv, var))
            segdf = pd.DataFrame(recs, columns=["cell","slope_Vps","deltaV_V","var_V2"]).replace([np.inf,-np.inf], np.nan)
            if len(segdf) == 0:
                continue
            for col in ["slope_Vps","deltaV_V","var_V2"]:
                med = pd.to_numeric(segdf[col], errors='coerce').median()
                segdf[col+"_dev"] = (pd.to_numeric(segdf[col], errors='coerce') - med).abs()
            def _scale(v: pd.Series) -> float:
                vv = pd.to_numeric(v, errors='coerce').replace([np.inf,-np.inf], np.nan).dropna()
                s = float(np.nanmean(np.abs(vv))) if len(vv) else 1.0
                return s if s > 1e-12 else 1.0
            segdf["z_score"] = segdf["slope_Vps_dev"]/_scale(segdf["slope_Vps_dev"]) + segdf["deltaV_V_dev"]/_scale(segdf["deltaV_V_dev"]) + segdf["var_V2_dev"]/_scale(segdf["var_V2_dev"])
            # pick tops
            for key, col in [("z","z_score"),("s","slope_Vps_dev"),("d","deltaV_V_dev"),("v","var_V2_dev")]:
                try:
                    r = segdf.sort_values(col, ascending=False).iloc[0]
                    val = float(r[col]) if pd.notna(r[col]) else float('nan')
                    if np.isfinite(val) and val > best[key][1]:
                        best[key] = (str(r['cell']), val)
                except Exception:
                    pass
        out["win_z"] = best["z"]; out["win_s"] = best["s"]; out["win_d"] = best["d"]; out["win_v"] = best["v"]
        return out
    except Exception:
        return out

def update_summary_excel(report_path: str,
                         cells_res: Dict[str, object],
                         aux_res: Optional[Dict[str, object]] = None,
                         excel_path: Optional[str] = None,
                         hybrid_meta: Optional[Dict[str, object]] = None) -> Optional[str]:
    """Upsert a row into the summary workbook next to the report (or given path).
    Key = 测试时间 (min _Time). When duplicate, overwrite. Sorted by time ascending.
    Returns absolute excel path or None.
    """
    # cycles metrics
    cyc = _cycles.compute_cycle_metrics(cells_res, aux_res)
    seg_df = cyc.get('seg_df', pd.DataFrame())
    cyc_df = cyc.get('cycle_df', pd.DataFrame())
    totals = cyc.get('totals', {})
    cycle_count = int(len(cyc_df)) if isinstance(cyc_df, pd.DataFrame) else 0
    summary_filename = 'Summary-sum.xlsx' if cycle_count >= 2 else 'Summary.xlsx'
    t_charge_Ah = float(totals.get('total_charge_capacity_Ah') or 0.0)
    t_dis_Ah    = float(totals.get('total_discharge_capacity_Ah') or 0.0)
    t_c_eff     = _fmt_ratio(totals.get('total_capacity_efficiency'))
    t_charge_Wh = float(totals.get('total_charge_energy_Wh') or 0.0)
    t_dis_Wh    = float(totals.get('total_discharge_energy_Wh') or 0.0)
    raw_total_energy_eff = totals.get('total_energy_efficiency')
    t_e_eff     = _fmt_ratio(raw_total_energy_eff)
    total_energy_complete = totals.get('total_energy_complete')
    total_energy_reason = str(totals.get('total_energy_flag_reason') or '')

    # 测试时间优先用循环充电开始时间，若无则用 _Time 最早值
    try:
        test_time = None
        if isinstance(cyc_df, pd.DataFrame) and 'charge_start' in cyc_df.columns:
            ts_min = pd.to_datetime(cyc_df['charge_start'], errors='coerce').dropna()
            if len(ts_min):
                test_time = ts_min.min()
        if test_time is None or pd.isna(test_time):
            tser = _time_series_from_cells(cells_res)
            test_time = pd.to_datetime(tser, errors='coerce').min() if tser is not None else None
        test_time_str = (pd.to_datetime(test_time).strftime('%Y-%m-%d %H:%M:%S') if pd.notna(test_time) else '')
    except Exception:
        test_time = None; test_time_str = ''
    if total_energy_complete is None:
        if np.isfinite(t_e_eff):
            ratio_val = float(t_e_eff)
            total_energy_complete = bool((ratio_val >= 0.5) and (ratio_val <= 1.5))
            if not total_energy_complete and not total_energy_reason:
                if ratio_val > 1.5:
                    total_energy_reason = 'total energy efficiency >150%'
                elif ratio_val < 0.5:
                    total_energy_reason = 'total energy efficiency <50%'
                else:
                    total_energy_reason = 'total energy efficiency abnormal'
        else:
            if not total_energy_reason:
                total_energy_reason = 'total energy efficiency invalid'
    if total_energy_complete is None:
        cycle_complete_text = 'Unknown'
        if total_energy_reason:
            cycle_complete_text += f' ({total_energy_reason})'
    else:
        cycle_complete_text = 'Yes' if bool(total_energy_complete) else 'No'
        if not bool(total_energy_complete) and total_energy_reason:
            cycle_complete_text += f' ({total_energy_reason})'
    # time and power
    def _interrupt_seconds(events_df: Optional[pd.DataFrame], phase: str) -> float:
        if not isinstance(events_df, pd.DataFrame) or 'event_type' not in events_df.columns or 'time' not in events_df.columns:
            return 0.0
        ev = events_df.copy()
        ev['time'] = pd.to_datetime(ev['time'], errors='coerce')
        ev = ev.sort_values('time')
        interrupts = ev[ev['event_type'] == f'{phase}_interrupt']
        if interrupts.empty:
            return 0.0
        resumes = ev[ev['event_type'].isin([f'{phase}_resume', f'{phase}_end'])]
        total = 0.0
        for t_int in interrupts['time']:
            if pd.isna(t_int):
                continue
            later = resumes[resumes['time'] > t_int]
            if later.empty:
                continue
            t_next = pd.to_datetime(later['time']).min()
            if pd.notna(t_next):
                total += max(0.0, (t_next - t_int).total_seconds())
        return total

    try:
        ch = seg_df[seg_df['type']=='charge'] if len(seg_df) else pd.DataFrame()
        di = seg_df[seg_df['type']=='discharge'] if len(seg_df) else pd.DataFrame()
        idle = seg_df[seg_df['type']=='idle'] if len(seg_df) else pd.DataFrame()
        ch_time_h_raw = float(pd.to_numeric(ch.get('duration_s'), errors='coerce').sum()/3600.0) if len(ch) else 0.0
        di_time_h_raw = float(pd.to_numeric(di.get('duration_s'), errors='coerce').sum()/3600.0) if len(di) else 0.0
        idle_time_h = float(pd.to_numeric(idle.get('duration_s'), errors='coerce').sum()/3600.0) if len(idle) else 0.0

        ev_df = cells_res.get('events') if isinstance(cells_res, dict) else None
        ch_int_s = _interrupt_seconds(ev_df, 'charge')
        di_int_s = _interrupt_seconds(ev_df, 'discharge')
        ch_int_h = ch_int_s / 3600.0
        di_int_h = di_int_s / 3600.0

        ch_time_h = max(0.0, ch_time_h_raw - ch_int_h)
        di_time_h = max(0.0, di_time_h_raw - di_int_h)

        ch_p_W = float(t_charge_Wh/(ch_time_h if ch_time_h>0 else np.nan)) if t_charge_Wh>0 else np.nan
        di_p_W = float(t_dis_Wh/(di_time_h if di_time_h>0 else np.nan)) if t_dis_Wh>0 else np.nan
    except Exception:
        ch_time_h = di_time_h = idle_time_h = ch_int_h = di_int_h = 0.0; ch_p_W = di_p_W = np.nan

    # Meter-based efficiency summary (if present)
    dataset_root = _dataset_root_guess(cells_res, aux_res)
    eff_summary = _efficiency_summary(dataset_root, cycle_count=cycle_count, cells_res=cells_res, aux_res=aux_res)

    # STD at full/empty
    std_full, std_empty = _std_at_charge_discharge_extrema(cells_res)

    # Voltage extremes and ΔV
    vext = _overall_voltage_extremes(cells_res)
    dvext = _deltaV_extreme(cells_res)

    # Temperature summary via JSON
    tsum = _temperature_summary_from_json(aux_res)
    avg_temp = _safe_float(tsum.get("tavg"))

    # Faults summary (L>=3)
    faults_summary = _faults_summary(aux_res)

    stats = cells_res.get('stats') if isinstance(cells_res, dict) else None
    rack_meta = _rack_meta_from_stats(stats)
    segment_sequence = _segment_power_sequence(seg_df, aux_res=aux_res, rack_meta=rack_meta)
    segment_sequence_json = _json.dumps(segment_sequence, ensure_ascii=False) if segment_sequence else ''

    # Whole-run outliers
    # reuse cycles' whole-run computation by inline calc similar to render_cd_overview_card
    z_cell = ""; z_val = np.nan; s_cell=d_cell=v_cell=""; s_val=d_val=v_val=np.nan
    try:
        cells_df = cells_res.get('cells_df')
        data = cells_res.get('data')
        if isinstance(cells_df, pd.DataFrame) and len(cells_df):
            try:
                t = pd.to_datetime(data.get("_Time")) if hasattr(data, 'get') else pd.to_datetime(data["_Time"])  # type: ignore
                tsec = (pd.to_datetime(t).astype('int64')/1e9).to_numpy()
            except Exception:
                tsec = np.arange(len(cells_df), dtype=float)
            rows = []
            for c in cells_df.columns:
                y = pd.to_numeric(cells_df[c], errors='coerce').replace([np.inf,-np.inf], np.nan).to_numpy(dtype=float)
                if _cycles._lin_slope_std_vs_time is not None:
                    s, _ = _cycles._lin_slope_std_vs_time(y, tsec)
                else:
                    xx = np.arange(len(y)); mask = np.isfinite(y)
                    if mask.sum() >= 2:
                        xm = xx[mask].mean(); ym = np.nanmean(y[mask])
                        denom = ((xx[mask]-xm)**2).sum() or 1.0
                        s = float(((xx[mask]-xm)*(y[mask]-ym)).sum()/denom)
                    else:
                        s = 0.0
                dv = float(y[np.isfinite(y)][-1] - y[np.isfinite(y)][0]) if np.isfinite(y).sum() >= 2 else float('nan')
                var = float(np.nanvar(y))
                rows.append((c, s, dv, var))
            dfw = pd.DataFrame(rows, columns=["cell","slope_Vps","deltaV_V","var_V2"]).replace([np.inf,-np.inf], np.nan)
            if len(dfw):
                for col in ["slope_Vps","deltaV_V","var_V2"]:
                    med = pd.to_numeric(dfw[col], errors='coerce').median()
                    dfw[col+"_dev"] = (pd.to_numeric(dfw[col], errors='coerce') - med).abs()
                def _scale(v: pd.Series) -> float:
                    vv = pd.to_numeric(v, errors='coerce').replace([np.inf,-np.inf], np.nan).dropna()
                    s = float(np.nanmean(np.abs(vv))) if len(vv) else 1.0
                    return s if s > 1e-12 else 1.0
                dfw["z_score"] = dfw["slope_Vps_dev"]/_scale(dfw["slope_Vps_dev"]) + dfw["deltaV_V_dev"]/_scale(dfw["deltaV_V_dev"]) + dfw["var_V2_dev"]/_scale(dfw["var_V2_dev"])
                try:
                    r = dfw.sort_values("z_score", ascending=False).iloc[0]
                    z_cell = str(r['cell']); z_val = float(r['z_score']) if pd.notna(r['z_score']) else np.nan
                except Exception:
                    pass
                try:
                    r = dfw.sort_values("slope_Vps_dev", ascending=False).iloc[0]
                    s_cell = str(r['cell']); s_val = float(r['slope_Vps_dev']) if pd.notna(r['slope_Vps_dev']) else np.nan
                except Exception:
                    pass
                try:
                    r = dfw.sort_values("deltaV_V_dev", ascending=False).iloc[0]
                    d_cell = str(r['cell']); d_val = float(r['deltaV_V_dev']) if pd.notna(r['deltaV_V_dev']) else np.nan
                except Exception:
                    pass
                try:
                    r = dfw.sort_values("var_V2_dev", ascending=False).iloc[0]
                    v_cell = str(r['cell']); v_val = float(r['var_V2_dev']) if pd.notna(r['var_V2_dev']) else np.nan
                except Exception:
                    pass
    except Exception:
        pass

    # Window-level outlier tops
    win = _segment_outlier_tops(cells_res)
    win_z_cell, win_z_val = win.get('win_z', ('', np.nan))
    win_s_cell, win_s_val = win.get('win_s', ('', np.nan))
    win_d_cell, win_d_val = win.get('win_d', ('', np.nan))
    win_v_cell, win_v_val = win.get('win_v', ('', np.nan))

    slope_scale = 1000.0 * 3600.0
    s_val_num = _safe_float(s_val)
    s_val_mVph = s_val_num * slope_scale if np.isfinite(s_val_num) else float('nan')
    win_s_val_num = _safe_float(win_s_val)
    win_s_mVph = win_s_val_num * slope_scale if np.isfinite(win_s_val_num) else float('nan')

    z_val_num = _safe_float(z_val)
    win_z_val_num = _safe_float(win_z_val)
    d_val_num = _safe_float(d_val)
    win_d_val_num = _safe_float(win_d_val)
    v_val_num = _safe_float(v_val)
    win_v_val_num = _safe_float(win_v_val)

    t_charge_kWh = _safe_float(t_charge_Wh)
    t_charge_kWh = (t_charge_kWh / 1000.0) if np.isfinite(t_charge_kWh) else float('nan')
    t_dis_kWh = _safe_float(t_dis_Wh)
    t_dis_kWh = (t_dis_kWh / 1000.0) if np.isfinite(t_dis_kWh) else float('nan')

    ch_p_val = _safe_float(ch_p_W)
    ch_p_kW = (ch_p_val / 1000.0) if np.isfinite(ch_p_val) else float('nan')
    di_p_val = _safe_float(di_p_W)
    di_p_kW = (di_p_val / 1000.0) if np.isfinite(di_p_val) else float('nan')

    cell_count = _cell_count_from_cells_res(cells_res)

    end_voltage_cols: Dict[str, Optional[str]] = {}
    end_voltage_times: Dict[str, Optional[pd.Timestamp]] = {}
    end_temperature_cols: Dict[str, Optional[str]] = {}
    end_temperature_times: Dict[str, Optional[pd.Timestamp]] = {}
    charge_end_hot_cols: Dict[str, object] = {}
    hybrid_soc_cols: Dict[str, Optional[str]] = {'放电结束Hybrid SOC#1': None}
    hybrid_soc_times: Dict[str, Optional[pd.Timestamp]] = {'放电结束Hybrid SOC时间#1': None}
    end_slots = 2
    for i in range(end_slots):
        idx = i + 1
        charge_end_hot_cols[f'充电结束最高压电芯#{idx}'] = ''
        charge_end_hot_cols[f'充电结束最高压电压#{idx}'] = np.nan
        charge_end_hot_cols[f'充电结束最高压温度#{idx}'] = np.nan
        charge_end_hot_cols[f'充电结束最高压温度探头#{idx}'] = ''
        charge_end_hot_cols[f'充电结束最高温度电芯#{idx}'] = ''
        charge_end_hot_cols[f'充电结束最高温度#{idx}'] = np.nan
        charge_end_hot_cols[f'充电结束电流#{idx}'] = np.nan
        charge_end_hot_cols[f'充电结束T1温度#{idx}'] = np.nan
        charge_end_hot_cols[f'充电结束T2温度#{idx}'] = np.nan
        charge_end_hot_cols[f'充电结束T3温度#{idx}'] = np.nan
    if cycle_count < 2:
        end_voltage_cols, end_voltage_times = _phase_end_voltage_columns(
            cells_res,
            seg_df,
            charge_fmt='充电结束电压#{}',
            discharge_fmt='放电结束电压#{}',
            max_slots=end_slots
        )
        end_temperature_cols, end_temperature_times = _phase_end_temperature_columns(
            cells_res,
            aux_res,
            seg_df,
            charge_fmt='充电结束温度#{}',
            discharge_fmt='放电结束温度#{}',
            max_slots=end_slots,
            report_path=report_path
        )
        ce_times: List[pd.Timestamp] = []
        for i in range(end_slots):
            ts_val = end_voltage_times.get(f'充电结束时间#{i + 1}')
            if ts_val is not None:
                ce_times.append(ts_val)
        hs_values, hs_time = _hybrid_soc_snapshot_from_meta(hybrid_meta)
        if hs_values:
            hybrid_soc_cols['放电结束Hybrid SOC#1'] = _format_hybrid_soc_snapshot(hs_values)
        if hs_time is not None and not pd.isna(hs_time):
            hybrid_soc_times['放电结束Hybrid SOC时间#1'] = hs_time

    ce_times: List[pd.Timestamp] = []
    for i in range(end_slots):
        ts_val = end_voltage_times.get(f'充电结束时间#{i + 1}') if end_voltage_times else None
        if ts_val is not None:
            ce_times.append(ts_val)
    ce_stats = _cycles.compute_charge_end_max_voltage_temp_records(
        cells_res,
        aux_res,
        max_items=end_slots,
        charge_times=ce_times,
    )
    for i, rec in enumerate(ce_stats):
        idx = i + 1
        if idx > end_slots:
            break
        charge_end_hot_cols[f'充电结束最高压电芯#{idx}'] = rec.get('cell', '')
        charge_end_hot_cols[f'充电结束最高压电压#{idx}'] = _safe_float(rec.get('voltage'))
        charge_end_hot_cols[f'充电结束最高压温度#{idx}'] = _safe_float(rec.get('temp'))
        charge_end_hot_cols[f'充电结束最高压温度探头#{idx}'] = rec.get('sensor', '')
        charge_end_hot_cols[f'充电结束最高温度电芯#{idx}'] = rec.get('max_temp_cell', '')
        charge_end_hot_cols[f'充电结束最高温度#{idx}'] = _safe_float(rec.get('max_temp'))
        charge_end_hot_cols[f'充电结束电流#{idx}'] = _safe_float(rec.get('current'))
        charge_end_hot_cols[f'充电结束T1温度#{idx}'] = _safe_float(rec.get('temp_T1'))
        charge_end_hot_cols[f'充电结束T2温度#{idx}'] = _safe_float(rec.get('temp_T2'))
        charge_end_hot_cols[f'充电结束T3温度#{idx}'] = _safe_float(rec.get('temp_T3'))

    charge_temp_cols: Dict[str, object] = {}
    charge_temp_stats = _charge_temperature_stats(cells_res, aux_res, report_path)
    if charge_temp_stats:
        for i, rec in enumerate(charge_temp_stats):
            idx = i + 1
            charge_temp_cols[f'充电平均温度#{idx}'] = _safe_float(rec.get('avg'))
            charge_temp_cols[f'充电结束平均温度#{idx}'] = _safe_float(rec.get('end_avg'))
            # end_max/cell already captured elsewhere; only add if available
            if isinstance(rec.get('end_max_cell'), str):
                charge_temp_cols.setdefault(f'充电结束最高温度电芯#{idx}', rec.get('end_max_cell'))
            charge_temp_cols.setdefault(f'充电结束最高温度#{idx}', _safe_float(rec.get('end_max')))

    abs_report_path = os.path.abspath(report_path) if report_path else ''

    row = {
        '测试时间': pd.to_datetime(test_time, errors='coerce') if test_time is not None else pd.NaT,
        '报告名称': '',
        '报告链接': abs_report_path,
        '功率段序列': segment_sequence_json,
        '循环次数': int(cycle_count),
        '电芯数量': float(cell_count) if cell_count is not None else np.nan,
        '测试循环是否完整': cycle_complete_text,
        '总充电容量(Ah)': _safe_float(t_charge_Ah),
        '总放电容量(Ah)': _safe_float(t_dis_Ah),
        '总容量效率(%)': _safe_float(t_c_eff),
        '总充电能量(kWh)': t_charge_kWh,
        '总放电能量(kWh)': t_dis_kWh,
        '总能量效率(%)': _safe_float(t_e_eff),
        '充电时长': _hours_to_timedelta(ch_time_h),
        '放电时长': _hours_to_timedelta(di_time_h),
        '充电中断时长': _hours_to_timedelta(ch_int_h if 'ch_int_h' in locals() else 0.0),
        '放电中断时长': _hours_to_timedelta(di_int_h if 'di_int_h' in locals() else 0.0),
        '静置时长': _hours_to_timedelta(idle_time_h),
        '平均充电功率(kW)': ch_p_kW,
        '平均放电功率(kW)': di_p_kW,
        '满充STD(V)': _safe_float(std_full),
        '放空STD(V)': _safe_float(std_empty),
        '最高电压(V)': _safe_float(vext.get('vmax')),
        '最高电压电芯': vext.get('vmax_cell', ''),
        '最高电压时间': pd.to_datetime(vext.get('vmax_time'), errors='coerce'),
        '最低电压(V)': _safe_float(vext.get('vmin')),
        '最低电压电芯': vext.get('vmin_cell', ''),
        '最低电压时间': pd.to_datetime(vext.get('vmin_time'), errors='coerce'),
        '最高温度(°C)': _safe_float(tsum.get('tmax')),
        '最高温度电芯': tsum.get('tmax_cell', ''),
        '最高温度时间': pd.to_datetime(tsum.get('tmax_time'), errors='coerce'),
        '最低温度(°C)': _safe_float(tsum.get('tmin')),
        '最低温度电芯': tsum.get('tmin_cell', ''),
        '最低温度时间': pd.to_datetime(tsum.get('tmin_time'), errors='coerce'),
        '平均温度(°C)': avg_temp,
        '最大温差(°C)': _safe_float(tsum.get('dT_max')),
        '温差时间': pd.to_datetime(tsum.get('dT_time'), errors='coerce'),
        '温差热电芯': tsum.get('hot_cell', ''),
        '温差热值(°C)': _safe_float(tsum.get('hot_val')),
        '温差冷电芯': tsum.get('cold_cell', ''),
        '温差冷值(°C)': _safe_float(tsum.get('cold_val')),
        '最大压差ΔV(V)': _safe_float(dvext.get('dV_max')),
        '压差时间': pd.to_datetime(dvext.get('time'), errors='coerce'),
        '压差高电芯': dvext.get('hi_cell', ''),
        '压差高值(V)': _safe_float(dvext.get('hi_val')),
        '压差低电芯': dvext.get('lo_cell', ''),
        '压差低值(V)': _safe_float(dvext.get('lo_val')),
        'Fault(L>=3)': faults_summary,
        '全程_z_score_电芯': z_cell,
        '全程_z_score_值': z_val_num,
        '窗口_z_score_电芯': win_z_cell,
        '窗口_z_score_值': win_z_val_num,
        '全程_slope_dev_电芯': s_cell,
        '全程_slope_dev_值(mV/h)': s_val_mVph,
        '窗口_slope_dev_电芯': win_s_cell,
        '窗口_slope_dev_值(mV/h)': win_s_mVph,
        '全程_deltaV_dev_电芯': d_cell,
        '全程_deltaV_dev_值': d_val_num,
        '窗口_deltaV_dev_电芯': win_d_cell,
        '窗口_deltaV_dev_值': win_d_val_num,
        '全程_var_dev_电芯': v_cell,
        '全程_var_dev_值': v_val_num,
        '窗口_var_dev_电芯': win_v_cell,
        '窗口_var_dev_值': win_v_val_num,
        'Hybrid SOC 平均(%)': np.nan,
        'Hybrid SOC 标准差(%)': np.nan,
        'Hybrid SOC 极差(%)': np.nan,
        'Hybrid SOC 最大电芯': '',
        'Hybrid SOC 最大(%)': np.nan,
        'Hybrid SOC 最小电芯': '',
        'Hybrid SOC 最小(%)': np.nan,
    }

    if isinstance(hybrid_meta, dict):
        hs = hybrid_meta.get("hybrid_soc_stats")
        if isinstance(hs, dict):
            row.update({
                'Hybrid SOC 平均(%)': hs.get('avg_pct', np.nan),
                'Hybrid SOC 标准差(%)': hs.get('std_pct', np.nan),
                'Hybrid SOC 极差(%)': hs.get('spread_pct', np.nan),
                'Hybrid SOC 最大电芯': hs.get('max_cell', ''),
                'Hybrid SOC 最大(%)': hs.get('max_pct', np.nan),
                'Hybrid SOC 最小电芯': hs.get('min_cell', ''),
                'Hybrid SOC 最小(%)': hs.get('min_pct', np.nan),
            })

    if end_voltage_cols:
        row.update(end_voltage_cols)
    if end_voltage_times:
        for key, val in end_voltage_times.items():
            if key not in row or _is_blank(row[key]):
                row[key] = val
    if end_temperature_cols:
        row.update(end_temperature_cols)
    if end_temperature_times:
        for key, val in end_temperature_times.items():
            if key not in row or _is_blank(row[key]):
                row[key] = val
    # Per-cell snapshots at charge/discharge end
    def _fallback_end_time(kind: str) -> Optional[pd.Timestamp]:
        try:
            df = seg_df[seg_df["type"] == kind] if isinstance(seg_df, pd.DataFrame) else pd.DataFrame()
            if len(df):
                t = pd.to_datetime(df["end"], errors="coerce").dropna()
                if len(t):
                    return t.iloc[0]
        except Exception:
            pass
        return None

    charge_end_time = end_voltage_times.get('充电结束时间#1') if end_voltage_times else None
    discharge_end_time = end_voltage_times.get('放电结束时间#1') if end_voltage_times else None
    if charge_end_time is None:
        charge_end_time = _fallback_end_time("charge")
    if discharge_end_time is None:
        discharge_end_time = _fallback_end_time("discharge")
    v_charge_snapshot = _per_cell_voltage_snapshot(cells_res, charge_end_time)
    v_discharge_snapshot = _per_cell_voltage_snapshot(cells_res, discharge_end_time)
    t_charge_snapshot = _per_cell_temp_snapshot(aux_res, charge_end_time, dataset_root)
    t_discharge_snapshot = _per_cell_temp_snapshot(aux_res, discharge_end_time, dataset_root)
    row.setdefault('充电结束各电芯电压', '')
    row.setdefault('放电结束各电芯电压', '')
    row.setdefault('充电结束各电芯温度', '')
    row.setdefault('放电结束各电芯温度', '')
    if v_charge_snapshot:
        row['充电结束各电芯电压'] = _json.dumps(v_charge_snapshot, ensure_ascii=False)
    if v_discharge_snapshot:
        row['放电结束各电芯电压'] = _json.dumps(v_discharge_snapshot, ensure_ascii=False)
    if t_charge_snapshot:
        row['充电结束各电芯温度'] = _json.dumps(t_charge_snapshot, ensure_ascii=False)
    if t_discharge_snapshot:
        row['放电结束各电芯温度'] = _json.dumps(t_discharge_snapshot, ensure_ascii=False)
    # Per-cell snapshots at charge/discharge end
    def _fallback_end_time(kind: str) -> Optional[pd.Timestamp]:
        try:
            df = seg_df[seg_df["type"] == kind] if isinstance(seg_df, pd.DataFrame) else pd.DataFrame()
            if len(df):
                t = pd.to_datetime(df["end"], errors="coerce").dropna()
                if len(t):
                    return t.iloc[0]
        except Exception:
            pass
        return None

    charge_end_time = end_voltage_times.get('充电结束时间#1') if end_voltage_times else None
    discharge_end_time = end_voltage_times.get('放电结束时间#1') if end_voltage_times else None
    if charge_end_time is None:
        charge_end_time = _fallback_end_time("charge")
    if discharge_end_time is None:
        discharge_end_time = _fallback_end_time("discharge")
    v_charge_snapshot = _per_cell_voltage_snapshot(cells_res, charge_end_time)
    v_discharge_snapshot = _per_cell_voltage_snapshot(cells_res, discharge_end_time)
    t_charge_snapshot = _per_cell_temp_snapshot(aux_res, charge_end_time, dataset_root)
    t_discharge_snapshot = _per_cell_temp_snapshot(aux_res, discharge_end_time, dataset_root)
    row.setdefault('充电结束各电芯电压', '')
    row.setdefault('放电结束各电芯电压', '')
    row.setdefault('充电结束各电芯温度', '')
    row.setdefault('放电结束各电芯温度', '')
    if v_charge_snapshot:
        row['充电结束各电芯电压'] = _json.dumps(v_charge_snapshot, ensure_ascii=False)
    if v_discharge_snapshot:
        row['放电结束各电芯电压'] = _json.dumps(v_discharge_snapshot, ensure_ascii=False)
    if t_charge_snapshot:
        row['充电结束各电芯温度'] = _json.dumps(t_charge_snapshot, ensure_ascii=False)
    if t_discharge_snapshot:
        row['放电结束各电芯温度'] = _json.dumps(t_discharge_snapshot, ensure_ascii=False)

    if charge_end_hot_cols:
        row.update(charge_end_hot_cols)
    if charge_temp_cols:
        for key, val in charge_temp_cols.items():
            if key not in row or _is_blank(row[key]):
                row[key] = val
    if hybrid_soc_cols:
        row.update(hybrid_soc_cols)
    if hybrid_soc_times:
        for key, val in hybrid_soc_times.items():
            if key not in row or _is_blank(row[key]):
                row[key] = val

    try:
        link_label = _link_display_value_cn_from_row(row)
    except Exception:
        link_label = ''
    if not link_label:
        link_label = os.path.basename(abs_report_path) if abs_report_path else ''
    if not link_label:
        link_label = '报告'
    row['报告名称'] = link_label

    # Determine excel path
    try:
        if not excel_path:
            base_dir = os.path.abspath(os.path.dirname(report_path or '.'))
            excel_path = os.path.join(base_dir, summary_filename)
        elif cycle_count >= 2:
            base_name = os.path.basename(excel_path)
            if base_name.lower() == 'summary.xlsx':
                try:
                    base_dir = os.path.abspath(os.path.dirname(excel_path))
                    excel_path = os.path.join(base_dir, summary_filename)
                except Exception:
                    excel_path = os.path.abspath(summary_filename)
    except Exception:
        excel_path = os.path.abspath(summary_filename)

    df_existing = pd.DataFrame()
    if os.path.isfile(excel_path):
        try:
            df_existing = pd.read_excel(excel_path)
            for link_col in ['报告链接', 'Report Link']:
                if link_col in df_existing.columns:
                    targets = _extract_hyperlink_targets(
                        excel_path,
                        link_col,
                        expected_count=len(df_existing)
                    )
                    if targets and len(targets) == len(df_existing):
                        df_existing[link_col] = targets
                        if link_col == '报告链接':
                            df_existing['报告链接路径'] = [_to_file_url(t) for t in targets]
                            df_existing['报告绝对路径'] = [_file_url_to_path(t) for t in targets]
                        elif link_col == 'Report Link':
                            df_existing['Report Link Path'] = [_to_file_url(t) for t in targets]
                            df_existing['Absolute Report Path'] = [_file_url_to_path(t) for t in targets]
        except Exception:
            df_existing = pd.DataFrame()

    df_existing_raw = df_existing.copy()
    seq_map: Dict[str, str] = {}
    if {'报告链接', '功率段序列'} <= set(df_existing_raw.columns):
        links = df_existing_raw['报告链接'].fillna('').astype(str).str.strip()
        seq_vals = df_existing_raw['功率段序列'].fillna('').astype(str)
        seq_map = {link: seq for link, seq in zip(links, seq_vals) if seq}

    df_existing = _modernize_summary_df_cn(df_existing)
    if len(df_existing):
        df_existing['功率段序列'] = df_existing.apply(
            lambda r: seq_map.get(str(r.get('报告链接', '')).strip(), ''),
            axis=1
        )
    else:
        df_existing['功率段序列'] = ''

    new_row_df = _modernize_summary_df_cn(pd.DataFrame([row]))
    new_row_df['功率段序列'] = segment_sequence_json if segment_sequence_json else ''
    if eff_summary:
        new_row_df['AC充电(kWh)'] = eff_summary.get("ac_charge_kwh", np.nan)
        new_row_df['AC放电(kWh)'] = eff_summary.get("ac_discharge_kwh", np.nan)
        new_row_df['系统EE(表计)(%)'] = eff_summary.get("system_ee_pct", np.nan)
        new_row_df['辅助充(kWh)'] = eff_summary.get("aux_charge_kwh", np.nan)
        new_row_df['辅助充均功率(kW)'] = eff_summary.get("aux_charge_avg_kw", np.nan)
        new_row_df['辅助放(kWh)'] = eff_summary.get("aux_discharge_kwh", np.nan)
        new_row_df['辅助放均功率(kW)'] = eff_summary.get("aux_discharge_avg_kw", np.nan)
        new_row_df['充电时长(表计)'] = eff_summary.get("charge_duration_h", np.nan)
        new_row_df['放电时长(表计)'] = eff_summary.get("discharge_duration_h", np.nan)
        new_row_df['静置时长(表计)'] = eff_summary.get("idle_gap_h", np.nan)
        new_row_df['系统损耗(kWh)'] = eff_summary.get("system_loss_kwh", np.nan)
        new_row_df['辅助占损耗(%)'] = eff_summary.get("aux_pct_of_loss", np.nan)
        new_row_df['辅助总电(kWh)'] = eff_summary.get("aux_total_kwh", np.nan)

    df_all = pd.DataFrame()
    try:
        if not df_existing.empty and '测试时间' in df_existing.columns:
            df_existing['测试时间'] = pd.to_datetime(df_existing['测试时间'], errors='coerce')
            key_time = pd.to_datetime(new_row_df.iloc[0].get('测试时间'), errors='coerce')
            if pd.notna(key_time):
                mask = (pd.to_datetime(df_existing['测试时间'], errors='coerce') == key_time)
                df_existing = df_existing.loc[~mask]
        df_all = pd.concat([df_existing, new_row_df], ignore_index=True)
        if '测试时间' in df_all.columns:
            df_all['测试时间'] = pd.to_datetime(df_all['测试时间'], errors='coerce')
            df_all = df_all.sort_values('测试时间')

        df_all = df_all.drop(columns=['Hybrid SOC 有效电芯'], errors='ignore')

        desired_cols = [
            '测试时间', '报告名称', '报告链接', '循环次数', '电芯数量', '测试循环是否完整',
            '总充电容量(Ah)', '总放电容量(Ah)',
            '总容量效率(%)', '总充电能量(kWh)', '总放电能量(kWh)', '总能量效率(%)',
            '充电时长', '充电中断时长', '放电时长', '放电中断时长', '静置时长', '平均充电功率(kW)', '平均放电功率(kW)',
            'AC充电(kWh)', 'AC放电(kWh)', '系统EE(表计)(%)',
            '辅助充(kWh)', '辅助充均功率(kW)', '辅助放(kWh)', '辅助放均功率(kW)',
            '充电时长(表计)', '放电时长(表计)', '静置时长(表计)',
            '系统损耗(kWh)', '辅助占损耗(%)', '辅助总电(kWh)',
            '充电结束各电芯电压', '放电结束各电芯电压',
            '充电结束各电芯温度', '放电结束各电芯温度',
            '满充STD(V)', '放空STD(V)',
            '最高电压(V)', '最高电压电芯', '最高电压时间',
            '最低电压(V)', '最低电压电芯', '最低电压时间',
            '最大压差ΔV(V)', '压差时间', '压差高电芯', '压差高值(V)', '压差低电芯', '压差低值(V)',
            '最高温度(°C)', '最高温度电芯', '最高温度时间',
            '最低温度(°C)', '最低温度电芯', '最低温度时间', '平均温度(°C)',
            '最大温差(°C)', '温差时间',
            '温差热电芯', '温差热值(°C)', '温差冷电芯', '温差冷值(°C)',
            'Fault(L>=3)',
            '全程_z_score_电芯', '全程_z_score_值', '窗口_z_score_电芯', '窗口_z_score_值',
            '全程_deltaV_dev_电芯', '全程_deltaV_dev_值', '窗口_deltaV_dev_电芯', '窗口_deltaV_dev_值',
            '全程_var_dev_电芯', '全程_var_dev_值', '窗口_var_dev_电芯', '窗口_var_dev_值',
            '全程_slope_dev_电芯', '全程_slope_dev_值(mV/h)', '窗口_slope_dev_电芯', '窗口_slope_dev_值(mV/h)',
            '充电结束电压#1', '放电结束电压#1', '充电结束电压#2', '放电结束电压#2',
            '充电结束时间#1', '放电结束时间#1', '充电结束时间#2', '放电结束时间#2',
            '充电结束温度#1', '放电结束温度#1', '充电结束温度#2', '放电结束温度#2',
            '充电结束最高压电芯#1', '充电结束最高压电压#1', '充电结束最高压温度#1', '充电结束最高压温度探头#1',
            '充电结束最高压电芯#2', '充电结束最高压电压#2', '充电结束最高压温度#2', '充电结束最高压温度探头#2',
            '充电结束最高温度电芯#1', '充电结束最高温度#1',
            '充电结束最高温度电芯#2', '充电结束最高温度#2',
            '充电结束电流#1', '充电结束电流#2',
            '充电结束T1温度#1', '充电结束T2温度#1', '充电结束T3温度#1',
            '充电结束T1温度#2', '充电结束T2温度#2', '充电结束T3温度#2',
            '放电结束Hybrid SOC#1', '放电结束Hybrid SOC时间#1'
        ]
        existing_order = list(df_all.columns)
        ordered = [col for col in desired_cols if col in existing_order]
        remainder = [col for col in existing_order if col not in ordered]
        df_all = df_all[ordered + remainder]

        # 格式化时长列为 h:mm:ss 字符串，避免 Excel 显示为天的小数
        duration_cols = [
            '充电时长', '充电中断时长', '放电时长', '放电中断时长', '静置时长',
            '充电时长(表计)', '放电时长(表计)', '静置时长(表计)',
        ]
        for col in duration_cols:
            if col in df_all.columns:
                df_all[col] = df_all[col].apply(_timedelta_to_hms)

        writer_kwargs = dict(engine='openpyxl', datetime_format='yyyy-mm-dd hh:mm:ss')
        with pd.ExcelWriter(excel_path, **writer_kwargs) as writer:
            df_all.to_excel(writer, index=False)
            try:
                ws = writer.sheets.get('Sheet1') or writer.book.active  # type: ignore[attr-defined]
                nrows = int(len(df_all))
                link_col_name = '报告链接' if '报告链接' in df_all.columns else (
                    'Report Link' if 'Report Link' in df_all.columns else None
                )
                path_col_name = '报告链接路径' if '报告链接路径' in df_all.columns else None
                path_col_idx = (int(df_all.columns.get_loc(path_col_name)) + 1) if path_col_name else None
                abs_col_name = '报告绝对路径' if '报告绝对路径' in df_all.columns else None
                abs_col_idx = (int(df_all.columns.get_loc(abs_col_name)) + 1) if abs_col_name else None
                seq_col_name = '功率段序列' if '功率段序列' in df_all.columns else None
                seq_col_idx = (int(df_all.columns.get_loc(seq_col_name)) + 1) if seq_col_name else None
                if link_col_name:
                    col_idx = int(df_all.columns.get_loc(link_col_name)) + 1
                    for r in range(2, nrows + 2):
                        val = df_all.iloc[r - 2, col_idx - 1]
                        sval = '' if val is None else str(val).strip()
                        path_val = ''
                        if path_col_idx is not None:
                            raw_path = df_all.iloc[r - 2, path_col_idx - 1]
                            path_val = '' if raw_path is None else str(raw_path).strip()
                        abs_val = ''
                        if abs_col_idx is not None:
                            raw_abs = df_all.iloc[r - 2, abs_col_idx - 1]
                            abs_val = '' if raw_abs is None else str(raw_abs).strip()
                        target_src = abs_val or path_val or sval
                        if not target_src:
                            continue
                        low = target_src.lower()
                        if low.startswith('file://') or low.startswith('http://') or low.startswith('https://'):
                            url = target_src
                        else:
                            url = _to_file_url(target_src)
                        display = sval if sval else target_src
                        cell = ws.cell(row=r, column=col_idx, value=display)
                        cell.hyperlink = url
                        try:
                            cell.style = 'Hyperlink'
                        except Exception:
                            pass
                name_col_name = '报告名称' if '报告名称' in df_all.columns else None
                if name_col_name and Font is not None:
                    name_col_idx = int(df_all.columns.get_loc(name_col_name)) + 1
                    purple_font = Font(color='FF800080')
                    for r in range(1, nrows + 2):
                        cell = ws.cell(row=r, column=name_col_idx)
                        cell.font = purple_font
                if path_col_idx is not None and get_column_letter is not None:
                    try:
                        ws.column_dimensions[get_column_letter(path_col_idx)].hidden = True
                    except Exception:
                        pass
                if abs_col_idx is not None and get_column_letter is not None:
                    try:
                        ws.column_dimensions[get_column_letter(abs_col_idx)].hidden = True
                    except Exception:
                        pass
                if seq_col_idx is not None and get_column_letter is not None:
                    try:
                        ws.column_dimensions[get_column_letter(seq_col_idx)].hidden = True
                    except Exception:
                        pass

                number_formats = {
                    '总充电容量(Ah)': '0.000',
                    '总放电容量(Ah)': '0.000',
                    '总充电能量(kWh)': '0.000',
                    '总放电能量(kWh)': '0.000',
                    '平均充电功率(kW)': '0.0',
                    '平均放电功率(kW)': '0.0',
                    '总容量效率(%)': '0.0%',
                    '总能量效率(%)': '0.0%',
                    '电芯数量': '0',
                    '满充STD(V)': '0.0000',
                    '放空STD(V)': '0.0000',
                    '最高电压(V)': '0.000',
                    '最低电压(V)': '0.000',
                    '最大压差ΔV(V)': '0.000',
                    '压差高值(V)': '0.000',
                    '压差低值(V)': '0.000',
                    '最高温度(°C)': '0.0',
                    '最低温度(°C)': '0.0',
                    '平均温度(°C)': '0.0',
                    '充电结束最高压温度#1': '0.0',
                    '充电结束最高压温度#2': '0.0',
                    '最大温差(°C)': '0.0',
                    '温差热值(°C)': '0.0',
                    '温差冷值(°C)': '0.0',
                    '充电结束最高压温度#1': '0.0',
                    '充电结束最高压温度#2': '0.0',
                    '全程_z_score_值': '0.000',
                    '窗口_z_score_值': '0.000',
                    '全程_deltaV_dev_值': '0.000',
                    '窗口_deltaV_dev_值': '0.000',
                    '全程_var_dev_值': '0.0000',
                    '窗口_var_dev_值': '0.0000',
                    '全程_slope_dev_值(mV/h)': '0.00',
                    '窗口_slope_dev_值(mV/h)': '0.00',
                    '充电结束最高压电压#1': '0.000',
                    '充电结束最高压电压#2': '0.000',
                    '充电结束电流#1': '0.00',
                    '充电结束电流#2': '0.00',
                    '充电结束T1温度#1': '0.0',
                    '充电结束T2温度#1': '0.0',
                    '充电结束T3温度#1': '0.0',
                    '充电结束T1温度#2': '0.0',
                    '充电结束T2温度#2': '0.0',
                    '充电结束T3温度#2': '0.0',
                }
                for col, fmt in number_formats.items():
                    if col not in df_all.columns:
                        continue
                    col_idx = int(df_all.columns.get_loc(col)) + 1
                    for r in range(2, nrows + 2):
                        cell = ws.cell(row=r, column=col_idx)
                        if cell.value is None or (isinstance(cell.value, str) and not cell.value.strip()):
                            continue
                        cell.number_format = fmt

                duration_cols = ['充电时长', '放电时长', '静置时长']
                for col in duration_cols:
                    if col not in df_all.columns:
                        continue
                    col_idx = int(df_all.columns.get_loc(col)) + 1
                    for r in range(2, nrows + 2):
                        cell = ws.cell(row=r, column=col_idx)
                        if cell.value is None:
                            continue
                        cell.number_format = '[h]:mm:ss'

                datetime_cols = ['测试时间', '最高电压时间', '最低电压时间', '最高温度时间', '最低温度时间', '温差时间', '压差时间', '放电结束Hybrid SOC时间#1']
                for col in datetime_cols:
                    if col not in df_all.columns:
                        continue
                    col_idx = int(df_all.columns.get_loc(col)) + 1
                    for r in range(2, nrows + 2):
                        cell = ws.cell(row=r, column=col_idx)
                        if cell.value is None:
                            continue
                        cell.number_format = 'yyyy-mm-dd hh:mm:ss'
            except Exception:
                pass
        return os.path.abspath(excel_path)
    except Exception:
        try:
            csv_path = (excel_path[:-5] + '.csv') if excel_path.lower().endswith('.xlsx') else (excel_path + '.csv')
            df_all.to_csv(csv_path, index=False, encoding='utf-8-sig')
            return os.path.abspath(csv_path)
        except Exception:
            return None
