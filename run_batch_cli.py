#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
命令行批处理：在无图形界面的 Linux 上复用 GUI 的全部功能。

功能要点：
- 支持目录、ZIP/RAR 压缩包，自动识别/合并相邻数据集（5 分钟内）。
- 参数与 GUI 对齐：unit_scale、first_only、annotate_abnormal、导出 PDF/PNG、双语输出、额外表计 CSV。
- 默认输出目录为脚本同级的「test report」，可通过 --output-dir 指定。
- 运行结束后会调用 voltage_cluster（若存在）生成汇总。
"""

from __future__ import annotations
import argparse
import io
import json
import os
import sys
import zipfile
import shutil
import importlib.util
import tempfile
import subprocess
import traceback
import platform
from pathlib import Path
from typing import Iterable, Optional, Tuple, Dict

import pandas as pd

# ---------------------- 与 GUI 共享的核心能力（无 Tk 依赖） ---------------------- #


def _ensure_pkg_on_path():
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))


_ensure_pkg_on_path()
from bms_mod import cells, aux_mod, temps, t2_heatmap, faults, dvdq_embed  # noqa: E402
from bms_mod.legacy_cells_aux import _auto_report_name  # noqa: E402
from bms_mod.main import _extract_events_payload  # noqa: E402
from bms_mod import report as _report  # noqa: E402
from bms_mod.cycles import compute_cycle_metrics  # noqa: E402

SUMMARY_CANDIDATES = ("Summary.xlsx", "Summary-sum.xlsx")
_IS_WIN = platform.system().lower().startswith("win")


def _patch_subprocess_no_window() -> None:
    """Force all subprocesses to hide console windows on Windows."""
    if not _IS_WIN:
        return
    if getattr(subprocess, "_rackeye_no_window", False):
        return
    _OrigPopen = subprocess.Popen

    class _NoWindowPopen(_OrigPopen):  # type: ignore[misc]
        def __init__(self, *args, **kwargs):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
            if kwargs.get("startupinfo") is None:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                kwargs["startupinfo"] = si
            super().__init__(*args, **kwargs)

    subprocess.Popen = _NoWindowPopen  # type: ignore[assignment]
    subprocess._rackeye_no_window = True  # type: ignore[attr-defined]


_patch_subprocess_no_window()


def _run_no_window(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run subprocess without spawning a console window on Windows."""
    if _IS_WIN:
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        if kwargs.get("startupinfo") is None:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            kwargs["startupinfo"] = si
    return subprocess.run(cmd, **kwargs)


def _is_dataset_root(p: Path) -> bool:
    """粗判：包含期望的子目录或散落的 TempXLog*.csv 即认为是数据根目录。"""
    if not p.exists() or not p.is_dir():
        return False
    names = {x.name.lower() for x in p.iterdir()} if p.exists() else set()
    needed_any = [
        "cellvoltagelogs", "auxdatalogs", "temp1logs", "temp2logs", "temp3logs",
    ]
    if any(n in names for n in needed_any):
        return True
    try:
        if any(f.name.lower().startswith("temp") and f.suffix.lower() == ".csv" for f in p.glob("*.csv")):
            return True
    except Exception:
        pass
    return False


def _find_dataset_root(p: Path) -> Path | None:
    """返回数据根目录。支持父目录包含 data/ 的情况。"""
    if p.is_dir():
        if _is_dataset_root(p):
            return p
        sub = p / "data"
        if sub.exists() and sub.is_dir() and _is_dataset_root(sub):
            return sub
    return None


def _quick_dataset_range(root: Path) -> tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]:
    """快速探测 CellVoltageLogs 中 _Time 的最小/最大时间。"""
    cells_dir = root / "CellVoltageLogs"
    if not cells_dir.is_dir():
        return (None, None)
    files = sorted(cells_dir.glob("*.csv"))
    if not files:
        return (None, None)
    t_min: Optional[pd.Timestamp] = None
    t_max: Optional[pd.Timestamp] = None
    for f in files:
        try:
            with f.open("r", encoding="utf-8", errors="ignore") as fh:
                header = fh.readline()
                if not header:
                    continue
                cols = [c.strip().lstrip("\ufeff") for c in header.split(",")]
                col_idx = 0
                if "_Time" in cols:
                    col_idx = cols.index("_Time")
                for line in fh:
                    if not line.strip():
                        continue
                    parts = line.strip().split(",")
                    if col_idx < len(parts):
                        ts = pd.to_datetime(parts[col_idx], errors="coerce")
                        if pd.notna(ts):
                            t_min = ts if (t_min is None or ts < t_min) else t_min
                            break
            with f.open("r", encoding="utf-8", errors="ignore") as fh_tail:
                last_line = ""
                for line in fh_tail:
                    if line.strip():
                        last_line = line
                if last_line:
                    parts = last_line.strip().split(",")
                    if col_idx < len(parts):
                        ts = pd.to_datetime(parts[col_idx], errors="coerce")
                        if pd.notna(ts):
                            t_max = ts if (t_max is None or ts > t_max) else t_max
        except Exception:
            continue
    return (t_min, t_max)


def _should_merge_ranges(r1: tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]],
                         r2: tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]],
                         tol_min: float = 5.0) -> bool:
    """两个数据集时间差在 tol_min 分钟内则认为可合并。"""
    a0, a1 = r1
    b0, b1 = r2
    if a0 is None or a1 is None or b0 is None or b1 is None:
        return False
    gaps = []
    try:
        gaps.append(abs((b0 - a1).total_seconds()) / 60.0)
    except Exception:
        pass
    try:
        gaps.append(abs((a0 - b1).total_seconds()) / 60.0)
    except Exception:
        pass
    if not gaps:
        return False
    return min(gaps) <= tol_min


