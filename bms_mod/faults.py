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
        return "unknown", "未标注等级（无法判断动作）"
    if level in (1, 2):
        return "minor", "轻微报警：提示/允许运行，观察趋势"
    if level == 3:
        return "important", "重要报警：需要关注，可能触发限功率/保护策略"
    if level in (4, 5):
        return "severe", "严重报警：出现瞬间应触发接触器断开（紧急停机）"
    return "unknown", "未知等级（无法判断动作）"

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

        label_map = {"charge_end": "充电结束", "discharge_end": "放电结束"}
        rows = []
        for _, ev in events.iterrows():
            t = ev["time"]
            matches = pd.DataFrame()
            if not streaks.empty:
                matches = streaks[(streaks["start"] <= t) & (streaks["end"] >= t)]
                matches = matches.sort_values(["level", "start"], ascending=[False, True])
            if matches.empty:
                match_desc = "未找到与事件时刻重叠的≥3级故障"
                note = "日志未记录≥3级故障触发该事件"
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
                match_desc = "；".join(parts)
                note = "事件发生时段检测到上述故障，可能触发结束动作"
            rows.append(
                {
                    "事件时间": t.strftime("%Y-%m-%d %H:%M:%S") if pd.notna(t) else "",
                    "事件类型": label_map.get(ev.get("event_type"), str(ev.get("event_type"))),
                    "匹配故障（等级≥3）": match_desc,
                    "触发说明": note,
                }
            )
        if not rows:
            return None
        return pd.DataFrame(rows)
    except Exception:
        return None




def build_report(df_list, events_df: Optional[pd.DataFrame] = None,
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
                    "<h1>Fault Report</h1><p>指定时间窗口内没有故障记录。</p></body></html>"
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
            "<h2>Fault Report</h2><p>监控期间未检测到任何故障条目（所有行均为空）。</p>"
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
        start = secs[0]
        prev = secs[0]
        for t in secs[1:]:
            if (t - prev) == pd.Timedelta(seconds=1):
                prev = t
            else:
                streaks.append(
                    {
                        "fault": fault,
                        "start": start,
                        "end": prev,
                        "duration_s": ((prev - start) / pd.Timedelta(seconds=1)) + 1,
                    }
                )
                start = t
                prev = t
        streaks.append(
            {
                "fault": fault,
                "start": start,
                "end": prev,
                "duration_s": ((prev - start) / pd.Timedelta(seconds=1)) + 1,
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
            "Rows (with fault)",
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
                "occurrences": "Rows (with fault)",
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
        f"<p class='note'>生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>"
    )

    html.write("<h2>1) 文件覆盖情况</h2>")
    html.write(df_to_html(coverage))

    html.write("<h2>2) 故障汇总（名称 / 等级 / 严重性 / 时间窗 / 次数 / 动作提示）</h2>")
    html.write(df_to_html(bounds_show))

    html.write(f"<h2>{section_num}) 等级>=3 故障（按首次出现时间）</h2>")
    if not high_severity_bounds.empty:
        html.write(df_to_html(high_severity_bounds))
    else:
        html.write("<p>监控期间未检测到等级>=3的故障。</p>")
    section_num += 1

    html.write(f"<h2>{section_num}) 等级>=3 故障与充/放电结束事件匹配</h2>")
    if event_matches_df is not None:
        html.write(df_to_html(event_matches_df))
    else:
        if events_df is None:
            html.write("<p>未提供充/放电结束事件时间线，无法匹配。</p>")
        else:
            html.write("<p>未匹配到与事件时刻重叠的≥3级故障。</p>")
    section_num += 1

    if not streaks_df.empty:
        top_streaks = streaks_df.sort_values("duration_s", ascending=False).head(50)
        top_streaks = top_streaks.rename(
            columns={"fault": "Fault", "start": "Start", "end": "End", "duration_s": "Duration (s)"}
        )
        html.write(f"<h2>{section_num}) 连续片段（以秒为单位，Top 50）</h2>")
        html.write(df_to_html(top_streaks))
        section_num += 1

    html.write(f"<h2>{section_num}) 按故障出现行数（统计）</h2>")
    html.write(df_to_html(counts.rename(columns={"fault": "Fault"})))

    html.write("<h2>说明</h2>")
    html.write("<ul>")
    html.write("<li>L1-L2：轻微报警（Minor），一般提示/允许运行，建议观察趋势；</li>")
    html.write("<li>L3：重要报警（Important），建议及时处置，可能触发限功率或保护策略；</li>")
    html.write(
        "<li><b>L4-L5：严重报警（Severe），在你们BMS策略中出现瞬间应触发接触器断开</b>（紧急停机）。报告已按此逻辑标注严重性与动作提示。</li>"
    )
    html.write(
        "<li>“Rows (with fault)”统计的是<em>包含该故障token的行数</em>；同一秒可能记录多行。</li>"
    )
    html.write("<li>“连续片段”按秒聚合：同一故障若在若干连续秒内都出现，视作一个连续片段。</li>")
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
            f.write("<h2>Fault Report</h2><p>未找到任何 CSV 文件。</p></body></html>")
        return out_path
    dfs = []
    for fp in files:
        df = read_varlen_csv(fp)
        df["__source_file"] = Path(fp).name
        dfs.append(df)
    html = build_report(dfs)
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
        except Exception:
            events = None
    if not files:
        return {"styles": [], "body": "<h1>Fault Report</h1><p>未找到任何 CSV 文件。</p>"}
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
    print("[OK] 报告生成：", path)


if __name__ == "__main__":
    main()
