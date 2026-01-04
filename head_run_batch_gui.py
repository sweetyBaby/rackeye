#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Batch GUI for RackEye reports.

Features:
- Add multiple dataset roots (folders) or ZIP files
- For each dataset, run the existing Cells + Aux + Temps pipeline
- Save outputs next to dataset or into a user-chosen output dir

Notes:
- Dataset root is a folder that contains subfolders like CellVoltageLogs/, AuxDataLogs/, Temp1Logs/Temp2Logs/Temp3Logs
- If a ZIP is provided, it will be extracted to a temp folder for processing
"""

from __future__ import annotations
import os
import sys
import io
import zipfile
import shutil
import importlib.util
import tempfile
import subprocess
import json
from pathlib import Path
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import queue
from typing import Optional
import pandas as pd

# Optional: enable native drag-and-drop (files dropped into the list box)
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    _DND_AVAILABLE = True
except Exception:
    DND_FILES = None
    TkinterDnD = None
    _DND_AVAILABLE = False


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
CONFIG_FILENAME = ".rackeye_last_outdir.json"


def _is_dataset_root(p: Path) -> bool:
    """Heuristic: directory has at least one of the expected subfolders or CSVs."""
    if not p.exists() or not p.is_dir():
        return False
    names = {x.name.lower() for x in p.iterdir()} if p.exists() else set()
    needed_any = [
        "cellvoltagelogs", "auxdatalogs", "temp1logs", "temp2logs", "temp3logs",
    ]
    if any(n in names for n in needed_any):
        return True
    # also allow scattered TempXLog*.csv under root
    try:
        if any(f.name.lower().startswith("temp") and f.suffix.lower() == ".csv" for f in p.glob("*.csv")):
            return True
    except Exception:
        pass
    return False


def _find_dataset_root(p: Path) -> Path | None:
    """Return dataset root. Accept directory or directory containing 'data' subdir."""
    if p.is_dir():
        if _is_dataset_root(p):
            return p
        # common case: user selected parent folder containing 'data/'
        sub = p / "data"
        if sub.exists() and sub.is_dir() and _is_dataset_root(sub):
            return sub
    return None


def _quick_dataset_range(root: Path) -> tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]:
    """Best-effort read min/max _Time from CellVoltageLogs CSVs without full analysis."""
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
                # first data line
                for line in fh:
                    if not line.strip():
                        continue
                    parts = line.strip().split(",")
                    if col_idx < len(parts):
                        ts = pd.to_datetime(parts[col_idx], errors="coerce")
                        if pd.notna(ts):
                            t_min = ts if (t_min is None or ts < t_min) else t_min
                            break
                # last data line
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
    """Decide whether two datasets are close enough to merge (head-tail <= tol_min)."""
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
    """Merge multiple dataset folders into a temp root."""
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
    """Mirror report_cn <-> report_en in a path; fallback to sibling."""
    token_cn, token_en = "report_cn", "report_en"
    parts = list(out_dir.resolve().parts)
    if token_cn in parts:
        parts = [token_en if p == token_cn else p for p in parts]
        return Path(*parts)
    if token_en in parts:
        parts = [token_cn if p == token_en else p for p in parts]
        return Path(*parts)
    target_token = token_en if prefer == "en" else token_cn
    return out_dir.resolve().parent / target_token / out_dir.name


def _load_partner_processor() -> Optional[callable]:
    """Load the English runner's _process_one_dataset to reuse the pipeline."""
    partner_dir = Path(__file__).resolve().parent.parent / "RackEye_en"
    runner = partner_dir / "run_batch_gui.py"
    if not runner.exists():
        return None
    try:
        sys.path.insert(0, str(partner_dir))
        spec = importlib.util.spec_from_file_location("rackeye_partner_runner", runner)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore
            return getattr(mod, "_process_one_dataset", None)
    except Exception:
        return None
    finally:
        try:
            sys.path.remove(str(partner_dir))
        except Exception:
            pass
    return None


def _run_partner_subprocess(partner_repo: str, root: Path, out_dir: Optional[Path], unit: float, first_only: bool,
                            annotate_abnormal: bool, export_pdf: bool, export_png: bool,
                            extra_table_files: Optional[list[Path]] = None) -> tuple[Optional[Path], list[Path]]:
    """Invoke partner project in a separate interpreter to avoid module collisions."""
    partner_dir = Path(__file__).resolve().parent.parent / partner_repo
    runner = partner_dir / "run_batch_gui.py"
    if not runner.exists():
        raise FileNotFoundError(f"Partner runner not found: {runner}")
    code = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(r'{partner_dir}')))
