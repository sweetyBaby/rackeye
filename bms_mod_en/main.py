
#!/usr/bin/env python
# -*- coding: utf-8 -*-
import argparse, os
from pathlib import Path
import pandas as pd
from . import cells as _cells
from . import aux_mod as _aux
from . import temps as _temps
from . import report as _report
from . import faults as _faults
from . import dvdq_embed as _dvdq_embed

def _extract_events_payload(res):
    if not isinstance(res, dict):
        return None
    events = res.get("events")
    if isinstance(events, pd.DataFrame) and len(events):
        return events
    alt = res.get("events_all")
    if isinstance(alt, pd.DataFrame) and len(alt):
        return alt
    candidates = []
    for key, etype in (("charge_end_peak", "charge_end"), ("discharge_end_valley", "discharge_end")):
        info = res.get(key)
        if isinstance(info, dict):
            t = info.get("time") or info.get("timestamp")
            if t is not None:
                tt = pd.to_datetime(t, errors="coerce")
                if pd.notna(tt):
                    candidates.append({"event_type": etype, "time": tt})
    if candidates:
        return pd.DataFrame(candidates)
    return None


def main():
    ap = argparse.ArgumentParser(description="BMS modular CLI (English)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp1 = sub.add_parser("run-cells-aux", help="Generate Cells+Aux report (single HTML)")
    sp1.add_argument("--root", default="./data")
    sp1.add_argument("--cells-dir", default=None)
    sp1.add_argument("--aux-dir",   default=None)
    sp1.add_argument("--unit-scale", type=float, default=1e-3)
    sp1.add_argument("--first-only", action="store_true")
    sp1.add_argument("--annotate-abnormal", action="store_true")
    sp1.add_argument("--out", default="")

    sp2 = sub.add_parser("run-temps", help="Generate Temperature report (single HTML)")
    sp2.add_argument("--root", default="./data")
    sp2.add_argument("--out", default="")

    sp3 = sub.add_parser("run-all", help="Generate two reports: Cells+Aux and Temps")
    sp3.add_argument("--root", default="./data")
    sp3.add_argument("--out-cells-aux", default="")
    sp3.add_argument("--out-temps", default="")

    sp4 = sub.add_parser("run-merged", help="Generate single combined report (Cells+Aux+Temps in one HTML)")
    sp4.add_argument("--root", default="./data")
    sp4.add_argument("--out", default="final_report.html")
    sp4.add_argument("--unit-scale", type=float, default=1e-3)
    sp4.add_argument("--first-only", action="store_true")
    sp4.add_argument("--annotate-abnormal", action="store_true")

    sp5 = sub.add_parser("run-faults", help="Generate Fault report (single HTML)")
    sp5.add_argument("--root", default="./data")
    sp5.add_argument("--sub", default="FaultLogs")
    sp5.add_argument("--out", default="")

    args = ap.parse_args()

    if args.cmd == "run-cells-aux":
        root = args.root
        cells_dir = args.cells_dir or os.path.join(root, "CellVoltageLogs")
        aux_dir   = args.aux_dir   or os.path.join(root, "AuxDataLogs")

        cells_res = _cells.analyze_cells(cells_dir, unit_scale=args.unit_scale,
                                         first_only=args.first_only,
                                         annotate_abnormal=args.annotate_abnormal)
        aux_res   = _aux.analyze_aux(aux_dir) if os.path.isdir(aux_dir) else None
        path = _report.compose_cells_aux_html(cells_res, aux_res, out_path=(args.out.strip() or None) or "cells_aux_report.html")
        print("[OK] Cells+Aux HTML:", path)
        return

    if args.cmd == "run-temps":
        path = _temps.run_temps(root=args.root, out=args.out.strip())
        print("[OK] Temps HTML:", path)
        return

    if args.cmd == "run-all":
        cells_path = _report.compose_cells_aux_html(
            _cells.analyze_cells(os.path.join(args.root, "CellVoltageLogs")),
            _aux.analyze_aux(os.path.join(args.root, "AuxDataLogs")) if os.path.isdir(os.path.join(args.root, "AuxDataLogs")) else None,
            out_path=(args.out_cells_aux.strip() or None) or "cells_aux_report.html"
        )
        print("[OK] Cells+Aux HTML:", cells_path)
        temps_path = _temps.run_temps(root=args.root, out=(args.out_temps.strip() or "temps_report.html"))
        print("[OK] Temps HTML:", temps_path)
        return

    if args.cmd == "run-merged":
        root = args.root
        cells_dir = os.path.join(root, "CellVoltageLogs")
        aux_dir   = os.path.join(root, "AuxDataLogs")
        # Build sections
        cells_res = _cells.analyze_cells(cells_dir, unit_scale=args.unit_scale,
                                         first_only=args.first_only,
                                         annotate_abnormal=args.annotate_abnormal)
        aux_res = _aux.analyze_aux(aux_dir) if os.path.isdir(aux_dir) else None
        events_df = _extract_events_payload(cells_res)
        temps_section = _temps.render_section(root=root)
        fault_section = _faults.render_section(root=root, events=events_df)
        out = args.out.strip() or "final_report.html"
        hybrid_dir = Path(out).resolve().parent / "hybrid_soc"
        hybrid_section = _dvdq_embed.run_hybrid_section_with_opts(Path(root), hybrid_dir, events=events_df, cleanup=True)
        path = _report.compose_merged_html(
            cells_res,
            aux_res,
            temps_section,
            fault_section,
            hybrid_section,
            out_path=out,
        )
        try:
            summary_json = Path(root) / "_temps_summary.json"
            if summary_json.exists():
                summary_json.unlink(missing_ok=True)
        except Exception:
            pass
        print("[OK] Final merged HTML:", path)
        return
    
    if args.cmd == "run-faults":
        path = _faults.run_faults(root=args.root, sub=args.sub, out=args.out)
        print("[OK] Fault HTML:", path)
        return



if __name__ == "__main__":
    main()