def _merge_dataset_roots(base_tmp: Path, roots: list[Path]) -> Path:
    """合并多个数据集目录到临时目录。"""
    name = "merged_" + "_".join(r.name for r in roots[:2])
    merged = base_tmp / name
    i = 1
    while merged.exists():
        merged = base_tmp / f"{name}_{i}"
        i += 1
    merged.mkdir(parents=True, exist_ok=False)
    for r in roots:
        for item in r.iterdir():
            dest = merged / item.name
            try:
                if item.is_dir():
                    shutil.copytree(item, dest, dirs_exist_ok=True)
                else:
                    if not dest.exists():
                        shutil.copy2(item, dest)
            except Exception:
                pass
    return merged


def _mirror_outdir(out_dir: Path, prefer: str = "en") -> Path:
    """在 report_cn/report_en 之间互跳，或创建镜像目录，支持 _cn/_en 后缀。"""
    token_cn, token_en = "report_cn", "report_en"
    resolved = out_dir.resolve()
    parts = list(resolved.parts)
    if token_cn in parts:
        parts = [token_en if p == token_cn else p for p in parts]
        return Path(*parts)
    if token_en in parts:
        parts = [token_cn if p == token_en else p for p in parts]
        return Path(*parts)
    name = resolved.name
    lower = name.lower()
    if lower.endswith("_cn"):
        return resolved.with_name(name[:-3] + "_en")
    if lower.endswith("cn"):
        return resolved.with_name(name[:-2] + "en")
    if lower.endswith("_en"):
        return resolved.with_name(name[:-3] + "_cn")
    if lower.endswith("en"):
        return resolved.with_name(name[:-2] + "cn")
    target_token = token_en if prefer == "en" else token_cn
    return resolved.parent / target_token / name


def _normalize_cn_outdir(out_dir: Path) -> Path:
    """若未标记 cn，则放入 report_cn/<name>."""
    resolved = out_dir.resolve()
    name = resolved.name
    lower = name.lower()
    if lower.endswith("_cn") or lower.endswith("cn"):
        return resolved
    if "report_cn" in resolved.parts or "report_en" in resolved.parts:
        return resolved
    return resolved.parent / "report_cn" / name


def _normalize_en_outdir(out_dir: Path) -> Path:
    """若未标记 en，则放入 report_en/<name>."""
    resolved = out_dir.resolve()
    name = resolved.name
    lower = name.lower()
    if lower.endswith("_en") or lower.endswith("en"):
        return resolved
    if "report_en" in resolved.parts or "report_cn" in resolved.parts:
        return resolved
    return resolved.parent / "report_en" / name


def _find_partner_runner() -> Optional[Path]:
    """Locate embedded English runner (supports frozen/unfrozen)."""
    candidates: list[Path] = []
    try:
        candidates.append(Path(__file__).resolve().parent / "run_batch_gui_en.py")
    except Exception:
        pass
    if getattr(sys, "_MEIPASS", None):
        candidates.append(Path(sys._MEIPASS) / "run_batch_gui_en.py")  # type: ignore[attr-defined]
    if sys.executable:
        try:
            candidates.append(Path(sys.executable).resolve().parent / "run_batch_gui_en.py")
        except Exception:
            pass
    for cand in candidates:
        if cand.exists():
            return cand
    return None


def _load_partner_processor() -> Optional[callable]:
    """加载内嵌英文版 _process_one_dataset（run_batch_gui_en.py）。"""
    runner = _find_partner_runner()
    if not runner:
        return None
    try:
        spec = importlib.util.spec_from_file_location("rackeye_partner_runner", runner)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore
            return getattr(mod, "_process_one_dataset", None)
    except Exception:
        return None
    return None


