# -*- coding: utf-8 -*-
"""
One-click runner: double-click (or PyInstaller) to produce a single merged HTML report.
Assumes folder layout:
  run_bms_report.py
  bms_mod/               (package from the zip you used)
  data/
    CellVoltageLogs/
    AuxDataLogs/
    Temp1Logs / Temp2Logs / Temp3Logs  (or scattered TempXLog*.csv)
Output: <start-time>_test.html in the same folder as this script.
"""

import sys, os, traceback
from pathlib import Path


def _ensure_pkg_on_path():
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))


def main():
    _ensure_pkg_on_path()
    from bms_mod import cells, aux_mod, temps, report, t2_heatmap, faults, dvdq_embed
    from bms_mod.legacy_cells_aux import _auto_report_name

    here = Path(__file__).resolve().parent
    root = here / "data"
    cells_dir = root / "CellVoltageLogs"
    aux_dir = root / "AuxDataLogs"

    print("[Runner] Root =", root)
    if not cells_dir.is_dir():
        raise SystemExit(f"[Runner] 缺少目录：{cells_dir}")

    # 1) Cells
    cells_res = cells.analyze_cells(
        str(cells_dir), unit_scale=1e-3, first_only=False, annotate_abnormal=False
    )
    # 2) Aux（可选）
    aux_res = None
    if aux_dir.is_dir():
        aux_res = aux_mod.analyze_aux(str(aux_dir))

    # 3) Temps -> section 片段
    events_df = _extract_events_payload(cells_res)
    temps_section = temps.render_section(root=str(root), events_df=events_df)
    heatmap_section = t2_heatmap.render_section(
        root=str(root), events_df=events_df
    )
    temps_section = {
        "styles": temps_section.get("styles", []) + heatmap_section.get("styles", []),
        "body": temps_section.get("body", "") + heatmap_section.get("body", ""),
    }

    # 4) 输出文件名（数据开始时间 + _test.html）
    try:
        out_name = _auto_report_name(cells_res["data"])
    except Exception:
        out_name = "final_report_test.html"
    out_path = here / out_name

    # 仅将故障信息嵌入综合报告，不另行生成独立的故障报告文件
    fault_dir = root / "FaultLogs"
    fault_section = None
    if fault_dir.is_dir():
        try:
            fault_section = faults.render_section(root=str(root), sub="FaultLogs", events=events_df)
        except Exception as exc:
            print("[Runner] 故障报告嵌入失败:", exc)
    else:
        print("[Runner] 未找到故障日志目录:", fault_dir)

    hybrid_dir = out_path.parent / "hybrid_soc"
    hybrid_section = dvdq_embed.run_hybrid_section_with_opts(root, hybrid_dir, events=events_df, cleanup=True)

    path = report.compose_merged_html(
        cells_res,
        aux_res,
        temps_section,
        fault_section,
        hybrid_section,
        out_path=str(out_path),
    )
    # Cleanup temp summary JSON if produced
    try:
        summary_json = root / "_temps_summary.json"
        if summary_json.exists():
            summary_json.unlink(missing_ok=True)
    except Exception:
        pass
    print("[OK] 单一综合报告生成：", path)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("[Runner] 发生错误：", e)
        traceback.print_exc()
        input("按回车键退出...")
