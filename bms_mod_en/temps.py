
import os, sys, tempfile
from uuid import uuid4
from typing import Dict, Optional
import pandas as pd
from . import legacy_temps
from .common import extract_styles_and_body

def run_temps(root: str = "./data", out: str = "", events_df: Optional[pd.DataFrame] = None,
              start_time: Optional[pd.Timestamp] = None,
              end_time: Optional[pd.Timestamp] = None,
              **kwargs) -> str:
    # Build argv from kwargs
    argv = ["--root", root]
    tmp_events = None
    for k, v in kwargs.items():
        if v is None:
            continue
        opt = "--" + k.replace("_", "-")
        if isinstance(v, bool):
            if v: 
                argv.append(opt)
        else:
            argv += [opt, str(v)]
    # Always write temp artifacts to a writable temp directory to avoid permission issues.
    tmp_dir = tempfile.gettempdir()
    if out and out.strip():
        out_path = out.strip()
    else:
        out_path = os.path.join(tmp_dir, f"temp_report_{uuid4().hex}.html")
    argv += ["--out", out_path]
    if events_df is not None and not events_df.empty:
        tmp_events = os.path.join(tmp_dir, f"rackeye_events_{uuid4().hex}.csv")
        events_df.to_csv(tmp_events, index=False)
    if tmp_events:
        argv += ["--events", tmp_events]
    if start_time is not None:
        try:
            argv += ["--start", pd.to_datetime(start_time).isoformat()]
        except Exception:
            pass
    if end_time is not None:
        try:
            argv += ["--end", pd.to_datetime(end_time).isoformat()]
        except Exception:
            pass
    old_argv = sys.argv
    sys.argv = ["legacy_temps"] + argv
    try:
        legacy_temps.main()
    finally:
        sys.argv = old_argv
        if tmp_events and os.path.exists(tmp_events):
            os.remove(tmp_events)
    return os.path.abspath(out_path)

def render_section(root: str = "./data",
                   events_df: Optional[pd.DataFrame] = None,
                   start_time: Optional[pd.Timestamp] = None,
                   end_time: Optional[pd.Timestamp] = None) -> Dict[str, str]:
    """Generate temps HTML to a temp file, then extract <style> and <body>, return section dict."""
    out_file = os.path.join(tempfile.gettempdir(), f"rackeye_temps_section_{uuid4().hex}.html")
    path = run_temps(root=root, out=out_file, events_df=events_df, start_time=start_time, end_time=end_time)
    with open(path, "r", encoding="utf-8") as f:
        html = f.read()
    # cleanup temp partial, keep only merged output
    try:
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass
    styles, body = extract_styles_and_body(html)
    return {"styles": styles, "body": body}