def _run_partner_subprocess(root: Path, out_dir: Optional[Path], unit: float, first_only: bool,
                            annotate_abnormal: bool, export_pdf: bool, export_png: bool,
                            extra_table_files: Optional[list[Path]] = None) -> tuple[Optional[Path], list[Path]]:
    """通过子进程调用内置英文 runner，避免模块冲突。"""
    runner = _find_partner_runner()
    if not runner:
        raise FileNotFoundError(f"Partner runner not found: {runner}")
    partner_dir = runner.parent
    exe = sys.executable or "python3"
    if getattr(sys, "frozen", False):
        # 冻结状态下自身可执行文件不支持 -c，改用系统 python
        exe = "python3"
    code = r"""
import json, sys
from pathlib import Path
import types
_stubbed = False
try:
    import tkinter  # type: ignore
except Exception:
    _stubbed = True
    tk = types.ModuleType('tkinter')
    tk.Tk = None
    tk.TclError = Exception
    tk.Frame = object
    tk.ttk = types.ModuleType('ttk')
    tk.filedialog = types.ModuleType('filedialog')
    tk.messagebox = types.ModuleType('messagebox')
    sys.modules['tkinter'] = tk
    sys.modules['tkinter.ttk'] = tk.ttk
    sys.modules['tkinter.filedialog'] = tk.filedialog
    sys.modules['tkinter.messagebox'] = tk.messagebox
try:
    import tkinterdnd2  # type: ignore
except Exception:
    td = types.ModuleType('tkinterdnd2')
    td.TkinterDnD = None
    td.DND_FILES = ""
    sys.modules['tkinterdnd2'] = td
sys.path.insert(0, str(Path(r'{partner_dir}')))
import run_batch_gui_en as rg
root = Path(sys.argv[1]).resolve()
out_arg = sys.argv[2]
out_dir = Path(out_arg).resolve() if out_arg else None
unit = float(sys.argv[3])
first_only = bool(int(sys.argv[4]))
annotate_abnormal = bool(int(sys.argv[5]))
export_pdf = bool(int(sys.argv[6]))
export_png = bool(int(sys.argv[7]))
extra_tables_json = sys.argv[8] if len(sys.argv) > 8 else ""
extra_tables = []
try:
    extra_tables = [Path(p) for p in json.loads(extra_tables_json)] if extra_tables_json else []
except Exception:
    extra_tables = []
result = rg._process_one_dataset(
    root,
    unit_scale=unit,
    first_only=first_only,
    annotate_abnormal=annotate_abnormal,
    out_dir=out_dir,
    export_pdf=export_pdf,
    export_png=export_png,
    extra_table_files=extra_tables,
)
if isinstance(result, (list, tuple)) and len(result) >= 2:
    out_path = result[0]
    extras = result[1]
else:
    out_path, extras = result, []
print(json.dumps({{"out": str(out_path), "extras": [str(p) for p in extras]}}))
""".format(partner_dir=str(partner_dir))
    args = [
        exe,
        "-c",
        code,
        str(root),
        str(out_dir) if out_dir is not None else "",
        str(unit),
        "1" if first_only else "0",
        "1" if annotate_abnormal else "0",
        "1" if export_pdf else "0",
        "1" if export_png else "0",
        json.dumps([str(p) for p in (extra_table_files or [])]),
    ]
    res = _run_no_window(args, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Partner run failed: {res.stderr or res.stdout}")
    try:
        payload = json.loads(res.stdout.strip().splitlines()[-1])
        out_path = Path(payload["out"]) if payload.get("out") else None
        extras = [Path(p) for p in payload.get("extras", []) if p]
        return out_path, extras
    except Exception as exc:
        raise RuntimeError(f"Failed to parse partner output: {exc}\nstdout: {res.stdout}\nstderr: {res.stderr}")


def _run_voltage_cluster_once(out_dir: Path, log_fn: callable, prefix: str = "[汇总]", script_path: Optional[Path] = None) -> None:
    """在进程内调用 voltage_cluster，避免再启动新进程/GUI。"""
    script_path = script_path or (Path(__file__).resolve().parent / "voltage_cluster.py")
    if not script_path.exists():
        log_fn(f"{prefix} 未找到 {script_path.name}，跳过 voltage_cluster。")
        return
    summary_path = None
    for name in SUMMARY_CANDIDATES:
        cand = out_dir / name
        if cand.exists():
            summary_path = cand
            break
    if summary_path is None:
        log_fn(f"{prefix} 未找到 Summary.xlsx，跳过 voltage_cluster。")
        return

    log_fn(f"{prefix} 正在运行 voltage_cluster：{summary_path.name}")
    from io import StringIO
    argv_bak = sys.argv[:]
    buf_out, buf_err = StringIO(), StringIO()
    try:
        spec = importlib.util.spec_from_file_location("rackeye_voltage_cluster_cli", script_path)
        if not spec or not spec.loader:
            raise RuntimeError("无法加载 voltage_cluster 模块")
        mod = importlib.util.module_from_spec(spec)
        sys.argv = [script_path.name, "--summary", str(summary_path), "--outdir", str(out_dir)]
        sys.stdout, sys.stderr = buf_out, buf_err
        spec.loader.exec_module(mod)  # type: ignore
        if hasattr(mod, "main"):
            mod.main()  # type: ignore
        for line in buf_out.getvalue().splitlines():
            line = line.strip()
            if line:
                log_fn(f"[voltage_cluster] {line}")
        for line in buf_err.getvalue().splitlines():
            line = line.strip()
            if line:
                log_fn(f"[voltage_cluster][ERR] {line}")
        log_fn(f"{prefix} voltage_cluster 完成。")
    except BaseException as exc:
        log_fn(f"{prefix} voltage_cluster 失败：{exc}")
    finally:
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
        sys.argv = argv_bak


def _extract_zip_to_temp(zip_path: Path, base_tmp_dir: Path) -> Path:
    out_dir = base_tmp_dir / (zip_path.stem)
    i = 1
    while out_dir.exists():
        i += 1
        out_dir = base_tmp_dir / f"{zip_path.stem}_{i}"
    out_dir.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(str(zip_path), 'r') as zf:
        zf.extractall(str(out_dir))
    candidates = [p for p in out_dir.iterdir() if p.is_dir()]
    if len(candidates) == 1:
        root = _find_dataset_root(candidates[0])
        if root:
            return root
    root = _find_dataset_root(out_dir)
    if root:
        return root
    for sub in out_dir.rglob("*"):
        if sub.is_dir() and _is_dataset_root(sub):
            return sub
    return out_dir


def _extract_archive_to_temp(archive_path: Path, base_tmp_dir: Path) -> Path:
    """支持 ZIP/RAR 解压。"""
    suffix = archive_path.suffix.lower()
    if suffix == ".zip":
        return _extract_zip_to_temp(archive_path, base_tmp_dir)
    if suffix != ".rar":
        raise RuntimeError(f"不支持的压缩格式: {suffix}")

    out_dir = base_tmp_dir / (archive_path.stem)
    i = 1
    while out_dir.exists():
        i += 1
        out_dir = base_tmp_dir / f"{archive_path.stem}_{i}"
    out_dir.mkdir(parents=True, exist_ok=False)

    extracted = False
    for cmd_tpl in (
        ["unrar", "x", "-o+", str(archive_path), str(out_dir)],
        ["bsdtar", "-xf", str(archive_path), "-C", str(out_dir)],
        ["unar", "-o", str(out_dir), str(archive_path)],
    ):
        try:
            res = _run_no_window(cmd_tpl, capture_output=True, text=True)
            if res.returncode == 0:
                extracted = True
                break
        except Exception:
            continue
    if not extracted:
        raise RuntimeError(f"无法解压 RAR：{archive_path}")

    candidates = [p for p in out_dir.iterdir() if p.is_dir()]
    if len(candidates) == 1:
        root = _find_dataset_root(candidates[0])
        if root:
            return root
    root = _find_dataset_root(out_dir)
    if root:
        return root
    for sub in out_dir.rglob("*"):
        if sub.is_dir() and _is_dataset_root(sub):
            return sub
    return out_dir


def _append_suffix_to_filename(name: str, suffix: str) -> str:
    stem, ext = os.path.splitext(name)
    return f"{stem}_{suffix}{ext}" if suffix else name


def _detect_cycle_windows(cells_res: dict, aux_res: Optional[dict]) -> list[tuple[pd.Timestamp, Optional[pd.Timestamp]]]:
    windows: list[tuple[pd.Timestamp, Optional[pd.Timestamp]]] = []

    def _clean_ts(value) -> Optional[pd.Timestamp]:
        try:
            ts = pd.to_datetime(value)
            if pd.isna(ts):
                return None
            return ts
        except Exception:
            return None

    def _build_windows_from_cycle_df(cycle_df: pd.DataFrame) -> list[dict]:
        out: list[dict] = []
        cycle_df = cycle_df.copy().sort_values("charge_start").reset_index(drop=True)
        for idx, row in cycle_df.iterrows():
            cs = _clean_ts(row.get("charge_start"))
            de = _clean_ts(row.get("discharge_end") or row.get("discharge_finish"))
            if cs is None:
                continue
            out.append({"cs": cs, "de": de})
        return out

    raw_cycles: list[dict] = []
    if aux_res is not None:
        try:
            metrics = compute_cycle_metrics(cells_res, aux_res)
            cycle_df = metrics.get("cycle_df") if isinstance(metrics, dict) else None
            if isinstance(cycle_df, pd.DataFrame) and len(cycle_df):
                raw_cycles = _build_windows_from_cycle_df(cycle_df)
        except Exception:
            raw_cycles = []

    if len(raw_cycles) < 2:
        events_df = cells_res.get("events") if isinstance(cells_res, dict) else None
        if isinstance(events_df, pd.DataFrame) and len(events_df):
            ev = events_df.copy()
            ev["time"] = pd.to_datetime(ev["time"], errors="coerce")
            starts = ev[ev["event_type"] == "charge_start"]["time"].dropna().drop_duplicates().sort_values()
            ends = ev[ev["event_type"] == "discharge_end"]["time"].dropna().drop_duplicates().sort_values()
            if len(starts) >= 2:
                starts_list = list(starts)
                for idx, start in enumerate(starts_list):
                    de = ends[idx] if idx < len(ends) else None
                    raw_cycles.append({"cs": start, "de": de})

    if not raw_cycles:
        return []

    pad = pd.Timedelta(minutes=30)
    raw_cycles.sort(key=lambda r: r["cs"])
    windows_expanded: list[dict] = []
    for idx, cyc in enumerate(raw_cycles):
        cs = cyc["cs"]
        next_cs = raw_cycles[idx + 1]["cs"] if idx + 1 < len(raw_cycles) else None
        de = cyc.get("de")
        start = cs - pad if cs is not None else None
        if de is not None:
            end = de + pad
        elif next_cs is not None:
            end = next_cs - pad
        else:
            end = None
        windows_expanded.append({"cs": cs, "de": de, "start": start, "end": end})

    for i in range(len(windows_expanded) - 1):
        cur = windows_expanded[i]
        nxt = windows_expanded[i + 1]
        gap = nxt["cs"] - cur["cs"]
        need_adjust = False
        if gap < pad:
            need_adjust = True
            boundary = cur["cs"] + gap / 2
        elif cur["end"] is not None and nxt["start"] is not None and cur["end"] > nxt["start"]:
            need_adjust = True
            boundary = cur["cs"] + (nxt["cs"] - cur["cs"]) / 2
        else:
            boundary = None

        if need_adjust and boundary is not None:
            cur_de = cur.get("de")
            if cur_de is not None and boundary < cur_de:
                boundary = cur_de
            if boundary > nxt["cs"]:
                boundary = nxt["cs"]
            cur["end"] = boundary
            nxt["start"] = boundary

        if cur["end"] is not None and cur["start"] is not None and cur["end"] < cur["start"]:
            cur["end"] = cur["start"]
        if nxt["end"] is not None and nxt["start"] is not None and nxt["end"] < nxt["start"]:
            nxt["end"] = nxt["start"]

    cleaned = []
    for w in windows_expanded:
        s, e = w["start"], w["end"]
        if s is None:
            continue
        if e is not None and e <= s:
            e = None
        cleaned.append((s, e))
    cleaned.sort(key=lambda item: item[0])
    return cleaned


def _process_one_dataset(root: Path,
                         unit_scale: float = 1e-3,
                         first_only: bool = False,
                         annotate_abnormal: bool = False,
                         out_dir: Path | None = None,
                         export_pdf: bool = False,
                         export_png: bool = False,
                         extra_table_files: Optional[list[Path]] = None,
                         hybrid_lite: bool = True) -> tuple[Path, list[Path]]:
    """针对单个数据集生成综合报告，返回主报告与子循环报告列表。"""
    root = root.resolve()
    cells_dir = root / "CellVoltageLogs"
    aux_dir = root / "AuxDataLogs"

    if not cells_dir.is_dir():
        raise RuntimeError(f"未找到 Cells 目录: {cells_dir}")

    cells_res = cells.analyze_cells(
        str(cells_dir), unit_scale=unit_scale, first_only=first_only, annotate_abnormal=annotate_abnormal
    )
    aux_res = aux_mod.analyze_aux(str(aux_dir)) if aux_dir.is_dir() else None
    if extra_table_files:
        try:
            cells_res["extra_table_files"] = [str(p) for p in extra_table_files]
        except Exception:
            pass
        if isinstance(aux_res, dict):
            try:
                aux_res["extra_table_files"] = [str(p) for p in extra_table_files]
            except Exception:
                pass

    cycle_df = None
    cycle_count = 0
    try:
        metrics = compute_cycle_metrics(cells_res, aux_res)
        if isinstance(metrics, dict):
            maybe_cycle_df = metrics.get("cycle_df")
            if isinstance(maybe_cycle_df, pd.DataFrame):
                cycle_df = maybe_cycle_df
                cycle_count = int(len(cycle_df))
    except Exception:
        cycle_df = None
        cycle_count = 0

    events_df = _extract_events_payload(cells_res)
    temps_section = temps.render_section(root=str(root), events_df=events_df)
    heatmap_section = t2_heatmap.render_section(root=str(root), events_df=events_df)
    temps_section = {
        "styles": temps_section.get("styles", []) + heatmap_section.get("styles", []),
        "body": temps_section.get("body", "") + heatmap_section.get("body", ""),
    }

    try:
        from bms_mod import cluster_embed as _cluster_embed  # type: ignore
        cluster_section = _cluster_embed.render_dataset_cluster_section(cells_res, aux_res)
    except Exception as exc:
        print("[Cluster] 单次聚类概览失败:", exc)
        cluster_section = None
    if cluster_section:
        temps_section = {
            "styles": temps_section.get("styles", []) + cluster_section.get("styles", []),
            "body": temps_section.get("body", "") + cluster_section.get("body", ""),
        }

    fault_dir = root / "FaultLogs"
    fault_section = None
    if fault_dir.is_dir():
        try:
            fault_section = faults.render_section(root=str(root), sub="FaultLogs", events=events_df)
        except Exception as exc:
            print("[Batch] 故障报告嵌入失败:", exc)
    else:
        print("[Batch] 未找到故障日志目录:", fault_dir)

    cycle_windows = _detect_cycle_windows(cells_res, aux_res)
    multi_cycle = len(cycle_windows) >= 2

    try:
        auto_name = _auto_report_name(cells_res["data"])
    except Exception:
        auto_name = "final_report_test.html"

    if multi_cycle:
        auto_name = _append_suffix_to_filename(auto_name, "sum")

    if out_dir is None:
        out_path = root / auto_name
    else:
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / auto_name

    hybrid_base = out_path.parent / "hybrid_soc"
    hybrid_section = dvdq_embed.run_hybrid_section_with_opts(
        root, hybrid_base, events=events_df, cleanup=True, lite=hybrid_lite, with_cache=True
    )
    hybrid_cache = hybrid_section.get("cache") if isinstance(hybrid_section, dict) else None

    hybrid_cycle_sections: list[Tuple[int, Dict[str, object]]] = []
    hybrid_cycle_summaries: list[Tuple[int, Dict[str, object]]] = []
    if multi_cycle:
        base_cycle_hybrid_dir = out_path.parent / "hybrid_soc_cycles"
        base_cycle_hybrid_dir.mkdir(parents=True, exist_ok=True)
        for idx, (start_ts, end_ts) in enumerate(cycle_windows, start=1):
            events_cycle = None
            if isinstance(events_df, pd.DataFrame) and len(events_df):
                ev = events_df.copy()
                ev["time"] = pd.to_datetime(ev.get("time"), errors="coerce")
                mask = pd.Series(True, index=ev.index)
                if start_ts is not None:
                    mask &= ev["time"] >= pd.to_datetime(start_ts)
                if end_ts is not None:
                    mask &= ev["time"] <= pd.to_datetime(end_ts)
                ev = ev.loc[mask]
                events_cycle = ev if len(ev) else None
            hybrid_cycle = None
            if hybrid_cache:
                hybrid_cycle = dvdq_embed.run_hybrid_section_from_cache(
                    hybrid_cache,
                    base_cycle_hybrid_dir / f"cycle{idx}",
                    events=events_cycle,
                    time_window=(start_ts, end_ts),
                    lite=hybrid_lite,
                )
            if hybrid_cycle is None:
                hybrid_cycle = dvdq_embed.run_hybrid_section_with_opts(
                    root,
                    base_cycle_hybrid_dir / f"cycle{idx}",
                    events=events_cycle,
                    cleanup=True,
                    time_window=(start_ts, end_ts),
                    lite=hybrid_lite,
                )
            if isinstance(hybrid_cycle, dict):
                hybrid_cycle_sections.append((idx, hybrid_cycle))
                snap = None
                meta = hybrid_cycle.get("meta") if isinstance(hybrid_cycle, dict) else None
                if isinstance(meta, dict):
                    snap = meta.get("hybrid_soc_snapshot")
                if isinstance(snap, dict) and isinstance(snap.get("values"), dict) and snap.get("values"):
                    hybrid_cycle_summaries.append((idx, snap))

        if hybrid_section is None and hybrid_cycle_sections:
            hybrid_section = {"styles": [], "body": ""}

        if hybrid_section is not None and hybrid_cycle_summaries:
            rows = []
            for idx, snap in hybrid_cycle_summaries:
                vals = snap.get("values", {})
                t_iso = snap.get("time", "")
                cells_sorted = sorted(
                    ((str(c), v) for c, v in vals.items() if v is not None),
                    key=lambda kv: kv[0],
                )
                cells_str = ", ".join(f"{c}:{float(v):.2f}%" for c, v in cells_sorted)
                rows.append(
                    f"<tr><td>#{idx}</td><td>{t_iso or '--'}</td><td>{cells_str or '--'}</td></tr>"
                )
            if rows:
                hybrid_section["body"] += (
                    "<div class='card'><h3>Hybrid SOC 每循环放电结束快照</h3>"
                    "<table class='simple'><thead><tr><th>循环</th><th>时间</th><th>各电芯 Hybrid SOC(%)</th></tr></thead>"
                    f"<tbody>{''.join(rows)}</tbody></table></div>"
                )

    path = _report.compose_merged_html(
        cells_res,
        aux_res,
        temps_section,
        fault_section,
        hybrid_section,
        out_path=str(out_path),
        export_pdf=export_pdf,
        export_png=export_png,
    )

    extra_paths: list[Path] = []

    if multi_cycle:
        for idx, (start_ts, end_ts) in enumerate(cycle_windows, start=1):
            try:
                cells_cycle = cells.analyze_cells(
                    str(cells_dir),
                    unit_scale=unit_scale,
                    first_only=first_only,
                    annotate_abnormal=annotate_abnormal,
                    time_window=(start_ts, end_ts)
                )
                if extra_table_files:
                    try:
                        cells_cycle["extra_table_files"] = [str(p) for p in extra_table_files]
                    except Exception:
                        pass
            except Exception as exc:
                print(f"[Batch] 子周期 #{idx} Cells 分析失败: {exc}")
                continue

            try:
                aux_cycle = aux_mod.analyze_aux(
                    str(aux_dir),
                    time_window=(start_ts, end_ts)
                ) if aux_dir.is_dir() else None
            except Exception as exc:
                print(f"[Batch] 子周期 #{idx} Aux 分析失败: {exc}")
                aux_cycle = None
            if extra_table_files and isinstance(aux_cycle, dict):
                try:
                    aux_cycle["extra_table_files"] = [str(p) for p in extra_table_files]
                except Exception:
                    pass

            events_cycle = _extract_events_payload(cells_cycle)

            try:
                temps_cycle = temps.render_section(root=str(root), events_df=events_cycle, start_time=start_ts, end_time=end_ts)
            except Exception as exc:
                print(f"[Batch] 子周期 #{idx} 温度分析失败: {exc}")
                temps_cycle = {"styles": [], "body": ""}

            try:
                heat_cycle = t2_heatmap.render_section(root=str(root), events_df=events_cycle, start_time=start_ts, end_time=end_ts)
            except Exception as exc:
                print(f"[Batch] 子周期 #{idx} 热度图分析失败: {exc}")
                heat_cycle = {"styles": [], "body": ""}

            combined_temps = {
                "styles": temps_cycle.get("styles", []) + heat_cycle.get("styles", []),
                "body": temps_cycle.get("body", "") + heat_cycle.get("body", ""),
            }

            fault_cycle = None
            try:
                fault_cycle = faults.render_section(root=str(root), sub="FaultLogs", events=events_cycle, start_time=start_ts, end_time=end_ts)
            except Exception as exc:
                print(f"[Batch] 子周期 #{idx} Fault 分析失败: {exc}")

            try:
                auto_cycle = _auto_report_name(cells_cycle.get("data"))
            except Exception:
                auto_cycle = f"cycle_{idx}.html"
            if out_dir is None:
                cycle_path = root / auto_cycle
            else:
                cycle_path = (out_dir / auto_cycle)

            hybrid_base_cycle = cycle_path.parent / f"{cycle_path.stem}_hybrid_soc"
            hybrid_cycle = dvdq_embed.run_hybrid_section_with_opts(
                Path(root),
                hybrid_base_cycle,
                events=events_cycle,
                cleanup=True,
                time_window=(start_ts, end_ts),
            )

            cycle_result = _report.compose_merged_html(
                cells_cycle,
                aux_cycle,
                combined_temps,
                fault_cycle,
                hybrid_cycle,
                out_path=str(cycle_path),
                export_pdf=export_pdf,
                export_png=export_png,
            )
            extra_paths.append(Path(cycle_result))

    try:
        summary_dir = out_path.parent
        has_summary = any((summary_dir / name).exists() for name in SUMMARY_CANDIDATES)
        if not has_summary:
            try:
                from bms_mod.summary import update_summary_excel as _update_summary_excel  # type: ignore
                _update_summary_excel(report_path=str(out_path), cells_res=cells_res, aux_res=aux_res, hybrid_meta=hybrid_section.get("meta") if isinstance(hybrid_section, dict) else None)
                self_log = globals().get("print", print)
                self_log("[SUMMARY] fallback created Summary.xlsx")
            except Exception:
                pass
    except Exception:
        pass

    try:
        summary_json = Path(root) / "_temps_summary.json"
        if summary_json.exists():
            summary_json.unlink(missing_ok=True)
        base_dir = out_path.parent
        cycle_hybrid_dir = base_dir / "hybrid_soc_cycles"
        if cycle_hybrid_dir.exists():
            shutil.rmtree(cycle_hybrid_dir, ignore_errors=True)
        hybrid_base_dir = base_dir / "hybrid_soc"
        if hybrid_base_dir.exists():
            shutil.rmtree(hybrid_base_dir, ignore_errors=True)
        for p in base_dir.glob("hybrid_soc_*"):
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
    except Exception:
        pass

    return Path(path), extra_paths


# ---------------------- CLI 专用逻辑 ---------------------- #


def _iter_dataset_items(raw_paths: Iterable[Path]) -> list[Path]:
    """将用户输入路径展开为可处理的目录/压缩包列表。"""
    collected: list[Path] = []
    seen: set[str] = set()

    def _push(p: Path):
        key = str(p.resolve())
        if key not in seen:
            collected.append(p)
            seen.add(key)

    for p in raw_paths:
        try:
            p = p.expanduser()
        except Exception:
            pass
        if not p.exists():
            print(f"[WARN] 跳过不存在的路径：{p}")
            continue
        if p.is_file() and p.suffix.lower() in (".zip", ".rar"):
            _push(p)
            continue
        if p.is_dir():
            root = _find_dataset_root(p)
            if root:
                _push(root)
                continue
            # 若不是数据根目录，则尝试展开其子项
            children = []
            try:
                children = sorted(p.iterdir(), key=lambda x: x.name)
            except Exception:
                children = []
            added_here = False
            for child in children:
                if child.is_file() and child.suffix.lower() in (".zip", ".rar"):
                    _push(child)
                    added_here = True
                elif child.is_dir() and _is_dataset_root(child):
                    _push(child)
                    added_here = True
            if not added_here:
                if not children:
                    print(f"[WARN] {p} 下未找到可处理的目录或压缩包")
            continue
        print(f"[WARN] 跳过不支持的路径：{p}")
    return collected


def _collect_extra_tables(tables_dir: Optional[Path], table_csvs: list[str]) -> list[Path]:
    files: list[Path] = []
    seen: set[str] = set()
    if tables_dir and tables_dir.is_dir():
        for f in sorted(tables_dir.glob("*.csv")):
            key = str(f.resolve())
            if key not in seen:
                files.append(f)
                seen.add(key)
    for item in table_csvs:
        p = Path(item).expanduser()
        if p.is_file() and p.suffix.lower() == ".csv":
            key = str(p.resolve())
            if key not in seen:
                files.append(p)
                seen.add(key)
    return files


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="RackEye 命令行批量运行（中文），功能与 GUI 对齐。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "inputs", nargs="+",
        help="待处理的数据目录/ZIP/RAR，或包含这些条目的父目录（会自动展开其中的子目录和压缩包）。"
    )
    parser.add_argument(
        "-o", "--output-dir", dest="output_dir", type=Path,
        help="输出目录；未指定时使用脚本所在目录的 test report"
    )
    parser.add_argument(
        "--tables-dir", type=Path, help="表计 CSV 所在目录（会自动收集其中全部 .csv）"
    )
    parser.add_argument(
        "--table-csv", action="append", default=[], help="单个表计 CSV 文件（可多次传入）"
    )
    parser.add_argument(
        "--unit-scale", type=float, default=0.001, help="unit_scale，默认 0.001"
    )
    parser.add_argument(
        "--first-only", action="store_true", help="仅首条曲线（first_only）"
    )
    parser.add_argument(
        "--annotate-abnormal", action="store_true", help="标注异常（annotate_abnormal）"
    )
    parser.add_argument(
        "--export-pdf", action="store_true", help="同时导出 PDF"
    )
    parser.add_argument(
        "--export-png", action="store_true", help="同时导出 PNG"
    )
    parser.add_argument(
        "--dual-en", action="store_true", help="同时运行英文版（使用内置英文管线）"
    )
    parser.add_argument(
        "--partner-outdir", type=Path, help="英文版输出目录；未指定时按 _cn/_en 或 report_cn/report_en 规则镜像"
    )
    parser.add_argument(
        "--no-merge", action="store_true", help="关闭“时间差 <= 5 分钟自动合并”逻辑"
    )
    parser.add_argument(
        "--merge-gap-min", type=float, default=5.0, help="自动合并的时间差阈值（分钟）"
    )
    parser.add_argument(
        "--tmp-base", type=Path, help="临时目录（不指定则使用系统临时目录/rackeye_batch_tmp）"
    )
    return parser


