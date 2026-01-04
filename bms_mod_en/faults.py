# -*- coding: utf-8 -*-
"""Fault log analysis and HTML report generation."""

import csv
import glob
import io
import os
import re
from datetime import datetime
from pathlib import Path

from typing import Optional, Tuple

import pandas as pd

from .common import extract_styles_and_body

_SPLIT = re.compile(r"[;|/]+")


def read_varlen_csv(path: str) -> pd.DataFrame:
    """Return DataFrame with padded extra columns and parsed timestamp 'ts'."""
    rows = []
    header = None
    extras_max = 0
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc, errors="ignore") as f:
                rdr = csv.reader(f)
                for i, r in enumerate(rdr):
                    if i == 0:
                        header = r
                        continue
                    rows.append(r)
                    if len(r) > len(header):
                        extras_max = max(extras_max, len(r) - len(header))
            break
        except Exception:
            continue
    if header is None:
        raise RuntimeError(f"Failed to read header: {path}")
    cols = header[:] + [f"Extra_{i+1}" for i in range(extras_max)]
    padded = []
    for r in rows:
        padded.append(r + [""] * (len(cols) - len(r)))
    df = pd.DataFrame(padded, columns=cols)
    time_col = header[0] if header else "Time"
    df["ts"] = pd.to_datetime(df.get(time_col, pd.Series(dtype=str)), errors="coerce")
    df["__time_col"] = time_col
    return df


def extract_fault_tokens(row_dict: dict, time_col: str):
    toks = []
    for c, v in row_dict.items():
        if c in ("ts", "__time_col", "__source_file"):
            continue
        cn = str(c)
        if re.search(r"(?i)(^|[_\-\s])(time|date|datetime|timestamp)([_\-\s]|$)", cn):
            continue
        if not (
            cn == "Active Faults"
            or cn.startswith("Extra_")
            or re.search(r"(?i)(fault|alarm|warn|error|fail)", cn)
        ):
            continue
        if v is None:
            continue
        s = str(v).strip()
        if not s or s.lower() == "nan":
            continue
        if any(sep in s for sep in (";", "|", "/")):
            parts = [p.strip() for p in _SPLIT.split(s) if p.strip()]
        else:
            parts = [s]
        toks.extend(parts)
    return toks


def level_from_fault(s: str):
    m = re.search(r"[Ll]evel\s*(\d+)", s)
    if m:
        try:
            return int(m.group(1))
        except Exception:
            return None
    return None


def severity_mapping(level):
    if level is None:
        return "unknown", "Unlabeled level (action unknown)"
    if level in (1, 2):
        return "minor", "Minor alarm: keep running, monitor trend"
    if level == 3:
        return "important", "Important alarm: needs attention; may trigger power-limit/protection"
    if level in (4, 5):
        return "severe", "Severe alarm: should trip contactor immediately (emergency stop)"
    return "unknown", "Unknown level (action unknown)"