import run_batch_gui as rg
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
out_path, extras = rg._process_one_dataset(
    root,
    unit_scale=unit,
    first_only=first_only,
    annotate_abnormal=annotate_abnormal,
    out_dir=out_dir,
    export_pdf=export_pdf,
    export_png=export_png,
    extra_table_files=extra_tables,
)
print(json.dumps({{"out": str(out_path), "extras": [str(p) for p in extras]}}))
""".format(partner_dir=str(partner_dir))
    args = [
        sys.executable,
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
    res = subprocess.run(args, capture_output=True, text=True)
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
    """Run voltage_cluster in-process to avoid spawning another GUI."""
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
    try:
        spec = importlib.util.spec_from_file_location("rackeye_voltage_cluster", script_path)
        if not spec or not spec.loader:
            raise RuntimeError("无法加载 voltage_cluster 模块")
        module = importlib.util.module_from_spec(spec)
        argv_prev = sys.argv[:]
        sys.argv = [str(script_path), "--summary", str(summary_path), "--outdir", str(out_dir)]
        from io import StringIO
        buf_out, buf_err = StringIO(), StringIO()
        try:
            sys.stdout, sys.stderr = buf_out, buf_err
            spec.loader.exec_module(module)  # type: ignore
            if hasattr(module, "main"):
                module.main()  # type: ignore
        finally:
            sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
            sys.argv = argv_prev
        for line in buf_out.getvalue().splitlines():
            line = line.strip()
            if line:
                log_fn(f"[voltage_cluster] {line}")
        for line in buf_err.getvalue().splitlines():
            line = line.strip()
            if line:
                log_fn(f"[voltage_cluster][ERR] {line}")
        log_fn(f"{prefix} voltage_cluster 完成。")
    except Exception as exc:
        log_fn(f"{prefix} voltage_cluster 失败：{exc}")


def _extract_zip_to_temp(zip_path: Path, base_tmp_dir: Path) -> Path:
    out_dir = base_tmp_dir / (zip_path.stem)
    i = 1
    while out_dir.exists():
        i += 1
        out_dir = base_tmp_dir / f"{zip_path.stem}_{i}"
    out_dir.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(str(zip_path), 'r') as zf:
        zf.extractall(str(out_dir))
    # choose dataset root inside extracted
    # try: if top-level contains exactly one folder and that is dataset root or has 'data/'
    candidates = [p for p in out_dir.iterdir() if p.is_dir()]
    if len(candidates) == 1:
        root = _find_dataset_root(candidates[0])
        if root:
            return root
    # else use the extracted dir directly if valid, or search first valid
    root = _find_dataset_root(out_dir)
    if root:
        return root
    for sub in out_dir.rglob("*"):
        if sub.is_dir() and _is_dataset_root(sub):
            return sub
    return out_dir  # best effort; may fail later and be reported


def _extract_archive_to_temp(archive_path: Path, base_tmp_dir: Path) -> Path:
    """支持 ZIP/RAR 的解压。"""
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
            res = subprocess.run(cmd_tpl, capture_output=True, text=True)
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

    if aux_res is not None:
        try:
            metrics = compute_cycle_metrics(cells_res, aux_res)
            cycle_df = metrics.get("cycle_df") if isinstance(metrics, dict) else None
            if isinstance(cycle_df, pd.DataFrame) and len(cycle_df):
                cycle_df = cycle_df.copy().sort_values("charge_start")
                cycle_df = cycle_df.reset_index(drop=True)
                for idx, row in cycle_df.iterrows():
                    start = _clean_ts(row.get("charge_start"))
                    if start is None:
                        continue
                    next_start = _clean_ts(cycle_df.iloc[idx + 1]["charge_start"]) if idx + 1 < len(cycle_df) else None
                    windows.append((start, next_start))
        except Exception:
            windows = []

    if len(windows) < 2:
        windows = []
        events_df = cells_res.get("events") if isinstance(cells_res, dict) else None
        if isinstance(events_df, pd.DataFrame) and len(events_df):
            ev = events_df.copy()
            ev["time"] = pd.to_datetime(ev["time"], errors="coerce")
            starts = ev[ev["event_type"] == "charge_start"]["time"].dropna().drop_duplicates().sort_values()
            if len(starts) >= 2:
                starts_list = list(starts)
                for idx, start in enumerate(starts_list):
                    next_start = starts_list[idx + 1] if idx + 1 < len(starts_list) else None
                    windows.append((start, next_start))

    cleaned = []
    for start, end in windows:
        if start is None:
            continue
        if end is not None and end <= start:
            end = None
        cleaned.append((start, end))
    cleaned.sort(key=lambda item: item[0])
    return cleaned


def _process_one_dataset(root: Path,
                         unit_scale: float = 1e-3,
                         first_only: bool = False,
                         annotate_abnormal: bool = False,
                         out_dir: Path | None = None,
                         export_pdf: bool = False,
                         export_png: bool = False,
                         extra_table_files: Optional[list[Path]] = None) -> tuple[Path, list[Path]]:
    """Run the merged single report for one dataset root and return output path."""
    root = root.resolve()
    cells_dir = root / "CellVoltageLogs"
    aux_dir = root / "AuxDataLogs"

    if not cells_dir.is_dir():
        raise RuntimeError(f"未找到 Cells 目录: {cells_dir}")

    # 1) Cells
    cells_res = cells.analyze_cells(
        str(cells_dir), unit_scale=unit_scale, first_only=first_only, annotate_abnormal=annotate_abnormal
    )
    # 2) Aux (optional)
    aux_res = aux_mod.analyze_aux(str(aux_dir)) if aux_dir.is_dir() else None
    # 额外指定的表计文件，写入结果供后续效率分析使用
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

    # Cycle metrics (for summary decisions and potential split)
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

    # 3) Temps + T2 heatmap sections
    events_df = _extract_events_payload(cells_res)
    temps_section = temps.render_section(root=str(root), events_df=events_df)
    heatmap_section = t2_heatmap.render_section(root=str(root), events_df=events_df)
    temps_section = {
        "styles": temps_section.get("styles", []) + heatmap_section.get("styles", []),
        "body": temps_section.get("body", "") + heatmap_section.get("body", ""),
    }

    # 电芯聚类概览（单次测试内）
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


    # 4) 故障统计（可选）
    fault_dir = root / "FaultLogs"
    fault_section = None
    if fault_dir.is_dir():
        try:
            fault_section = faults.render_section(root=str(root), sub="FaultLogs", events=events_df)
        except Exception as exc:
            print("[Batch] 故障报告嵌入失败:", exc)
    else:
        print("[Batch] 未找到故障日志目录:", fault_dir)

    # Detect cycles (用于后续拆分)
    cycle_windows = _detect_cycle_windows(cells_res, aux_res)
    # 如果识别到 >=2 个循环窗口，就生成子循环报告；cycle_count 仅作参考
    multi_cycle = len(cycle_windows) >= 2

    # 5) Output naming
    try:
        auto_name = _auto_report_name(cells_res["data"])  # e.g. 2025.9.12 _08-54_test.html
    except Exception:
        auto_name = "final_report_test.html"

    if multi_cycle:
        auto_name = _append_suffix_to_filename(auto_name, "sum")

    if out_dir is None:
        out_path = root / auto_name
    else:
        out_dir.mkdir(parents=True, exist_ok=True)
        # 遵循以往命名，仅使用自动报告名，不再添加数据集前缀
        out_path = out_dir / auto_name

    # 6) Compose merged HTML
    hybrid_base = out_path.parent / "hybrid_soc"
    hybrid_section = dvdq_embed.run_hybrid_section_with_opts(root, hybrid_base, events=events_df, cleanup=True)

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
            hybrid_cycle = dvdq_embed.run_hybrid_section_with_opts(
                root,
                base_cycle_hybrid_dir / f"cycle{idx}",
                events=events_cycle,
                cleanup=True,
                time_window=(start_ts, end_ts),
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
            # if main section failed, still show per-cycle results (no body duplication)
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

    # Ensure summary workbook exists (best-effort)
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

    # Cleanup temp summary JSON if produced
    try:
        summary_json = Path(root) / "_temps_summary.json"
        if summary_json.exists():
            summary_json.unlink(missing_ok=True)
        # Cleanup per-cycle hybrid artifacts (summary already embedded)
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


class BatchApp:
    def __init__(self, master: tk.Tk):
        self.master = master
        master.title("RackEye 批量报告生成器")
        master.geometry("780x520")

        self.items: list[Path] = []
        self.tmp_base = Path(tempfile.gettempdir()) / "rackeye_batch_tmp"
        self.tmp_base.mkdir(parents=True, exist_ok=True)
        self._config_path = Path(__file__).resolve().parent / CONFIG_FILENAME
        self._batch_outdir: Path | None = None
        self._cluster_thread: threading.Thread | None = None

        # Background worker state (to keep GUI responsive)
        self._q: queue.Queue[tuple[str, object]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self.extra_tables: list[Path] = []

        # Controls
        frm = ttk.Frame(master)
        frm.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # Buttons row
        top = ttk.Frame(frm)
        top.pack(fill=tk.X)
        ttk.Button(top, text="添加目录", command=self.add_dirs).pack(side=tk.LEFT)
        ttk.Button(top, text="添加ZIP文件", command=self.add_zips).pack(side=tk.LEFT, padx=(8,0))
        ttk.Button(top, text="删除选中", command=self.remove_selected).pack(side=tk.LEFT, padx=(8,0))
        ttk.Button(top, text="清除", command=self.clear_all).pack(side=tk.LEFT, padx=(8,0))

        # Listbox (supports drag-and-drop when tkinterdnd2 is available)
        mid = ttk.Frame(frm)
        mid.pack(fill=tk.BOTH, expand=True, pady=(8,6))
        self.listbox = tk.Listbox(mid, selectmode=tk.EXTENDED)
        self.listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb = ttk.Scrollbar(mid, orient=tk.VERTICAL, command=self.listbox.yview)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.listbox.config(yscrollcommand=sb.set)

        # DnD setup
        self._dnd_enabled = False
        if _DND_AVAILABLE:
            try:
                self.listbox.drop_target_register(DND_FILES)
                self.listbox.dnd_bind('<<Drop>>', self._on_drop)
                self._dnd_enabled = True
            except Exception:
                self._dnd_enabled = False
        hint = ttk.Label(
            frm,
            text=("拖拽可用: 是" if self._dnd_enabled else "拖拽可用: 否（pip install tkinterdnd2）"),
            foreground=("#2ca02c" if self._dnd_enabled else "#d62728"),
        )
        hint.pack(anchor=tk.W)

        # Options
        opt = ttk.LabelFrame(frm, text="选项")
        opt.pack(fill=tk.X, pady=(4,6))
        self.var_unit = tk.StringVar(value="0.001")
        self.chk_first = tk.BooleanVar(value=False)
        self.chk_abn = tk.BooleanVar(value=False)
        self.chk_pdf = tk.BooleanVar(value=False)
        self.chk_png = tk.BooleanVar(value=False)
        self.chk_dual_en = tk.BooleanVar(value=False)
        ttk.Label(opt, text="单位缩放 unit_scale:").grid(row=0, column=0, sticky=tk.W, padx=6, pady=4)
        ttk.Entry(opt, textvariable=self.var_unit, width=10).grid(row=0, column=1, sticky=tk.W)
        ttk.Checkbutton(opt, text="仅首条曲线(first_only)", variable=self.chk_first).grid(row=0, column=2, sticky=tk.W, padx=12)
        ttk.Checkbutton(opt, text="标注异常(annotate_abnormal)", variable=self.chk_abn).grid(row=0, column=3, sticky=tk.W, padx=12)

        # 固定输出目录：当前程序所在文件夹的 "test report"
        self.default_outdir = Path(__file__).resolve().parent / "test report"
        self.var_outdir = tk.StringVar(value=str(self.default_outdir))
        ttk.Checkbutton(opt, text="导出 PDF", variable=self.chk_pdf).grid(row=2, column=0, sticky=tk.W, padx=6, pady=4)
        ttk.Checkbutton(opt, text="导出 PNG", variable=self.chk_png).grid(row=2, column=1, sticky=tk.W, padx=6, pady=4)
        ttk.Checkbutton(opt, text="同时运行英文版", variable=self.chk_dual_en).grid(row=2, column=2, sticky=tk.W, padx=6, pady=4)
        outfrm = ttk.Frame(opt)
        outfrm.grid(row=1, column=0, columnspan=4, sticky=tk.EW, padx=6, pady=(2,6))
        outfrm.columnconfigure(1, weight=1)
        # 可选：使用自定义输出目录（默认保存在数据集目录）
        self.use_outdir = tk.BooleanVar(value=False)
        try:
            ttk.Checkbutton(outfrm, text="使用自定义输出目录", variable=self.use_outdir, command=self._toggle_outdir).grid(row=0, column=3, sticky=tk.W, padx=(8,0))
        except Exception:
            pass
        ttk.Label(outfrm, text="输出目录(固定):").grid(row=0, column=0, sticky=tk.W)
        self.out_entry = ttk.Entry(outfrm, textvariable=self.var_outdir)
        self.out_entry.grid(row=0, column=1, sticky=tk.EW, padx=(6,6))
        self.out_entry.configure(state=tk.DISABLED)
        self.out_btn = ttk.Button(outfrm, text="选择...", command=self.choose_outdir)
        self.out_btn.grid(row=0, column=2)
        self.out_btn.configure(state=tk.DISABLED)
        self._load_last_outdir()
        try:
            self._toggle_outdir()
        except Exception:
            pass
        if _DND_AVAILABLE:
            try:
                self.out_entry.drop_target_register(DND_FILES)
                self.out_entry.dnd_bind('<<Drop>>', self._on_drop_outdir)
            except Exception:
                pass

        # 额外表计 CSV（可选）
        self.var_tables = tk.StringVar(value="未选择表计文件")
        tblfrm = ttk.Frame(opt)
        tblfrm.grid(row=3, column=0, columnspan=4, sticky=tk.EW, padx=6, pady=(2,4))
        ttk.Button(tblfrm, text="选择表计CSV", command=self.choose_tables).pack(side=tk.LEFT)
        ttk.Button(tblfrm, text="清空", command=self.clear_tables).pack(side=tk.LEFT, padx=6)
        self.tbl_label = ttk.Label(tblfrm, textvariable=self.var_tables, foreground="#555")
        self.tbl_label.pack(side=tk.LEFT, padx=8)
        if _DND_AVAILABLE:
            try:
                self.tbl_label.drop_target_register(DND_FILES)
                self.tbl_label.dnd_bind('<<Drop>>', self._on_drop_tables)
            except Exception:
                pass

        # Run
        runfrm = ttk.Frame(frm)
        runfrm.pack(fill=tk.X)
        # Progress bar + label to indicate batch progress
        self.progress = ttk.Progressbar(runfrm, mode='determinate', length=240)
        self.progress.pack(side=tk.LEFT, padx=(12,6))
        self.progress_label = ttk.Label(runfrm, text="0/0")
        self.progress_label.pack(side=tk.LEFT)
        # Busy indicator to show activity (indeterminate)
        self.busy = ttk.Progressbar(runfrm, mode='indeterminate', length=120)
        self.busy.pack(side=tk.LEFT, padx=(10,0))
        ttk.Button(runfrm, text="开始处理", command=self.run_batch).pack(side=tk.LEFT, padx=(12,0))

        # Log
        self.log = tk.Text(frm, height=10)
        self.log.pack(fill=tk.BOTH, expand=False, pady=(8,0))

        # Seed from argv (support drag files to exe)
        if len(sys.argv) > 1:
            self._add_paths_from_argv(sys.argv[1:])

    # ------------- UI helpers -------------
    def _add_paths_from_argv(self, paths: list[str]):
        new = []
        for p in paths:
            try:
                pp = Path(p)
                if pp.exists() and (pp.is_dir() or (pp.is_file() and pp.suffix.lower() == '.zip')):
                    new.append(pp)
            except Exception:
                continue
        self._append_items(new)

    def _append_items(self, paths: list[Path]):
        for p in paths:
            if p not in self.items:
                self.items.append(p)
                self.listbox.insert(tk.END, str(p))

    def _parse_drop_paths(self, data: str) -> list[Path]:
        """Parse DND_FILES string. Handles brace-wrapped Windows paths with spaces.
        Examples:
          '{C:\\A B\\data} {D:\\x.zip}' or 'C:\\a\\b D:\\c.zip'
        """
        items = []
        buf = ''
        brace = 0
        for ch in data:
            if ch == '{':
                if brace == 0 and buf.strip():
                    items.append(buf.strip())
                    buf = ''
                brace += 1
                continue
            if ch == '}':
                brace = max(0, brace - 1)
                if brace == 0:
                    if buf:
                        items.append(buf)
                        buf = ''
                continue
            if brace > 0:
                buf += ch
            else:
                if ch.isspace():
                    if buf:
                        items.append(buf)
                        buf = ''
                else:
                    buf += ch
        if buf:
            items.append(buf)
        out = []
        for s in items:
            try:
                p = Path(s)
                if p.exists():
                    out.append(p)
            except Exception:
                continue
        return out

    def _on_drop(self, event):
        try:
            paths = self._parse_drop_paths(event.data)
            if not paths:
                return
            self._append_items(paths)
            self._log(f"[添加] 拖拽 {len(paths)} 项")
        except Exception as e:
            self._log(f"[拖拽失败] {e}")

    def _apply_outdir_path(self, target: Path) -> bool:
        try:
            if target.is_file():
                target = target.parent
            if not target.exists():
                return False
            resolved = target.expanduser().resolve()
            self.var_outdir.set(str(resolved))
            if getattr(self, 'use_outdir', None):
                self.use_outdir.set(True)
                self._toggle_outdir()
            self._log(f"[输出目录] 已切换到: {resolved}")
            return True
        except Exception as exc:
            self._log(f"[输出目录] 解析失败: {exc}")
            return False

    def _on_drop_outdir(self, event):
        try:
            paths = self._parse_drop_paths(event.data)
            if not paths:
                return
            for p in paths:
                if self._apply_outdir_path(p):
                    break
        except Exception as exc:
            self._log(f"[输出目录拖拽失败] {exc}")

    def add_dirs(self):
        # Tk does not support multi-select directories; allow repeated picking
        p = filedialog.askdirectory(title="选择数据目录（含 CellVoltageLogs/ 等）")
        if p:
            self._append_items([Path(p)])

    def add_zips(self):
        files = filedialog.askopenfilenames(
            title="选择压缩文件（ZIP/RAR）",
            filetypes=[("压缩文件", "*.zip *.rar"), ("ZIP 文件", "*.zip"), ("RAR 文件", "*.rar"), ("所有文件", "*.*")]
        )
        if files:
            self._append_items([Path(f) for f in files])

    def remove_selected(self):
        sel = list(self.listbox.curselection())
        sel.sort(reverse=True)
        for i in sel:
            try:
                del self.items[i]
                self.listbox.delete(i)
            except Exception:
                pass

    def clear_all(self):
        self.items.clear()
        self.listbox.delete(0, tk.END)

    def choose_tables(self):
        files = filedialog.askopenfilenames(
            title="选择表计 CSV（如 20251203-001table_3.csv）",
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")],
        )
        if files:
            self.extra_tables = [Path(f).expanduser() for f in files]
            self.var_tables.set(f"已选 {len(self.extra_tables)} 个表计文件")
        else:
            if not self.extra_tables:
                self.var_tables.set("未选择表计文件")

    def clear_tables(self):
        self.extra_tables = []
        self.var_tables.set("未选择表计文件")

    def _on_drop_tables(self, event):
        try:
            paths = [p for p in self._parse_drop_paths(event.data) if p.suffix.lower() == ".csv"]
            if not paths:
                return
            new = []
            for p in paths:
                if p.is_file() and p not in self.extra_tables:
                    self.extra_tables.append(p)
                    new.append(p)
            if new:
                self.var_tables.set(f"已选 {len(self.extra_tables)} 个表计文件")
                self._log(f"[表计CSV] 拖拽加入 {len(new)} 个文件")
        except Exception as exc:
            self._log(f"[表计CSV拖拽失败] {exc}")

    def _toggle_outdir(self):
        state = (tk.NORMAL if getattr(self, 'use_outdir', None) and self.use_outdir.get() else tk.DISABLED)
        try:
            self.out_entry.configure(state=state)
            self.out_btn.configure(state=state)
        except Exception:
            pass

    def choose_outdir(self):
        p = filedialog.askdirectory(title="选择输出目录")
        if p:
            self.var_outdir.set(p)

    @staticmethod
    def _normalize_path_entry(value: str) -> str:
        """Clean up manual path input, stripping quotes and expanding ~."""
        if not value:
            return ""
        cleaned = value.strip()
        if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
            cleaned = cleaned[1:-1].strip()
        return os.path.expanduser(cleaned)

    def _load_last_outdir(self):
        try:
            if self._config_path.exists():
                data = json.loads(self._config_path.read_text(encoding="utf-8"))
                path_value = self._normalize_path_entry(str(data.get("path", "")))
                if path_value:
                    self.var_outdir.set(path_value)
                if getattr(self, 'use_outdir', None):
                    self.use_outdir.set(bool(data.get("use_custom", False)))
                try:
                    self.chk_pdf.set(bool(data.get("export_pdf", False)))
                    self.chk_png.set(bool(data.get("export_png", False)))
                    self.chk_dual_en.set(bool(data.get("dual_en", False)))
                except Exception:
                    pass
                self._toggle_outdir()
        except Exception:
            pass

    def _save_last_outdir(self, path: Path, using_custom: bool):
        try:
            payload = {
                "path": str(path),
                "use_custom": bool(using_custom),
                "export_pdf": bool(self.chk_pdf.get()),
                "export_png": bool(self.chk_png.get()),
                "dual_en": bool(self.chk_dual_en.get()),
            }
            self._config_path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass

    def _find_summary_file(self, out_dir: Path) -> Path | None:
        for name in SUMMARY_CANDIDATES:
            candidate = out_dir / name
            if candidate.exists():
                return candidate
        return None

    def _start_voltage_cluster_task(self):
        out_dir = getattr(self, "_batch_outdir", None)
        if not isinstance(out_dir, Path):
            return
        if self._cluster_thread and self._cluster_thread.is_alive():
            return

        def _runner():
            def post(msg: str):
                self.master.after(0, lambda m=msg: self._log(m))

            try:
                _run_voltage_cluster_once(out_dir, post, prefix="[汇总]")
            except Exception as exc:
                post(f"[汇总] voltage_cluster 执行失败：{exc}")

        self._cluster_thread = threading.Thread(target=_runner, daemon=True)
        self._cluster_thread.start()

    def _log(self, s: str):
        self.log.insert(tk.END, s + "\n")
        self.log.see(tk.END)
        self.log.update_idletasks()

    def _disable_all(self, flag: bool):
        state = tk.DISABLED if flag else tk.NORMAL
        for child in self.master.winfo_children():
            try:
                child.configure(state=state)
            except Exception:
                pass
        # Keep log writable even when disabled
        self.log.configure(state=tk.NORMAL)

    def run_batch(self):
        if not self.items:
            messagebox.showwarning("提示", "请先添加目录或ZIP文件")
            return
        try:
            unit = float(self.var_unit.get().strip())
        except Exception:
            messagebox.showerror("错误", f"单位缩放填写不合法: {self.var_unit.get()}")
            return
        # 输出路径：未勾选→保存到程序同目录的“test report”；勾选→使用自定义目录
        out_dir = self.default_outdir
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        try:
            if getattr(self, 'use_outdir', None) and self.use_outdir.get():
                od = self._normalize_path_entry(self.var_outdir.get())
                if od:
                    out_dir = Path(od).expanduser()
                    out_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        try:
            use_custom = bool(getattr(self, 'use_outdir', None) and self.use_outdir.get())
        except Exception:
            use_custom = False
        self._batch_outdir = out_dir
        self._save_last_outdir(out_dir, use_custom)

        # 启动后台线程，避免阻塞 Tk 主线程
        self._disable_all(True)
        self._stop_evt.clear()
        items_copy = list(self.items)
        # 初始化进度条
        self._progress_total = len(items_copy)
        self._progress_done = 0
        self.progress.configure(mode='determinate', maximum=max(1, self._progress_total), value=0)
        self.progress_label.configure(text=f"{self._progress_done}/{self._progress_total}")
        # start busy spinner
        try:
            self.busy.start(12)
        except Exception:
            pass
        partner_repo = "RackEye_en" if self.chk_dual_en.get() else None
        partner_out_dir = None
        if out_dir is not None and partner_repo is not None:
            partner_out_dir = _mirror_outdir(out_dir, prefer="en")
        opts = dict(unit=unit,
                    first=self.chk_first.get(),
                    abn=self.chk_abn.get(),
                    out_dir=out_dir,
                    export_pdf=self.chk_pdf.get(),
                    export_png=self.chk_png.get(),
                    partner_repo=partner_repo,
                    partner_out_dir=partner_out_dir)

        def _worker():
            ok = 0
            fail = 0
            pending: Optional[tuple[Path, Optional[Path], tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]]] = None

            def _process_root(use_root: Path, cleanup_dirs: list[Path | None]):
                nonlocal ok, fail
                try:
                    out_path, extra_outputs = _process_one_dataset(
                        use_root,
                        unit_scale=opts["unit"],
                        first_only=opts["first"],
                        annotate_abnormal=opts["abn"],
                        out_dir=opts["out_dir"],
                        export_pdf=opts["export_pdf"],
                        export_png=opts["export_png"],
                        extra_table_files=self.extra_tables,
                    )
                    self._q.put(("log", f"[OK] 输出：{out_path}"))
                    for extra in extra_outputs:
                        self._q.put(("log", f"[OK] 子循环报告：{extra}"))
                    if opts.get("partner_repo"):
                        try:
                            p_out, p_extra = _run_partner_subprocess(
                                opts["partner_repo"],
                                use_root,
                                opts["partner_out_dir"],
                                opts["unit"],
                                opts["first"],
                                opts["abn"],
                                opts["export_pdf"],
                                opts["export_png"],
                                extra_table_files=self.extra_tables,
                            )
                            self._q.put(("log", f"[OK] 英文版输出：{p_out}"))
                            for extra in p_extra:
                                self._q.put(("log", f"[OK] 英文版子循环：{extra}"))
                            if p_out and opts.get("partner_out_dir"):
                                script_partner = Path(__file__).resolve().parent.parent / "RackEye_en" / "voltage_cluster.py"
                                _run_voltage_cluster_once(
                                    opts["partner_out_dir"],
                                    lambda msg: self._q.put(("log", msg)),
                                    prefix="[英文版汇总]",
                                    script_path=script_partner
                                )
                        except Exception as exc:
                            buf = io.StringIO()
                            traceback.print_exc(file=buf)
                            self._q.put(("log", f"[WARN] 英文版生成失败: {exc}\n{buf.getvalue()}"))
                    ok += 1
                except Exception as e:
                    fail += 1
                    buf = io.StringIO()
                    traceback.print_exc(file=buf)
                    self._q.put(("log", f"[FAIL] {use_root}: {e}\n{buf.getvalue()}"))
                finally:
                    # cleanup merged/tmp dirs
                    for cd in cleanup_dirs:
                        if cd and cd.exists():
                            try:
                                shutil.rmtree(cd, ignore_errors=True)
                            except Exception:
                                pass
                    self._q.put(("prog", 1))

            for it in items_copy:
                if self._stop_evt.is_set():
                    break
                try:
                    self._q.put(("log", f"[开始] {it}"))
                    root: Path
                    cleanup_dir: Path | None = None
                    if it.is_file() and it.suffix.lower() in ('.zip', '.rar'):
                        root = _extract_archive_to_temp(it, self.tmp_base)
                        cleanup_dir = root.parent if root.name.lower() == 'data' else root
                    else:
                        r = _find_dataset_root(it)
                        if r is None:
                            raise RuntimeError("未识别为数据根目录：需要包含 CellVoltageLogs/ 等子目录")
                        root = r
                    tr = _quick_dataset_range(root)
                    if pending:
                        p_root, p_cleanup, p_tr = pending
                        if _should_merge_ranges(p_tr, tr):
                            merged_root = _merge_dataset_roots(self.tmp_base, [p_root, root])
                            self._q.put(("log", f"[合并] {p_root.name} + {root.name}（时间差<=5min）"))
                            _process_root(merged_root, [p_cleanup, cleanup_dir, merged_root])
                            pending = None
                            continue
                        else:
                            _process_root(p_root, [p_cleanup])
                    pending = (root, cleanup_dir, tr)
                except Exception as e:
                    fail += 1
                    buf = io.StringIO()
                    traceback.print_exc(file=buf)
                    self._q.put(("log", f"[FAIL] {it}: {e}\n{buf.getvalue()}"))
                    self._q.put(("prog", 1))
            if pending:
                _process_root(pending[0], [pending[1]])
            self._q.put(("done", {"ok": ok, "fail": fail}))

        self._worker = threading.Thread(target=_worker, daemon=True)
        self._worker.start()
        self.master.after(100, self._poll_worker)
        return

        self._disable_all(True)
        try:
            ok, fail = 0, 0
            for it in list(self.items):
                try:
                    self._log(f"[开始] {it}")
                    root: Path
                    cleanup_dir: Path | None = None
                    if it.is_file() and it.suffix.lower() in ('.zip', '.rar'):
                        root = _extract_archive_to_temp(it, self.tmp_base)
                        cleanup_dir = root.parent if root.name.lower() == 'data' else root
                    else:
                        r = _find_dataset_root(it)
                        if r is None:
                            raise RuntimeError("未识别为数据根目录：需要包含 CellVoltageLogs/ 等子目录")
                        root = r
                    out_path, extra_outputs = _process_one_dataset(
                        root, unit_scale=unit,
                        first_only=self.chk_first.get(),
                        annotate_abnormal=self.chk_abn.get(),
                        out_dir=out_dir,
                        export_pdf=self.chk_pdf.get(),
                        export_png=self.chk_png.get(),
                        extra_table_files=self.extra_tables)
                    self._log(f"[OK] 输出：{out_path}")
                    for extra in extra_outputs:
                        self._log(f"[OK] 子循环报告：{extra}")
                    ok += 1
                    # cleanup extracted ZIP
                    if it.is_file() and it.suffix.lower() == '.zip' and cleanup_dir and cleanup_dir.exists():
                        try:
                            # best effort clean; leave if locked
                            import shutil
                            shutil.rmtree(cleanup_dir, ignore_errors=True)
                        except Exception:
                            pass
                except Exception as e:
                    fail += 1
                    buf = io.StringIO()
                    traceback.print_exc(file=buf)
                    self._log(f"[FAIL] {it}: {e}\n{buf.getvalue()}")
            self._log(f"完成：成功{ok}，失败{fail}")
            if fail:
                messagebox.showwarning("完成", f"批量完成：成功{ok}，失败{fail}（详情见日志）")
            else:
                messagebox.showinfo("完成", f"批量完成：成功{ok}，失败{fail}")
        finally:
            self._disable_all(False)

    def _poll_worker(self):
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "log":
                    self._log(str(payload))
                elif kind == "prog":
                    try:
                        inc = int(payload) if payload is not None else 1
                    except Exception:
                        inc = 1
                    self._progress_done = min(self._progress_total, self._progress_done + inc)
                    self.progress['value'] = self._progress_done
                    self.progress_label.configure(text=f"{self._progress_done}/{self._progress_total}")
                elif kind == "done":
                    stats = payload or {}
                    ok = stats.get("ok", 0)
                    fail = stats.get("fail", 0)
                    self._log(f"完成：成功{ok}，失败{fail}")
                    try:
                        self.busy.stop()
                    except Exception:
                        pass
                    self._disable_all(False)
                    if fail:
                        messagebox.showwarning("完成", f"批量完成：成功{ok}，失败{fail}（详情见日志）")
                    else:
                        messagebox.showinfo("完成", f"批量完成：成功{ok}，失败{fail}")
                    self._start_voltage_cluster_task()
                    return
        except queue.Empty:
            pass
        self.master.after(150, self._poll_worker)


def main():
    # Use TkinterDnD if available to enable drag-and-drop
    if _DND_AVAILABLE:
        root = TkinterDnD.Tk()
    else:
        root = tk.Tk()
    app = BatchApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