def run_batch_cli(
    inputs: list[Path],
    output_dir: Optional[Path],
    unit_scale: float,
    first_only: bool,
    annotate_abnormal: bool,
    export_pdf: bool,
    export_png: bool,
    dual_en: bool,
    partner_outdir: Optional[Path],
    extra_tables: list[Path],
    auto_merge: bool,
    merge_gap_min: float,
    tmp_base: Optional[Path] = None,
) -> tuple[int, int]:
    tmp_base = tmp_base or (Path(tempfile.gettempdir()) / "rackeye_batch_tmp")
    tmp_base.mkdir(parents=True, exist_ok=True)

    items = _iter_dataset_items(inputs)
    if not items:
        print("[ERROR] 没有找到可处理的目录或压缩包。")
        return (0, len(inputs) or 1)

    out_dir = output_dir or (Path(__file__).resolve().parent / "test report")
    out_dir = _normalize_cn_outdir(out_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        print(f"[WARN] 创建输出目录失败：{exc}")
    print(f"[中文输出目录] {out_dir}")

    partner_out_dir = partner_outdir
    if dual_en:
        if partner_out_dir is None and out_dir is not None:
            partner_out_dir = _mirror_outdir(out_dir, prefer="en")
        if partner_out_dir:
            partner_out_dir = _normalize_en_outdir(partner_out_dir)
            print(f"[英文输出目录] {partner_out_dir}")

    ok = 0
    fail = 0
    pending: Optional[tuple[Path, Optional[Path], tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]]] = None

    def _process_root(use_root: Path, cleanup_dirs: list[Path | None]):
        nonlocal ok, fail
        try:
            out_path, extra_outputs = _process_one_dataset(
                use_root,
                unit_scale=unit_scale,
                first_only=first_only,
                annotate_abnormal=annotate_abnormal,
                out_dir=out_dir,
                export_pdf=export_pdf,
                export_png=export_png,
                extra_table_files=extra_tables,
            )
            print(f"[OK] 输出：{out_path}")
            for extra in extra_outputs:
                print(f"[OK] 子循环报告：{extra}")
            if dual_en:
                try:
                    p_out, p_extra = _run_partner_subprocess(
                        use_root,
                        partner_out_dir,
                        unit_scale,
                        first_only,
                        annotate_abnormal,
                        export_pdf,
                        export_png,
                        extra_table_files=extra_tables,
                    )
                    print(f"[OK] 英文版输出：{p_out}")
                    for extra in p_extra:
                        print(f"[OK] 英文版子循环：{extra}")
                except Exception as exc:
                    buf = io.StringIO()
                    traceback.print_exc(file=buf)
                    print(f"[WARN] 英文版生成失败: {exc}\n{buf.getvalue()}")
            ok += 1
        except Exception as e:
            fail += 1
            buf = io.StringIO()
            traceback.print_exc(file=buf)
            print(f"[FAIL] {use_root}: {e}\n{buf.getvalue()}")
        finally:
            for cd in cleanup_dirs:
                if cd and cd.exists():
                    try:
                        shutil.rmtree(cd, ignore_errors=True)
                    except Exception:
                        pass

    for it in items:
        try:
            print(f"[开始] {it}")
            root: Path
            cleanup_dir: Path | None = None
            if it.is_file() and it.suffix.lower() in ('.zip', '.rar'):
                root = _extract_archive_to_temp(it, tmp_base)
                cleanup_dir = root.parent if root.name.lower() == 'data' else root
            else:
                r = _find_dataset_root(it)
                if r is None:
                    raise RuntimeError("未识别为数据根目录：需要包含 CellVoltageLogs/ 等子目录")
                root = r
            tr = _quick_dataset_range(root)
            if auto_merge and pending and _should_merge_ranges(pending[2], tr, tol_min=merge_gap_min):
                merged_root = _merge_dataset_roots(tmp_base, [pending[0], root])
                print(f"[合并] {pending[0].name} + {root.name}（时间差<= {merge_gap_min}min）")
                _process_root(merged_root, [pending[1], cleanup_dir, merged_root])
                pending = None
                continue
            else:
                if pending:
                    _process_root(pending[0], [pending[1]])
            pending = (root, cleanup_dir, tr)
        except Exception as e:
            fail += 1
            buf = io.StringIO()
            traceback.print_exc(file=buf)
            print(f"[FAIL] {it}: {e}\n{buf.getvalue()}")
    if pending:
        _process_root(pending[0], [pending[1]])

    if out_dir:
        _run_voltage_cluster_once(out_dir, lambda msg: print(msg), prefix="[汇总]")
    if dual_en and partner_out_dir:
        script_partner = None
        runner = _find_partner_runner()
        if runner:
            cand = runner.parent / "voltage_cluster_en.py"
            if cand.exists():
                script_partner = cand
        if script_partner is None:
            cand = Path(__file__).resolve().parent / "voltage_cluster_en.py"
            if cand.exists():
                script_partner = cand
        _run_voltage_cluster_once(partner_out_dir, lambda msg: print(msg), prefix="[英文版汇总]", script_path=script_partner)

    print(f"完成：成功 {ok}，失败 {fail}")
    return ok, fail


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    extra_tables = _collect_extra_tables(args.tables_dir, args.table_csv)
    inputs = [Path(p) for p in args.inputs]

    ok, fail = run_batch_cli(
        inputs=inputs,
        output_dir=args.output_dir,
        unit_scale=args.unit_scale,
        first_only=args.first_only,
        annotate_abnormal=args.annotate_abnormal,
        export_pdf=args.export_pdf,
        export_png=args.export_png,
        dual_en=args.dual_en,
        partner_outdir=args.partner_outdir,
        extra_tables=extra_tables,
        auto_merge=not args.no_merge,
        merge_gap_min=args.merge_gap_min,
        tmp_base=args.tmp_base,
    )
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