def _build_event_fault_matches(events_df: Optional[pd.DataFrame],
                               streaks_df: pd.DataFrame,
                               bounds: pd.DataFrame) -> Optional[pd.DataFrame]:
    """Match charge/discharge end events with >=L3 faults."""
    if events_df is None:
        return None
    try:
        events = events_df if isinstance(events_df, pd.DataFrame) else pd.DataFrame(events_df)
        if events.empty or "event_type" not in events.columns or "time" not in events.columns:
            return None
        events = events.copy()
        events["time"] = pd.to_datetime(events["time"], errors="coerce")
        events = events[events["event_type"].isin(["charge_end", "discharge_end"])]
        events = events.dropna(subset=["time"]).sort_values("time")
        if events.empty:
            return None

        high_bounds = bounds.copy()
        if "level" in high_bounds.columns:
            high_bounds = high_bounds[high_bounds["level"].fillna(-1) >= 3]
        else:
            high_bounds = pd.DataFrame(columns=["fault", "level", "severity", "action"])

        streaks = pd.DataFrame(columns=["fault", "start", "end", "duration_s", "level", "severity", "action"])
        if not high_bounds.empty and not streaks_df.empty:
            streaks = streaks_df.merge(
                high_bounds[["fault", "level", "severity", "action"]],
                on="fault",
                how="inner",
            )
            if not streaks.empty:
                streaks = streaks.copy()
                streaks["start"] = pd.to_datetime(streaks["start"], errors="coerce")
                streaks["end"] = pd.to_datetime(streaks["end"], errors="coerce")
                streaks = streaks.dropna(subset=["start", "end"])

        label_map = {"charge_end": "Charge End", "discharge_end": "Discharge End"}
        rows = []
        for _, ev in events.iterrows():
            t = ev["time"]
            matches = pd.DataFrame()
            if not streaks.empty:
                matches = streaks[(streaks["start"] <= t) & (streaks["end"] >= t)]
                matches = matches.sort_values(["level", "start"], ascending=[False, True])
            if matches.empty:
                match_desc = "No level>=3 fault overlapped with event time"
                note = "No level>=3 fault recorded around this event window."
            else:
                parts = []
                for _, m in matches.iterrows():
                    level_val = m.get("level")
                    if pd.notna(level_val):
                        try:
                            level_text = int(level_val)
                        except Exception:
                            level_text = level_val
                    else:
                        level_text = "?"
                    start_ts = m.get("start")
                    end_ts = m.get("end")
                    start_str = start_ts.strftime("%H:%M:%S") if pd.notna(start_ts) else "?"
                    end_str = end_ts.strftime("%H:%M:%S") if pd.notna(end_ts) else "?"
                    parts.append(f"{m['fault']} (L{level_text}, {start_str}~{end_str})")
                match_desc = "; ".join(parts)
                note = "Detected the above faults during the event window; they may explain the termination."
            rows.append(
                {
                    "Event Time": t.strftime("%Y-%m-%d %H:%M:%S") if pd.notna(t) else "",
                    "Event Type": label_map.get(ev.get("event_type"), str(ev.get("event_type"))),
                    "Matched Faults (Level>=3)": match_desc,
                    "Annotation": note,
                }
            )
        if not rows:
            return None
        return pd.DataFrame(rows)
    except Exception:
        return None


def build_report(df_list,
                 events_df: Optional[pd.DataFrame] = None,
                 time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None) -> str:
    """Return full HTML report as string."""
    if not df_list:
        raise RuntimeError("No CSV loaded.")
    merged = pd.concat(df_list, ignore_index=True)
    merged = merged.sort_values("ts").reset_index(drop=True)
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
            mask = pd.Series(True, index=merged.index)
            if start_ts is not None:
                mask &= merged["ts"] >= start_ts
            if end_ts is not None:
                mask &= merged["ts"] < end_ts
            merged = merged.loc[mask].reset_index(drop=True)
            if merged.empty:
                return (
                    "<html><head><meta charset='utf-8'><title>Fault Report</title></head><body>"
                    "<h1>Fault Report</h1><p>No fault records within specified window.</p></body></html>"
                )
    merged["__source_file"] = merged["__source_file"].astype(str)

    time_col = merged["__time_col"].iloc[0] if "__time_col" in merged.columns else "Time"
    merged["_fault_list"] = merged.apply(
        lambda r: extract_fault_tokens(r.to_dict(), time_col), axis=1
    )
    merged["_fault_count"] = merged["_fault_list"].apply(len)

    fault_rows = merged[merged["_fault_count"] > 0].copy()
    if fault_rows.empty:
        return (
            "<html><head><meta charset='utf-8'><title>Fault Report</title></head><body>"
            "<h2>Fault Report</h2><p>No fault entries detected during monitoring (all rows empty).</p>"
            "</body></html>"
        )

    exploded = fault_rows.explode("_fault_list").rename(columns={"_fault_list": "fault"})
    exploded["fault"] = exploded["fault"].astype(str)

    counts = (
        exploded.groupby("fault").size().reset_index(name="occurrences").sort_values("occurrences", ascending=False)
    )
    bounds = (
        exploded.groupby("fault").agg(first=("ts", "min"), last=("ts", "max"), occurrences=("fault", "size")).reset_index()
    )
    bounds["duration"] = bounds["last"] - bounds["first"]

    bounds["level"] = bounds["fault"].apply(level_from_fault)
    bounds[["severity", "action"]] = bounds["level"].apply(lambda x: pd.Series(severity_mapping(x)))

    exploded["second"] = exploded["ts"].dt.floor("s")
    streaks = []
    for fault, g in exploded.groupby("fault"):
        secs = sorted(pd.to_datetime(g["second"]).unique())
        if len(secs) == 0:
            continue
        start_sec = secs[0]
        prev_sec = secs[0]
        for t in secs[1:]:
            if (t - prev_sec) == pd.Timedelta(seconds=1):
                prev_sec = t
            else:
                streaks.append(
                    {
                        "fault": fault,
                        "start": start_sec,
                        "end": prev_sec,
                        "duration_s": ((prev_sec - start_sec) / pd.Timedelta(seconds=1)) + 1,
                    }
                )
                start_sec = t
                prev_sec = t
        streaks.append(
            {
                "fault": fault,
                "start": start_sec,
                "end": prev_sec,
                "duration_s": ((prev_sec - start_sec) / pd.Timedelta(seconds=1)) + 1,
            }
        )
    streaks_df = pd.DataFrame(streaks).sort_values(["fault", "start"])

    event_matches_df = _build_event_fault_matches(events_df, streaks_df, bounds)

    coverage = (
        merged.groupby("__source_file").agg(
            rows=("ts", "size"),
            start=("ts", "min"),
            end=("ts", "max"),
            fault_rows=("_fault_count", lambda s: int((s > 0).sum())),
        ).reset_index()
    )
    coverage["duration"] = coverage["end"] - coverage["start"]

    css = """
    <style>
    body { font-family: -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, "Microsoft YaHei", sans-serif; margin: 18px; }
    h1,h2,h3 { margin: 8px 0; }
    table { border-collapse: collapse; width: 100%; margin: 10px 0 22px; }
    th, td { border: 1px solid #ddd; padding: 6px 8px; font-size: 14px; }
    th { background: #f6f8fa; text-align: left; }
    .tag { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 12px; margin-right: 6px; }
    .minor { background: #eaf7ff; }
    .important { background: #fff7e6; }
    .severe { background: #ffefef; }
    .unknown { background: #eee; }
    .note { color: #555; font-size: 13px; }
    </style>
    """

    def df_to_html(df: pd.DataFrame) -> str:
        return df.to_html(index=False, escape=False)

    def severity_tag(row):
        sev = row.get("severity", "unknown")
        return f"<span class='tag {sev}'>{sev}</span>"

    def format_bounds_table(df: pd.DataFrame) -> pd.DataFrame:
        columns_order = [
            "Fault",
            "Severity",
            "Level",
            "First Occur",
            "Last Occur",
            "Window Duration",
            "Rows (with fault token)",
            "Action Hint",
        ]
        if df is None or df.empty:
            return pd.DataFrame(columns=columns_order)

        formatted = df.copy()
        formatted.insert(1, "Severity", formatted.apply(severity_tag, axis=1))
        formatted = formatted[
            [
                "fault",
                "Severity",
                "level",
                "first",
                "last",
                "duration",
                "occurrences",
                "action",
            ]
        ]
        try:
            formatted = formatted.sort_values("first", ascending=True)
        except Exception:
            pass
        formatted = formatted.rename(
            columns={
                "fault": "Fault",
                "level": "Level",
                "first": "First Occur",
                "last": "Last Occur",
                "duration": "Window Duration",
                "occurrences": "Rows (with fault token)",
                "action": "Action Hint",
            }
        )
        return formatted

    bounds_show = format_bounds_table(bounds)
    high_severity_bounds = format_bounds_table(bounds[bounds["level"].fillna(-1) >= 3])

    section_num = 3

    html = io.StringIO()
    html.write("<html><head><meta charset='utf-8'><title>Fault Report</title>")
    html.write(css)
    html.write("</head><body>")
    html.write("<h1>Fault Report</h1>")
    html.write(
        f"<p class='note'>Generated at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>"
    )

    html.write("<h2>1) File Coverage</h2>")
    html.write(df_to_html(coverage))

    html.write("<h2>2) Fault Summary (Name / Level / Severity / Time Window / Occurrences / Action)</h2>")
    html.write(df_to_html(bounds_show))

    html.write(f"<h2>{section_num}) Level>=3 Faults (ordered by first occurrence)</h2>")
    if not high_severity_bounds.empty:
        html.write(df_to_html(high_severity_bounds))
    else:
        html.write("<p>No level>=3 faults detected during monitoring.</p>")
    section_num += 1

    html.write(f"<h2>{section_num}) Level>=3 Faults vs Charge/Discharge End Events</h2>")
    if event_matches_df is not None:
        html.write(df_to_html(event_matches_df))
    else:
        if events_df is None:
            html.write("<p>No charge/discharge end event timeline provided, unable to match.</p>")
        else:
            html.write("<p>No level>=3 faults overlapped with charge/discharge end event times.</p>")
    section_num += 1

    if not streaks_df.empty:
        top_streaks = streaks_df.sort_values("duration_s", ascending=False).head(50)
        top_streaks = top_streaks.rename(
            columns={"fault": "Fault", "start": "Start", "end": "End", "duration_s": "Duration (s)"}
        )
        html.write(f"<h2>{section_num}) Continuous Fault Segments (seconds, Top 50)</h2>")
        html.write(df_to_html(top_streaks))
        section_num += 1

    html.write(f"<h2>{section_num}) Fault Occurrence Counts (Summary)</h2>")
    html.write(df_to_html(counts.rename(columns={"fault": "Fault"})))

    html.write("<h2>Notes</h2>")
    html.write("<ul>")
    html.write("<li>L1-L2: Minor alarm - allowed to run; monitor trend.</li>")
    html.write("<li>L3: Important alarm - needs timely handling; may trigger power limit/protection.</li>")
    html.write("<li><b>L4-L5: Severe alarm - contactor should trip immediately (emergency stop).</b></li>")
    html.write("<li>'Rows (with fault token)' counts lines containing the fault token; multiple lines may exist within the same second.</li>")
    html.write("<li>'Continuous segments' aggregate by second: repeated appearance in consecutive seconds is treated as one segment.</li>")
    html.write("</ul>")

    html.write("</body></html>")
    return html.getvalue()



def run_faults(root: str = "./data", sub: str = "FaultLogs", out: str = "") -> str:
    """Generate standalone fault report and return file path."""
    folder = Path(root) / sub
    out_path = out or f"FaultReport_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html"
    files = sorted(glob.glob(str(folder / "*.csv")))
    if not files:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("<html><head><meta charset='utf-8'><title>Fault Report</title></head><body>")
            f.write("<h2>Fault Report</h2><p>Not found any CSV File.</p></body></html>")
        return out_path
    dfs = []
    for fp in files:
        df = read_varlen_csv(fp)
        df["__source_file"] = Path(fp).name
        dfs.append(df)
    html = build_report(dfs, events_df=events)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path


def render_section(root: str = "./data", sub: str = "FaultLogs", events: Optional[pd.DataFrame] = None,
                   start_time: Optional[pd.Timestamp] = None,
                   end_time: Optional[pd.Timestamp] = None):
    """Return dict with styles/body for embedding into merged report."""
    folder = Path(root) / sub
    files = sorted(glob.glob(str(folder / "*.csv")))
    if events is None:
        try:
            from . import cells as _cells
            cells_dir = Path(root) / "CellVoltageLogs"
            if cells_dir.is_dir():
                cells_res = _cells.analyze_cells(str(cells_dir))
                if isinstance(cells_res, dict):
                    events = cells_res.get("events")
        except Exception:
            events = None
    if not files:
        return {"styles": [], "body": "<h1>Fault Report</h1><p>Not found any CSV File.</p>"}
    dfs = []
    for fp in files:
        df = read_varlen_csv(fp)
        df["__source_file"] = Path(fp).name
        dfs.append(df)
    html = build_report(dfs, events_df=events, time_window=(start_time, end_time))
    styles, body = extract_styles_and_body(html)
    return {"styles": styles, "body": body}


def main(argv=None):
    import argparse

    ap = argparse.ArgumentParser(description="Generate fault report from logs")
    ap.add_argument("--root", default="./data")
    ap.add_argument("--sub", default="FaultLogs")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)
    path = run_faults(root=args.root, sub=args.sub, out=args.out)
    print("[OK] ReportGenerate:", path)


if __name__ == "__main__":
    main()
