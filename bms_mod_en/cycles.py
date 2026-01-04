# -*- coding: utf-8 -*-
"""
cycles.py — Charge/Discharge capacity and energy efficiency (for report)

Purpose:
- Given unified events and Aux raw data, compute capacity (Ah) and energy (Wh)
  for each charge/discharge segment.
- Group consecutive Charge → Discharge as one cycle, and compute efficiencies:
  capacity_efficiency = discharge_Ah / charge_Ah, energy_efficiency = discharge_Wh / charge_Wh.
- Return DataFrames and an HTML card for direct embedding in the report.

Inputs:
- cells_res: result from cells.analyze_cells(), including unified events (events, cells_df, data, ...)
- aux_res:   result from aux_mod.analyze_aux(), including aux_data, aux_events, aux_meta, ...

Notes:
- Event pairing prefers cells_res["events"], otherwise falls back to aux_res["aux_events"].
- Current/voltage columns are read from aux_res["aux_meta"]. If missing, calculation cannot proceed.
"""

from __future__ import annotations
from typing import Dict, List, Tuple, Optional
import numpy as np
import pandas as pd
import html as _html
import os
import re

# Optional import of legacy_temps helpers for consistent temperature handling
try:
    from . import legacy_temps as _lt
except Exception:
    _lt = None

try:
    from .legacy_cells_aux import _lin_slope_std_vs_time as _lin_slope_std_vs_time
except Exception:
    _lin_slope_std_vs_time = None


def _pair_segments(ev: pd.DataFrame, kind: str) -> List[Tuple[pd.Timestamp, pd.Timestamp]]:
    """From unified events DataFrame, pair start/end into segments, ensuring order.
    kind: 'charge' or 'discharge'.
    """
    if ev is None or len(ev) == 0:
        return []
    ev = ev.copy()
    ev["time"] = pd.to_datetime(ev["time"], errors="coerce")
    starts = ev[ev["event_type"] == f"{kind}_start"]["time"].sort_values().tolist()
    ends   = ev[ev["event_type"] == f"{kind}_end"]["time"].sort_values().tolist()
    segs: List[Tuple[pd.Timestamp, pd.Timestamp]] = []
    i = j = 0
    while i < len(starts) and j < len(ends):
        if starts[i] <= ends[j]:
            segs.append((pd.to_datetime(starts[i]), pd.to_datetime(ends[j])))
            i += 1; j += 1
        else:
            # stray end without matching start -> skip
            j += 1
    return segs


def _integrate_segment(aux_df: pd.DataFrame,
                       t0: pd.Timestamp, t1: pd.Timestamp,
                       i_col: str, v_col: Optional[str],
                       mode: str,  # 'charge' or 'discharge'
                       current_threshold_A: float = 0.5) -> Dict[str, float]:
    """Integrate over [t0, t1] on cleaned mid-point samples to get Ah/Wh and averages."""
    if aux_df is None or len(aux_df) == 0:
        return {"capacity_Ah": np.nan, "energy_Wh": np.nan, "avg_I_A": np.nan, "avg_V_V": np.nan, "n": 0}
    df = aux_df.copy()
    df["_Time"] = pd.to_datetime(df["_Time"], errors="coerce")
    df = df.dropna(subset=["_Time"]).sort_values("_Time")
    mask = (df["_Time"] >= pd.to_datetime(t0)) & (df["_Time"] <= pd.to_datetime(t1))
    df = df.loc[mask]
    if len(df) < 2:
        return {"capacity_Ah": 0.0, "energy_Wh": 0.0, "avg_I_A": np.nan, "avg_V_V": np.nan, "n": int(len(df))}
    # series
    I = pd.to_numeric(df[i_col], errors="coerce").to_numpy(dtype=float)
    if v_col is not None and v_col in df.columns:
        V = pd.to_numeric(df[v_col], errors="coerce").to_numpy(dtype=float)
    else:
        V = np.full_like(I, np.nan, dtype=float)
    T = pd.to_datetime(df["_Time"]).astype("int64").to_numpy(dtype=np.int64) / 1e9  # seconds
    # midpoint integration
    dt = np.diff(T)
    if len(dt) == 0:
        return {"capacity_Ah": 0.0, "energy_Wh": 0.0, "avg_I_A": float(np.nanmean(np.abs(I))), "avg_V_V": float(np.nanmean(V)), "n": int(len(df))}
    I_mid = 0.5 * (I[1:] + I[:-1])
    V_mid = 0.5 * (V[1:] + V[:-1])
    # use only effective-current region and correct sign by mode
    if mode == "charge":
        use = I_mid > current_threshold_A
    else:
        use = I_mid < -current_threshold_A
    if not np.any(use):
        return {"capacity_Ah": 0.0, "energy_Wh": 0.0, "avg_I_A": 0.0, "avg_V_V": float(np.nanmean(V)), "n": int(len(df))}
    dt_u = dt[use]
    I_u  = I_mid[use]
    V_u  = V_mid[use]
    cap_Ah = float(np.sum(np.abs(I_u * dt_u)) / 3600.0)
    en_Wh  = float(np.nansum(np.abs(V_u * I_u) * dt_u) / 3600.0)
    avg_I  = float(np.nanmean(np.abs(I_u))) if len(I_u) else 0.0
    avg_V  = float(np.nanmean(V_u)) if len(V_u) else float(np.nanmean(V))
    return {"capacity_Ah": cap_Ah, "energy_Wh": en_Wh, "avg_I_A": avg_I, "avg_V_V": avg_V, "n": int(len(df))}


def compute_cycle_metrics(cells_res: Dict[str, object],
                          aux_res: Optional[Dict[str, object]],
                          current_threshold_A: float = 0.5) -> Dict[str, object]:
    """
    Returns dict with:
      - seg_df: charge/discharge segments with Ah/Wh
      - cycle_df: per-cycle efficiency table
      - notes / problems: message lists
    """
    notes: List[str] = []
    problems: List[str] = []

    # events source: prefer cells_res['events'], else aux_res['aux_events']
    ev = None
    if isinstance(cells_res, dict) and isinstance(cells_res.get("events"), pd.DataFrame) and len(cells_res["events"]):
        ev = cells_res["events"]
    elif aux_res and isinstance(aux_res.get("aux_events"), pd.DataFrame) and len(aux_res["aux_events"]):
        ev = aux_res["aux_events"]
        notes.append("Cells events not found; using Aux events as fallback.")
    else:
        problems.append("No available events; cannot infer charge/discharge segments.")
        return {"seg_df": pd.DataFrame(), "cycle_df": pd.DataFrame(), "notes": notes, "problems": problems}

    # Aux data and meta
    if not aux_res or "aux_data" not in aux_res or "aux_meta" not in aux_res:
        problems.append("AuxData missing; cannot compute capacities/energies.")
        return {"seg_df": pd.DataFrame(), "cycle_df": pd.DataFrame(), "notes": notes, "problems": problems}
    aux_df = aux_res["aux_data"]
    meta = aux_res.get("aux_meta", {}) or {}
    i_col = meta.get("current_col")
    v_col = meta.get("voltage_col") or meta.get("voltage_col".replace(" ", ""))  # tolerant
    if not i_col or i_col not in aux_df.columns:
        problems.append("Aux has no usable current column (current_col); cannot integrate charge/discharge.")
        return {"seg_df": pd.DataFrame(), "cycle_df": pd.DataFrame(), "notes": notes, "problems": problems}
    if (not v_col) or (v_col not in aux_df.columns):
        # voltage missing -> energy will be NaN
        notes.append("PackVoltage not found in Aux; energy (Wh) will be NaN.")
        v_col = None

    # segments
    ch_segs = _pair_segments(ev, "charge")
    dis_segs = _pair_segments(ev, "discharge")

    rows = []
    for k, (t0, t1) in enumerate(ch_segs, start=1):
        r = _integrate_segment(aux_df, t0, t1, i_col, v_col, "charge", current_threshold_A=current_threshold_A)
        rows.append({"type": "charge", "segment_id": k, "start": t0, "end": t1, "duration_s": (t1 - t0).total_seconds(), **r})
    for k, (t0, t1) in enumerate(dis_segs, start=1):
        r = _integrate_segment(aux_df, t0, t1, i_col, v_col, "discharge", current_threshold_A=current_threshold_A)
        rows.append({"type": "discharge", "segment_id": k, "start": t0, "end": t1, "duration_s": (t1 - t0).total_seconds(), **r})
    # idle segments from gaps between adjacent segments
    idle_rows: List[Dict[str, object]] = []
    all_segs = sorted(ch_segs + dis_segs, key=lambda seg: seg[0])
    for (s0, e0), (s1, e1) in zip(all_segs, all_segs[1:]):
        gap_sec = (s1 - e0).total_seconds()
        if gap_sec > 0:
            idle_rows.append({
                "type": "idle",
                "segment_id": len(idle_rows) + 1,
                "start": e0,
                "end": s1,
                "duration_s": gap_sec,
                "capacity_Ah": np.nan,
                "energy_Wh": np.nan,
                "avg_I_A": np.nan,
                "avg_V_V": np.nan,
                "n": 0,
            })
    rows.extend(idle_rows)
    seg_df = pd.DataFrame(rows, columns=[
        "type","segment_id","start","end","duration_s","capacity_Ah","energy_Wh","avg_I_A","avg_V_V","n"
    ]).sort_values(["start","type"]).reset_index(drop=True)

    # per-cycle efficiency: pair every charge with the next discharge whose start >= charge_end
    cycle_rows = []
    dis_list = list(dis_segs)
    j = 0
    for i, (c0, c1) in enumerate(ch_segs, start=1):
        while j < len(dis_list) and dis_list[j][0] < c1:
            j += 1
        if j >= len(dis_list):
            break
        d0, d1 = dis_list[j]
        c_row = seg_df[(seg_df["type"]=="charge") & (seg_df["start"]==c0) & (seg_df["end"]==c1)]
        d_row = seg_df[(seg_df["type"]=="discharge") & (seg_df["start"]==d0) & (seg_df["end"]==d1)]
        if len(c_row)==1 and len(d_row)==1:
            cA = float(c_row.iloc[0]["capacity_Ah"]); dA = float(d_row.iloc[0]["capacity_Ah"])
            cW = float(c_row.iloc[0]["energy_Wh"]);   dW = float(d_row.iloc[0]["energy_Wh"])
            cap_eff = float(dA/cA) if cA and np.isfinite(cA) and cA>0 else np.nan
            eng_eff = float(dW/cW) if cW and np.isfinite(cW) and cW>0 else np.nan
            cycle_rows.append({
                "cycle_id": i,
                "charge_start": c0, "charge_end": c1,
                "discharge_start": d0, "discharge_end": d1,
                "charge_capacity_Ah": cA, "discharge_capacity_Ah": dA, "capacity_efficiency": cap_eff,
                "charge_energy_Wh": cW, "discharge_energy_Wh": dW, "energy_efficiency": eng_eff,
            })
            j += 1
    cycle_df = pd.DataFrame(cycle_rows, columns=[
        "cycle_id","charge_start","charge_end","discharge_start","discharge_end",
        "charge_capacity_Ah","discharge_capacity_Ah","capacity_efficiency",
        "charge_energy_Wh","discharge_energy_Wh","energy_efficiency"
    ])
    # completeness by energy efficiency in [0.5, 1.0]
    if len(cycle_df):
        _ee = pd.to_numeric(cycle_df.get("energy_efficiency"), errors="coerce")
        cycle_df["complete_by_energy"] = (_ee >= 0.5) & (_ee <= 1.0)
        cycle_df["flag_reason"] = np.where(~cycle_df["complete_by_energy"],
                                           np.where(_ee > 1.0, "energy_efficiency>100%", np.where(_ee < 0.5, "energy_efficiency<50%", "unknown")),
                                           "")

    # totals across entire dataset (by segments)
    totals = {}
    try:
        _ch = seg_df[seg_df["type"]=="charge"] if len(seg_df) else pd.DataFrame()
        _di = seg_df[seg_df["type"]=="discharge"] if len(seg_df) else pd.DataFrame()
        _t_charge_Ah = float(pd.to_numeric(_ch.get("capacity_Ah"), errors="coerce").sum()) if len(_ch) else 0.0
        _t_dis_Ah    = float(pd.to_numeric(_di.get("capacity_Ah"), errors="coerce").sum()) if len(_di) else 0.0
        _t_charge_Wh = float(pd.to_numeric(_ch.get("energy_Wh"), errors="coerce").sum())   if len(_ch) else 0.0
        _t_dis_Wh    = float(pd.to_numeric(_di.get("energy_Wh"), errors="coerce").sum())   if len(_di) else 0.0
        _t_cap_eff = (_t_dis_Ah / _t_charge_Ah) if (_t_charge_Ah > 0) else np.nan
        _t_energy_eff = (_t_dis_Wh / _t_charge_Wh) if (_t_charge_Wh > 0) else np.nan
        totals = {
            "total_charge_capacity_Ah": _t_charge_Ah,
            "total_discharge_capacity_Ah": _t_dis_Ah,
            "total_capacity_efficiency": _t_cap_eff,
            "total_charge_energy_Wh": _t_charge_Wh,
            "total_discharge_energy_Wh": _t_dis_Wh,
            "total_energy_efficiency": _t_energy_eff,
        }
        _total_energy_complete = bool(np.isfinite(_t_energy_eff) and (_t_energy_eff >= 0.5) and (_t_energy_eff <= 1.5))
        if not np.isfinite(_t_energy_eff):
            _total_energy_reason = "total energy efficiency invalid"
        elif _t_energy_eff > 1.5:
            _total_energy_reason = "total energy efficiency >150%"
        elif _t_energy_eff < 0.5:
            _total_energy_reason = "total energy efficiency <50%"
        else:
            _total_energy_reason = ""
        totals["total_energy_complete"] = _total_energy_complete
        totals["total_energy_flag_reason"] = _total_energy_reason
    except Exception:
        totals = {}

    return {"seg_df": seg_df, "cycle_df": cycle_df, "totals": totals, "notes": notes, "problems": problems}


def _fmt_ratio(x: float) -> str:
    if x is None or not np.isfinite(x):
        return "--"
    return f"{x:.2%}"


def render_cycles_card(cells_res: Dict[str, object],
                       aux_res: Optional[Dict[str, object]],
                       current_threshold_A: float = 0.5) -> str:
    """Render an HTML card <div class='card'>...</div> for embedding."""
    res = compute_cycle_metrics(cells_res, aux_res, current_threshold_A=current_threshold_A)
    seg_df = res.get("seg_df"); cyc_df = res.get("cycle_df"); totals = res.get("totals", {})
    notes = res.get("notes", []); problems = res.get("problems", [])

    parts = ["<div class='card'><h2>Charge/Discharge Efficiency (by cycle)</h2>"]
    if problems:
        parts.append("<p class='note'>" + " | ".join(_html.escape(str(x)) for x in problems) + "</p>")
        parts.append("</div>")
        return "".join(parts)
    if notes:
        parts.append("<p class='note'>" + " | ".join(_html.escape(str(x)) for x in notes) + "</p>")

    def _tbl(df: pd.DataFrame, cols: List[str]) -> str:
        if df is None or len(df)==0:
            return "<p><em>No data.</em></p>"
        return df.loc[:, cols].round(3).to_html(index=False, border=0)

    # Overall totals
    if totals:
        try:
            t_charge_Wh = float(totals.get("total_charge_energy_Wh"))
            t_dis_Wh    = float(totals.get("total_discharge_energy_Wh"))
            t_e_eff     = totals.get("total_energy_efficiency")
            t_charge_Ah = float(totals.get("total_charge_capacity_Ah"))
            t_dis_Ah    = float(totals.get("total_discharge_capacity_Ah"))
            t_c_eff     = totals.get("total_capacity_efficiency")
            parts.append("<h3>Overall</h3>")
            parts.append("<ul>"
                         f"<li>Charge energy (Wh): {t_charge_Wh:.3f}; Discharge energy (Wh): {t_dis_Wh:.3f}; Total energy efficiency: {_fmt_ratio(t_e_eff)}</li>"
                         f"<li>Charge capacity (Ah): {t_charge_Ah:.3f}; Discharge capacity (Ah): {t_dis_Ah:.3f}; Total capacity efficiency: {_fmt_ratio(t_c_eff)}</li>"
                         "</ul>")
        except Exception:
            pass

    # Segments
    parts.append("<h3>Segments (charge/discharge)</h3>")
    seg_cols = ["type","segment_id","start","end","duration_s","capacity_Ah","energy_Wh","avg_I_A","avg_V_V"]
    parts.append(_tbl(seg_df, [c for c in seg_cols if c in seg_df.columns]))

    # Efficiencies
    parts.append("<h3>Efficiency (per cycle)</h3>")
    if cyc_df is None or len(cyc_df)==0:
        parts.append("<p><em>No matched charge→discharge cycles found.</em></p>")
    else:
        df2 = cyc_df.copy()
        if "capacity_efficiency" in df2.columns:
            df2["capacity_efficiency"] = df2["capacity_efficiency"].map(_fmt_ratio)
        if "energy_efficiency" in df2.columns:
            df2["energy_efficiency"]   = df2["energy_efficiency"].map(_fmt_ratio)
        cols = ["cycle_id","charge_start","charge_end","discharge_start","discharge_end",
                "charge_capacity_Ah","discharge_capacity_Ah","capacity_efficiency",
                "charge_energy_Wh","discharge_energy_Wh","energy_efficiency"]
        if "complete_by_energy" in cyc_df.columns:
            df2["Complete(energy)"] = cyc_df["complete_by_energy"].map(lambda x: "Yes" if bool(x) else "No")
            cols.append("Complete(energy)")
        if "flag_reason" in cyc_df.columns:
            cols.append("flag_reason")
        parts.append(_tbl(df2, [c for c in cols if c in df2.columns]))
        # conclusion
        try:
            if "complete_by_energy" in cyc_df.columns:
                n_all = int(len(cyc_df)); n_bad = int((~cyc_df["complete_by_energy"]).sum())
                if n_bad > 0:
                    bad_ids = ", ".join(str(int(x)) for x in cyc_df.loc[~cyc_df["complete_by_energy"], "cycle_id"].tolist())
                    parts.append(f"<p class='note'>Conclusion: {n_bad}/{n_all} cycles appear incomplete/suspicious (IDs: {bad_ids}). Criterion: energy efficiency outside 50%–100%.</p>")
                else:
                    parts.append(f"<p class='note'>Conclusion: All {n_all} cycles have energy efficiency within 50%–100%, judged complete.</p>")
        except Exception:
            pass

    parts.append("<p class='note'>Definition: capacity = ∫|I| dt / 3600; energy = ∫|V·I| dt / 3600. Samples below |I| ≤ {thr} A are ignored in integration. You can adjust threshold via render_cycles_card(current_threshold_A=...).</p>".format(thr=current_threshold_A))
    parts.append("<p class='note'>Energy efficiency is used to judge completeness: >100% or <50% is flagged.</p>")
    parts.append("</div>")
    return "".join(parts)


def _nearest_idx_from_series(tseries: pd.Series, ts: pd.Timestamp) -> Optional[int]:
    try:
        if ts is None or pd.isna(ts) or tseries is None or len(tseries) == 0:
            return None
        tser = pd.to_datetime(tseries, errors="coerce")
        if tser.isna().all():
            return None
        return int((tser - pd.to_datetime(ts)).abs().argmin())
    except Exception:
        return None


def _pair_event_segments_indexed(data_time: pd.Series, ev: pd.DataFrame, kind: str) -> List[Tuple[int, int]]:
    out: List[Tuple[int, int]] = []
    if ev is None or len(ev) == 0:
        return out
    ev2 = ev.copy(); ev2["time"] = pd.to_datetime(ev2["time"], errors="coerce")
    starts = ev2[ev2["event_type"] == f"{kind}_start"]["time"].sort_values().tolist()
    ends   = ev2[ev2["event_type"] == f"{kind}_end"]["time"].sort_values().tolist()
    i = j = 0
    while i < len(starts) and j < len(ends):
        if starts[i] <= ends[j]:
            i0 = _nearest_idx_from_series(data_time, starts[i])
            i1 = _nearest_idx_from_series(data_time, ends[j])
            if i0 is not None and i1 is not None and i1 > i0:
                out.append((int(i0), int(i1)))
            i += 1; j += 1
        else:
            j += 1
    return out


def _load_temp_groups_best_effort(hint_root: Optional[str] = None, aux_meta: Optional[dict] = None) -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    if _lt is None:
        return out
    here = os.path.abspath(os.path.dirname(__file__))
    cand_roots: List[str] = []
    if isinstance(hint_root, str) and hint_root.strip():
        cand_roots.append(os.path.abspath(hint_root))
    try:
        if isinstance(aux_meta, dict) and isinstance(aux_meta.get("aux_folder"), str):
            cand_roots.append(os.path.abspath(os.path.dirname(aux_meta.get("aux_folder"))))
    except Exception:
        pass
    cand_roots += [
        os.path.abspath(os.path.join(os.getcwd(), "data")),
        os.path.abspath(os.path.join(here, os.pardir, "data")),
        os.path.abspath(os.path.join(os.path.dirname(os.getcwd()), "data")),
        os.getcwd(),
    ]
    files_by_group: Dict[str, List[str]] = {}
    for root in cand_roots:
        try:
            grp = {}
            for which in ["Temp1", "Temp2", "Temp3"]:
                fps = _lt._glob_candidates(root, which)
                if fps:
                    grp[which] = fps
            if grp:
                files_by_group = grp
                break
        except Exception:
            continue
    if not files_by_group:
        return out
    for k, files in files_by_group.items():
        try:
            if not files:
                continue
            dfs = []
            for fp in files:
                try:
                    df_raw = _lt._read_csv(fp)
                except Exception:
                    continue
                df_clean, _ = _lt._clean_dataframe_columns(df_raw)
                df_shift, _ = _lt._maybe_shift_header_left(df_clean, manual_left=0, group_name=k)
                try:
                    if "_Time" not in df_shift.columns:
                        tcol = _lt._find_time_col(df_shift)
                        if tcol:
                            df_shift = df_shift.rename(columns={tcol: "_Time"})
                except Exception:
                    pass
                df_can = _lt._canonize_temperature_columns(df_shift)
                # Match legacy temps scaling: values are 1/10 °C -> divide by 10
                try:
                    for _c in [c for c in df_can.columns if c != "_Time"]:
                        df_can[_c] = pd.to_numeric(df_can[_c], errors='coerce') / 10.0
                except Exception:
                    pass
                dfs.append(df_can)
            if not dfs:
                continue
            df_all = pd.concat(dfs, ignore_index=True)
            df_all["_Time"] = pd.to_datetime(df_all["_Time"], errors='coerce')
            df_all = df_all.dropna(subset=["_Time"]).sort_values("_Time").reset_index(drop=True)
            df_all = _lt._uniform_resample(df_all, rule="1min")
            out[k] = df_all
        except Exception:
            continue
    return out


def _cell_triplet_from_row(row: Optional[pd.Series], cell_str: str) -> Dict[str, float]:
    out = {"T1": float("nan"), "T2": float("nan"), "T3": float("nan")}
    if row is None or not isinstance(row, pd.Series) or row.empty:
        return out
    import re as _re
    try:
        idx = int("".join(_re.findall(r"\d+", str(cell_str)))) if cell_str else None
    except Exception:
        idx = None
    if idx is None:
        return out
    for col, val in row.items():
        try:
            v = float(val)
        except Exception:
            continue
        if not np.isfinite(v):
            continue
        name = str(col)
        name_low = name.lower()
        if f"t{idx}".lower() not in name_low:
            continue
        grp_match = _re.search(r"temp\s*([123])", name_low)
        if grp_match:
            key = f"T{grp_match.group(1)}"
            out[key] = v
        else:
            for key in ("T1", "T2", "T3"):
                if not np.isfinite(out[key]):
                    out[key] = v
                    break
    # Fallback: if no per-cell match, try pack-level T1/T2/T3 columns (e.g., "T1","Temp1")
    if not any(np.isfinite(val) for val in out.values()):
        try:
            for key, aliases in (
                ("T1", ["T1", "Temp1"]),
                ("T2", ["T2", "Temp2"]),
                ("T3", ["T3", "Temp3"]),
            ):
                if np.isfinite(out[key]):
                    continue
                for alias in aliases:
                    if alias in row.index:
                        vv = float(pd.to_numeric(row.get(alias), errors="coerce"))
                        if np.isfinite(vv):
                            out[key] = vv
                            break
        except Exception:
            pass
    return out


def compute_charge_end_max_voltage_temp_records(cells_res: Dict[str, object],
                                                aux_res: Optional[Dict[str, object]] = None,
                                                max_items: int = 2,
                                                charge_times: Optional[List[pd.Timestamp]] = None,
                                                temp_frame: Optional[pd.DataFrame] = None) -> List[Dict[str, object]]:
    """For each charge_end, return highest-voltage cell with its voltage, T1/T2/T3 temps, and current."""

    def _cells_frame() -> Optional[pd.DataFrame]:
        try:
            df = cells_res.get("cells_df") if isinstance(cells_res, dict) else None
            data_df = cells_res.get("data") if isinstance(cells_res, dict) else None
            if not isinstance(df, pd.DataFrame) or df.empty:
                return None
            if isinstance(data_df, pd.DataFrame) and "_Time" in data_df.columns:
                ts = pd.to_datetime(data_df["_Time"], errors="coerce")
                idx = ts.reindex(df.index)
            else:
                idx = pd.to_datetime(df.index, errors="coerce") if hasattr(df, "index") else None
            if idx is None:
                return None
            mask = idx.notna()
            if not mask.any():
                return None
            frame = df.loc[mask].apply(pd.to_numeric, errors="coerce").dropna(how="all")
            if frame.empty:
                return None
            times = pd.to_datetime(idx.loc[mask], errors="coerce")
            mask_time = times.notna()
            if not mask_time.any():
                return None
            frame = frame.loc[mask_time]
            times = times.loc[mask_time]
            frame.index = times
            return frame.sort_index()
        except Exception:
            return None

    def _temps_frame() -> Optional[pd.DataFrame]:
        if isinstance(temp_frame, pd.DataFrame) and not temp_frame.empty:
            return temp_frame
        try:
            aux_meta_local = None
            if isinstance(aux_res, dict) and isinstance(aux_res.get("aux_meta"), dict):
                aux_meta_local = aux_res.get("aux_meta")
        except Exception:
            aux_meta_local = None
        temps_groups: Dict[str, pd.DataFrame] = {}
        try:
            hint_root = None
            try:
                if isinstance(aux_res, dict):
                    hint_root = aux_res.get("dataset_root") or None
                    if not hint_root:
                        folder = aux_res.get("aux_folder")
                        if isinstance(folder, str) and folder:
                            hint_root = os.path.abspath(os.path.join(folder, os.pardir))
            except Exception:
                hint_root = None
            temps_groups = _load_temp_groups_best_effort(hint_root=hint_root, aux_meta=aux_meta_local)
        except Exception:
            temps_groups = {}
        frames: List[pd.DataFrame] = []
        for gname, gdf in temps_groups.items():
            if not isinstance(gdf, pd.DataFrame) or gdf.empty or gdf.shape[1] <= 1:
                continue
            g = gdf.copy()
            if "_Time" not in g.columns:
                continue
            g["_Time"] = pd.to_datetime(g["_Time"], errors="coerce")
            g = g.dropna(subset=["_Time"]).set_index("_Time").sort_index()
            if g.empty:
                continue
            rename_map = {col: f"{gname}_{col}" for col in g.columns if col not in {"_Time"}}
            g = g.rename(columns=rename_map)
            g = g.apply(pd.to_numeric, errors="coerce").dropna(how="all")
            if g.empty:
                continue
            frames.append(g)
        if not frames:
            return None
        try:
            merged = pd.concat(frames, axis=1, join="outer").sort_index()
            merged = merged.apply(pd.to_numeric, errors="coerce").dropna(how="all")
            return merged if not merged.empty else None
        except Exception:
            return None

    def _snapshot(frame: Optional[pd.DataFrame], ts) -> Optional[pd.Series]:
        if frame is None or frame.empty:
            return None
        try:
            ts_dt = pd.to_datetime(ts, errors="coerce")
        except Exception:
            return None
        if pd.isna(ts_dt):
            return None
        idx = frame.index
        try:
            lt_mask = idx < ts_dt
            if np.any(lt_mask):
                pos = int(np.flatnonzero(lt_mask)[-1])
                base_ts = idx[pos]
                while pos > 0 and idx[pos - 1] == base_ts:
                    pos -= 1
                return frame.iloc[pos]
            ge_mask = idx >= ts_dt
            if np.any(ge_mask):
                pos = int(np.flatnonzero(ge_mask)[0])
                return frame.iloc[pos]
        except Exception:
            return None
        try:
            return frame.iloc[-1]
        except Exception:
            return None

    def _pick_temp(row: Optional[pd.Series]) -> Tuple[str, float]:
        if row is None or not isinstance(row, pd.Series) or row.empty:
            return "", float("nan")
        best_name = ""
        best_val = float("nan")
        import re as _re
        for col, val in row.items():
            try:
                v = float(val)
            except Exception:
                continue
            if not np.isfinite(v):
                continue
            name = str(col)
            m = _re.search(r'T([1-3])', name, flags=_re.IGNORECASE)
            if not m:
                continue
            if (not np.isfinite(best_val)) or v > best_val:
                best_val = v
                best_name = f"T{m.group(1)}"
        return best_name, best_val

    def _snapshot_current(aux_res_local: Optional[Dict[str, object]], ts):
        if not isinstance(aux_res_local, dict):
            return float("nan")
        aux_data = aux_res_local.get("aux_data")
        aux_meta = aux_res_local.get("aux_meta") if isinstance(aux_res_local.get("aux_meta"), dict) else {}
        current_col = None
        try:
            current_col = aux_meta.get("current_col")
        except Exception:
            current_col = None
        if aux_data is None or current_col is None:
            return float("nan")
        try:
            df = aux_data.copy()
            if "_Time" not in df.columns:
                return float("nan")
            df["_Time"] = pd.to_datetime(df["_Time"], errors="coerce")
            df = df.dropna(subset=["_Time"]).set_index("_Time").sort_index()
            snap = _snapshot(df[[current_col]], ts)
            if isinstance(snap, pd.Series):
                return float(pd.to_numeric(snap.squeeze(), errors="coerce"))
        except Exception:
            return float("nan")
        return float("nan")

    # collect charge_end times
    times: List[pd.Timestamp] = []
    if charge_times:
        for t in charge_times:
            try:
                tt = pd.to_datetime(t, errors="coerce")
            except Exception:
                tt = pd.NaT
            if pd.isna(tt) or tt in times:
                continue
            times.append(tt)
            if len(times) >= max_items:
                break
    if not times:
        try:
            ev = cells_res.get("events") if isinstance(cells_res, dict) else None
            if isinstance(ev, pd.DataFrame) and "event_type" in ev.columns:
                sub = ev[ev["event_type"] == "charge_end"].copy()
                sub["time"] = pd.to_datetime(sub.get("time"), errors="coerce")
                sub = sub.dropna(subset=["time"]).sort_values("time")
                for _, r in sub.iterrows():
                    tt = pd.to_datetime(r.get("time"), errors="coerce")
                    if pd.isna(tt) or tt in times:
                        continue
                    times.append(tt)
                    if len(times) >= max_items:
                        break
        except Exception:
            times = []

    if not times:
        return []

    v_frame = _cells_frame()
    t_frame = _temps_frame()
    records: List[Dict[str, object]] = []
    for ts in times:
        snap_v = _snapshot(v_frame, ts)
        if snap_v is None or not isinstance(snap_v, pd.Series):
            continue
        row_v = pd.to_numeric(snap_v, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
        if row_v.empty:
            continue
        try:
            cell = str(row_v.idxmax())
            val_v = float(row_v.max())
        except Exception:
            continue

        snap_t = _snapshot(t_frame, ts)
        snap_t_numeric = pd.to_numeric(snap_t, errors="coerce") if isinstance(snap_t, pd.Series) else snap_t
        triplet = _cell_triplet_from_row(snap_t_numeric, cell)
        best_probe = ""
        best_temp = float("nan")
        for key in ("T1", "T2", "T3"):
            val = triplet.get(key, float("nan"))
            if not np.isfinite(val):
                continue
            if (not np.isfinite(best_temp)) or val > best_temp:
                best_temp = val
                best_probe = key
        if not np.isfinite(best_temp):
            best_probe, best_temp = _pick_temp(snap_t_numeric)
        current_val = _snapshot_current(aux_res, ts)
        records.append({
            "time": ts,
            "cell": cell,
            "voltage": val_v,
            "sensor": best_probe,
            "temp": best_temp,
            "max_temp_cell": "",
            "max_temp": float("nan"),
            "temp_T1": triplet.get("T1", float("nan")),
            "temp_T2": triplet.get("T2", float("nan")),
            "temp_T3": triplet.get("T3", float("nan")),
            "current": current_val,
        })
    return records[:max_items]


def compute_charge_end_max_voltage_temp_records(cells_res: Dict[str, object],
                                                aux_res: Optional[Dict[str, object]] = None,
                                                max_items: int = 2,
                                                charge_times: Optional[List[pd.Timestamp]] = None,
                                                temp_frame: Optional[pd.DataFrame] = None) -> List[Dict[str, object]]:
    """For each charge_end, return the highest-voltage cell with its voltage, T1/T2/T3 temps, and current."""

    def _cells_frame() -> Optional[pd.DataFrame]:
        try:
            df = cells_res.get("cells_df") if isinstance(cells_res, dict) else None
            data_df = cells_res.get("data") if isinstance(cells_res, dict) else None
            if not isinstance(df, pd.DataFrame) or df.empty:
                return None
            if isinstance(data_df, pd.DataFrame) and "_Time" in data_df.columns:
                ts = pd.to_datetime(data_df["_Time"], errors="coerce")
                idx = ts.reindex(df.index)
            else:
                idx = pd.to_datetime(df.index, errors="coerce") if hasattr(df, "index") else None
            if idx is None:
                return None
            mask = idx.notna()
            if not mask.any():
                return None
            frame = df.loc[mask].apply(pd.to_numeric, errors="coerce").dropna(how="all")
            if frame.empty:
                return None
            times = pd.to_datetime(idx.loc[mask], errors="coerce")
            mask_time = times.notna()
            if not mask_time.any():
                return None
            frame = frame.loc[mask_time]
            times = times.loc[mask_time]
            frame.index = times
            return frame.sort_index()
        except Exception:
            return None

    def _temps_frame() -> Optional[pd.DataFrame]:
        if isinstance(temp_frame, pd.DataFrame) and not temp_frame.empty:
            return temp_frame
        try:
            aux_meta_local = None
            if isinstance(aux_res, dict) and isinstance(aux_res.get("aux_meta"), dict):
                aux_meta_local = aux_res.get("aux_meta")
        except Exception:
            aux_meta_local = None
        temps_groups: Dict[str, pd.DataFrame] = {}
        try:
            hint_root = None
            try:
                if isinstance(aux_res, dict):
                    hint_root = aux_res.get("dataset_root") or None
                    if not hint_root:
                        folder = aux_res.get("aux_folder")
                        if isinstance(folder, str) and folder:
                            hint_root = os.path.abspath(os.path.join(folder, os.pardir))
            except Exception:
                hint_root = None
            temps_groups = _load_temp_groups_best_effort(hint_root=hint_root, aux_meta=aux_meta_local)
        except Exception:
            temps_groups = {}
        frames: List[pd.DataFrame] = []
        for gname, gdf in temps_groups.items():
            if not isinstance(gdf, pd.DataFrame) or gdf.empty or gdf.shape[1] <= 1:
                continue
            g = gdf.copy()
            if "_Time" not in g.columns:
                continue
            g["_Time"] = pd.to_datetime(g["_Time"], errors="coerce")
            g = g.dropna(subset=["_Time"]).set_index("_Time").sort_index()
            if g.empty:
                continue
            rename_map = {col: f"{gname}_{col}" for col in g.columns if col not in {"_Time"}}
            g = g.rename(columns=rename_map)
            g = g.apply(pd.to_numeric, errors="coerce").dropna(how="all")
            if g.empty:
                continue
            frames.append(g)
        if not frames:
            return None
        try:
            merged = pd.concat(frames, axis=1, join="outer").sort_index()
            merged = merged.apply(pd.to_numeric, errors="coerce").dropna(how="all")
            return merged if not merged.empty else None
        except Exception:
            return None

    def _snapshot(frame: Optional[pd.DataFrame], ts) -> Optional[pd.Series]:
        if frame is None or frame.empty:
            return None
        try:
            ts_dt = pd.to_datetime(ts, errors="coerce")
        except Exception:
            return None
        if pd.isna(ts_dt):
            return None
        idx = frame.index
        try:
            lt_mask = idx < ts_dt
            if np.any(lt_mask):
                pos = int(np.flatnonzero(lt_mask)[-1])
                base_ts = idx[pos]
                while pos > 0 and idx[pos - 1] == base_ts:
                    pos -= 1
                return frame.iloc[pos]
            ge_mask = idx >= ts_dt
            if np.any(ge_mask):
                pos = int(np.flatnonzero(ge_mask)[0])
                return frame.iloc[pos]
        except Exception:
            return None
        try:
            return frame.iloc[-1]
        except Exception:
            return None

    def _pick_temp(row: Optional[pd.Series]) -> Tuple[str, float]:
        if row is None or not isinstance(row, pd.Series) or row.empty:
            return "", float("nan")
        best_name = ""
        best_val = float("nan")
        import re as _re
        for col, val in row.items():
            try:
                v = float(val)
            except Exception:
                continue
            if not np.isfinite(v):
                continue
            name = str(col)
            m = _re.search(r'T([1-3])', name, flags=_re.IGNORECASE)
            if not m:
                continue
            if (not np.isfinite(best_val)) or v > best_val:
                best_val = v
                best_name = f"T{m.group(1)}"
        return best_name, best_val

    def _snapshot_current(aux_res_local: Optional[Dict[str, object]], ts):
        if not isinstance(aux_res_local, dict):
            return float("nan")
        aux_data = aux_res_local.get("aux_data")
        aux_meta = aux_res_local.get("aux_meta") if isinstance(aux_res_local.get("aux_meta"), dict) else {}
        current_col = None
        try:
            current_col = aux_meta.get("current_col")
        except Exception:
            current_col = None
        if aux_data is None or current_col is None:
            return float("nan")
        try:
            df = aux_data.copy()
            if "_Time" not in df.columns:
                return float("nan")
            df["_Time"] = pd.to_datetime(df["_Time"], errors="coerce")
            df = df.dropna(subset=["_Time"])
            df = df.set_index("_Time").sort_index()
            snap = _snapshot(df[[current_col]], ts)
            if isinstance(snap, pd.Series):
                return float(pd.to_numeric(snap.squeeze(), errors="coerce"))
        except Exception:
            return float("nan")
        return float("nan")

    # determine charge_end times
    times: List[pd.Timestamp] = []
    if charge_times:
        for t in charge_times:
            try:
                tt = pd.to_datetime(t, errors="coerce")
            except Exception:
                tt = pd.NaT
            if pd.isna(tt) or tt in times:
                continue
            times.append(tt)
            if len(times) >= max_items:
                break
    if not times:
        try:
            ev = cells_res.get("events") if isinstance(cells_res, dict) else None
            if isinstance(ev, pd.DataFrame) and "event_type" in ev.columns:
                sub = ev[ev["event_type"] == "charge_end"].copy()
                sub["time"] = pd.to_datetime(sub.get("time"), errors="coerce")
                sub = sub.dropna(subset=["time"]).sort_values("time")
                for _, r in sub.iterrows():
                    tt = pd.to_datetime(r.get("time"), errors="coerce")
                    if pd.isna(tt) or tt in times:
                        continue
                    times.append(tt)
                    if len(times) >= max_items:
                        break
        except Exception:
            times = []

    if not times:
        return []

    v_frame = _cells_frame()
    t_frame = _temps_frame()
    records: List[Dict[str, object]] = []
    for ts in times:
        snap_v = _snapshot(v_frame, ts)
        if snap_v is None or not isinstance(snap_v, pd.Series):
            continue
        row_v = pd.to_numeric(snap_v, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
        if row_v.empty:
            continue
        try:
            cell = str(row_v.idxmax())
            val_v = float(row_v.max())
        except Exception:
            continue
        snap_t = _snapshot(t_frame, ts)
        snap_t_numeric = pd.to_numeric(snap_t, errors="coerce") if isinstance(snap_t, pd.Series) else snap_t
        triplet = _cell_triplet_from_row(snap_t_numeric, cell)
        best_probe = ""
        best_temp = float("nan")
        for key in ("T1", "T2", "T3"):
            val = triplet.get(key, float("nan"))
            if not np.isfinite(val):
                continue
            if (not np.isfinite(best_temp)) or val > best_temp:
                best_temp = val
                best_probe = key
        if not np.isfinite(best_temp):
            best_probe, best_temp = _pick_temp(snap_t_numeric)
        current_val = _snapshot_current(aux_res, ts)
        records.append({
            "time": ts,
            "cell": cell,
            "voltage": val_v,
            "sensor": best_probe,
            "temp": best_temp,
            "max_temp_cell": "",
            "max_temp": float("nan"),
            "temp_T1": triplet.get("T1", float("nan")),
            "temp_T2": triplet.get("T2", float("nan")),
            "temp_T3": triplet.get("T3", float("nan")),
            "current": current_val,
        })
    return records[:max_items]


def _fmt_ts(ts: Optional[pd.Timestamp]) -> str:
    try:
        if ts is None or pd.isna(ts):
            return "--"
        return pd.to_datetime(ts).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return "--"


def render_cd_overview_card(cells_res: Dict[str, object],
                            aux_res: Optional[Dict[str, object]]) -> str:
    parts: List[str] = ["<div class='card'><h2>Charge/Discharge Overview</h2>"]

    data = cells_res.get("data") if isinstance(cells_res, dict) else None
    cells_df = cells_res.get("cells_df") if isinstance(cells_res, dict) else None
    events = cells_res.get("events") if isinstance(cells_res, dict) else None
    deltaV_t = cells_res.get("deltaV_t") if isinstance(cells_res, dict) else None
    dataset_root = None
    try:
        if isinstance(cells_res, dict):
            dataset_root = cells_res.get("dataset_root")
            if not dataset_root:
                folder = cells_res.get("cells_folder")
                if isinstance(folder, str) and folder:
                    dataset_root = os.path.abspath(os.path.join(folder, os.pardir))
        if not dataset_root and isinstance(aux_res, dict):
            dataset_root = aux_res.get("dataset_root")
            if not dataset_root:
                folder = aux_res.get("aux_folder")
                if isinstance(folder, str) and folder:
                    dataset_root = os.path.abspath(os.path.join(folder, os.pardir))
    except Exception:
        dataset_root = None
    tseries = None
    try:
        if data is not None:
            tseries = pd.to_datetime(data.get("_Time")) if hasattr(data, 'get') else pd.to_datetime(data["_Time"])  # type: ignore
    except Exception:
        tseries = None

    # cycle count
    try:
        res = compute_cycle_metrics(cells_res, aux_res)
        cyc_df = res.get("cycle_df")
        cycle_count = int(len(cyc_df)) if isinstance(cyc_df, pd.DataFrame) else 0
    except Exception:
        cycle_count = 0

    # consistency stds
    std_charge_val: float = float("nan")
    std_dis_val: float = float("nan")
    try:
        if isinstance(cells_df, pd.DataFrame) and isinstance(events, pd.DataFrame) and tseries is not None:
            ch_segs = _pair_event_segments_indexed(tseries, events, "charge")
            di_segs = _pair_event_segments_indexed(tseries, events, "discharge")
            df_num_all = cells_df.apply(pd.to_numeric, errors='coerce')
            # charge: global highest single-cell voltage time within all charge segments
            best_v = -1e99; best_label = None
            if ch_segs:
                for i0, i1 in ch_segs:
                    sub = df_num_all.iloc[int(i0):int(i1)+1]
                    if sub.empty:
                        continue
                    row_max = sub.max(axis=1, skipna=True)
                    if len(row_max) == 0:
                        continue
                    lbl = row_max.idxmax()
                    try:
                        v = float(row_max.loc[lbl])
                    except Exception:
                        v = float('nan')
                    if np.isfinite(v) and v > best_v:
                        best_v = v; best_label = lbl
            else:
                row_max = df_num_all.max(axis=1, skipna=True)
                if len(row_max):
                    best_label = row_max.idxmax()
            if best_label is not None:
                try:
                    row = pd.to_numeric(cells_df.loc[best_label], errors='coerce').replace([np.inf,-np.inf], np.nan)
                    s = float(np.nanstd(row.to_numpy()))
                    if np.isfinite(s):
                        std_charge_val = s
                except Exception:
                    pass
            # discharge: global lowest single-cell voltage time within all discharge segments
            best_v2 = 1e99; best_label2 = None
            if di_segs:
                for i0, i1 in di_segs:
                    sub = df_num_all.iloc[int(i0):int(i1)+1]
                    if sub.empty:
                        continue
                    row_min = sub.min(axis=1, skipna=True)
                    if len(row_min) == 0:
                        continue
                    lbl = row_min.idxmin()
                    try:
                        v = float(row_min.loc[lbl])
                    except Exception:
                        v = float('nan')
                    if np.isfinite(v) and v < best_v2:
                        best_v2 = v; best_label2 = lbl
            else:
                row_min = df_num_all.min(axis=1, skipna=True)
                if len(row_min):
                    best_label2 = row_min.idxmin()
            if best_label2 is not None:
                try:
                    row = pd.to_numeric(cells_df.loc[best_label2], errors='coerce').replace([np.inf,-np.inf], np.nan)
                    s = float(np.nanstd(row.to_numpy()))
                    if np.isfinite(s):
                        std_dis_val = s
                except Exception:
                    pass
    except Exception:
        pass

    # voltage extremes
    vmax_val = vmin_val = float("nan"); vmax_cell = vmin_cell = ""; vmax_ts = vmin_ts = None
    try:
        if isinstance(cells_df, pd.DataFrame) and tseries is not None and len(cells_df):
            vm = -1e99; vn = 1e99; cM = cN = None; iM = iN = None
            for i in range(len(cells_df)):
                row = pd.to_numeric(cells_df.iloc[i], errors='coerce').replace([np.inf,-np.inf], np.nan)
                if row.notna().any():
                    rmax = row.max(); rmin = row.min()
                    if np.isfinite(rmax) and rmax > vm:
                        vm = float(rmax); cM = str(row.idxmax()); iM = i
                    if np.isfinite(rmin) and rmin < vn:
                        vn = float(rmin); cN = str(row.idxmin()); iN = i
            if cM is not None:
                vmax_val = vm; vmax_cell = cM; vmax_ts = tseries.iloc[int(iM)] if iM is not None else None
            if cN is not None:
                vmin_val = vn; vmin_cell = cN; vmin_ts = tseries.iloc[int(iN)] if iN is not None else None
    except Exception:
        pass

    # max ΔV
    dV_max = float("nan"); dV_ts = None; dV_hi_cell = dV_lo_cell = ""; dV_hi = dV_lo = float("nan")
    try:
        if deltaV_t is not None and tseries is not None and isinstance(cells_df, pd.DataFrame):
            dv = pd.to_numeric(deltaV_t, errors='coerce').replace([np.inf,-np.inf], np.nan)
            if len(dv):
                j = int(dv.idxmax()) if hasattr(dv, 'idxmax') else int(np.nanargmax(dv.to_numpy()))
                dV_max = float(dv.iloc[j]) if j is not None else float("nan")
                dV_ts = tseries.iloc[int(j)] if j is not None else None
                row = pd.to_numeric(cells_df.iloc[int(j)], errors='coerce').replace([np.inf,-np.inf], np.nan)
                if row.notna().any():
                    dV_hi = float(row.max()); dV_lo = float(row.min())
                    dV_hi_cell = str(row.idxmax()); dV_lo_cell = str(row.idxmin())
    except Exception:
        pass

    # temperature extremes
    tmax_val = tmin_val = float("nan"); tmax_cell = tmin_cell = ""; tmax_ts = tmin_ts = None
    dT_max = float("nan"); dT_ts = None; dT_hi_cell = dT_lo_cell = ""; dT_hi = dT_lo = float("nan")
    try:
        aux_meta = None
        try:
            if isinstance(aux_res, dict):
                aux_meta = aux_res.get("aux_meta")
        except Exception:
            aux_meta = None
        hint_root = None
        try:
            if isinstance(aux_meta, dict) and isinstance(aux_meta.get("aux_folder"), str):
                hint_root = os.path.abspath(os.path.dirname(aux_meta.get("aux_folder")))
        except Exception:
            hint_root = None
        # Try precomputed summary JSON from temps module first
        loaded_from_json = False
        try:
            if hint_root and os.path.isdir(hint_root):
                js = os.path.join(hint_root, "_temps_summary.json")
                if os.path.isfile(js):
                    import json as _json
                    with open(js, "r", encoding="utf-8") as jf:
                        J = _json.load(jf)
                    g = J.get("global", {}) if isinstance(J, dict) else {}
                    mx = g.get("max_temp") or {}
                    mn = g.get("min_temp") or {}
                    dT = g.get("max_deltaT") or {}
                    if mx:
                        tmax_val = float(mx.get("value", float("nan")))
                        tmax_cell = str(mx.get("cell", ""))
                        tmax_ts = pd.to_datetime(mx.get("time"), errors='coerce')
                    if mn:
                        tmin_val = float(mn.get("value", float("nan")))
                        tmin_cell = str(mn.get("cell", ""))
                        tmin_ts = pd.to_datetime(mn.get("time"), errors='coerce')
                    if dT:
                        dT_max = float(dT.get("value", float("nan")))
                        dT_ts = pd.to_datetime(dT.get("time"), errors='coerce')
                        dT_hi_cell = str(dT.get("hot_cell", "")); dT_hi = float(dT.get("hot_val", float("nan")))
                        dT_lo_cell = str(dT.get("cold_cell", "")); dT_lo = float(dT.get("cold_val", float("nan")))
                    loaded_from_json = True
        except Exception:
            loaded_from_json = False
        if not loaded_from_json:
            temp_groups = _load_temp_groups_best_effort(hint_root=hint_root, aux_meta=aux_meta)
            if temp_groups:
                for gname, gdf in temp_groups.items():
                    if gdf is None or gdf.empty or gdf.shape[1] <= 1:
                        continue
                t = pd.to_datetime(gdf["_Time"], errors='coerce')
                vals = gdf.drop(columns=["_Time"]).apply(pd.to_numeric, errors='coerce').replace([np.inf,-np.inf], np.nan)
                row_max = vals.max(axis=1, skipna=True)
                row_min = vals.min(axis=1, skipna=True)
                try:
                    jmax = int(row_max.idxmax()) if len(row_max) else None
                    jmin = int(row_min.idxmin()) if len(row_min) else None
                except Exception:
                    jmax = jmin = None
                if jmax is not None and np.isfinite(float(row_max.iloc[jmax])):
                    v = float(row_max.iloc[jmax])
                    if (not np.isfinite(tmax_val)) or v > tmax_val:
                        row = vals.iloc[int(jmax)]
                        tmax_val = v; tmax_cell = str(row.idxmax()); tmax_ts = t.iloc[int(jmax)]
                if jmin is not None and np.isfinite(float(row_min.iloc[jmin])):
                    v = float(row_min.iloc[jmin])
                    if (not np.isfinite(tmin_val)) or v < tmin_val:
                        row = vals.iloc[int(jmin)]
                        tmin_val = v; tmin_cell = str(row.idxmin()); tmin_ts = t.iloc[int(jmin)]
                dT = (row_max - row_min)
                if len(dT):
                    try:
                        k = int(dT.idxmax())
                        v = float(dT.iloc[k])
                        if (not np.isfinite(dT_max)) or v > dT_max:
                            r = vals.iloc[int(k)]
                            dT_max = v; dT_ts = t.iloc[int(k)]
                            dT_hi = float(r.max()); dT_lo = float(r.min())
                            dT_hi_cell = str(r.idxmax()); dT_lo_cell = str(r.idxmin())
                    except Exception:
                        pass
    except Exception:
        pass

    # faults >= 3 (best-effort)
    faults_tbl_html = ""
    try:
        from .legacy_cells_aux import _find_fault_dir_for_report, _load_fault_rows_df
        fdir = _find_fault_dir_for_report(None, dataset_root)
        fdf = _load_fault_rows_df(fdir)
        if fdf is not None and len(fdf):
            g = fdf.copy(); g["ts"] = pd.to_datetime(g["ts"], errors='coerce')
            bounds = (g.groupby("fault").agg(first=("ts","min"), last=("ts","max"), level=("level","max"), occurrences=("ts","size")).reset_index())
            bounds["duration"] = bounds["last"] - bounds["first"]
            bounds = bounds.sort_values(["first","fault"]).reset_index(drop=True)
            disp = bounds.rename(columns={"fault":"Fault","level":"Level","first":"First","last":"Last","duration":"Window","occurrences":"Rows"})
            faults_tbl_html = disp.to_html(index=False, border=0)
    except Exception:
        faults_tbl_html = ""

    # outliers
    z_top_cell = ""; z_top_val = float("nan"); s_top_cell = d_top_cell = v_top_cell = ""; s_top = d_top = v_top = float("nan")
    try:
        if isinstance(cells_df, pd.DataFrame) and len(cells_df):
            try:
                t = pd.to_datetime(data.get("_Time")) if hasattr(data, 'get') else pd.to_datetime(data["_Time"])  # type: ignore
                tsec = (pd.to_datetime(t).astype('int64')/1e9).to_numpy()
            except Exception:
                tsec = np.arange(len(cells_df), dtype=float)
            rows = []
            for c in cells_df.columns:
                y = pd.to_numeric(cells_df[c], errors='coerce').replace([np.inf,-np.inf], np.nan).to_numpy(dtype=float)
                if _lin_slope_std_vs_time is not None:
                    s, _ = _lin_slope_std_vs_time(y, tsec)
                else:
                    xx = np.arange(len(y)); mask = np.isfinite(y)
                    if mask.sum() >= 2:
                        xm = xx[mask].mean(); ym = np.nanmean(y[mask])
                        denom = ((xx[mask]-xm)**2).sum() or 1.0
                        s = float(((xx[mask]-xm)*(y[mask]-ym)).sum()/denom)
                    else:
                        s = 0.0
                dv = float(y[np.isfinite(y)][-1] - y[np.isfinite(y)][0]) if np.isfinite(y).sum() >= 2 else float("nan")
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
                dfw = dfw.replace([np.inf,-np.inf], np.nan)
                try:
                    r = dfw.sort_values("z_score", ascending=False).iloc[0]
                    z_top_cell = str(r["cell"]); z_top_val = float(r["z_score"]) if pd.notna(r["z_score"]) else float("nan")
                except Exception:
                    pass
                try:
                    r = dfw.sort_values("slope_Vps_dev", ascending=False).iloc[0]
                    s_top_cell = str(r["cell"]); s_top = float(r["slope_Vps_dev"]) if pd.notna(r["slope_Vps_dev"]) else float("nan")
                except Exception:
                    pass
                try:
                    r = dfw.sort_values("deltaV_V_dev", ascending=False).iloc[0]
                    d_top_cell = str(r["cell"]); d_top = float(r["deltaV_V_dev"]) if pd.notna(r["deltaV_V_dev"]) else float("nan")
                except Exception:
                    pass
                try:
                    r = dfw.sort_values("var_V2_dev", ascending=False).iloc[0]
                    v_top_cell = str(r["cell"]); v_top = float(r["var_V2_dev"]) if pd.notna(r["var_V2_dev"]) else float("nan")
                except Exception:
                    pass
    except Exception:
        pass

    # assemble
    parts.append("<ul>")
    parts.append(f"<li>Cycle count: {cycle_count}</li>")
    try:
        ch = std_charge_val
        di = std_dis_val
        ch_s = (f"{ch:.4f} V" if np.isfinite(ch) else "--")
        di_s = (f"{di:.4f} V" if np.isfinite(di) else "--")
        parts.append(f"<li>Consistency STD (full-charge / empty): {ch_s} / {di_s}</li>")
    except Exception:
        parts.append("<li>Consistency STD (full-charge / empty): -- / --</li>")
    parts.append(f"<li>Max voltage: {(vmax_val if np.isfinite(vmax_val) else float('nan')):.4f} V ({_html.escape(str(vmax_cell))}, {_fmt_ts(vmax_ts)})</li>")
    parts.append(f"<li>Min voltage: {(vmin_val if np.isfinite(vmin_val) else float('nan')):.4f} V ({_html.escape(str(vmin_cell))}, {_fmt_ts(vmin_ts)})</li>")
    if np.isfinite(tmax_val) or np.isfinite(tmin_val):
        parts.append(f"<li>Max temperature: {(tmax_val if np.isfinite(tmax_val) else float('nan')):.2f} °C ({_html.escape(str(tmax_cell))}, {_fmt_ts(tmax_ts)})</li>")
        parts.append(f"<li>Min temperature: {(tmin_val if np.isfinite(tmin_val) else float('nan')):.2f} °C ({_html.escape(str(tmin_cell))}, {_fmt_ts(tmin_ts)})</li>")
    if np.isfinite(dT_max):
        parts.append(f"<li>Max ΔT: {dT_max:.2f} °C ({_fmt_ts(dT_ts)}; {_html.escape(dT_hi_cell)}={dT_hi:.2f}°C, {_html.escape(dT_lo_cell)}={dT_lo:.2f}°C)</li>")
    if np.isfinite(dV_max):
        parts.append(f"<li>Max ΔV: {dV_max:.4f} V ({_fmt_ts(dV_ts)}; {_html.escape(dV_hi_cell)}={dV_hi:.4f}V, {_html.escape(dV_lo_cell)}={dV_lo:.4f}V)</li>")
    parts.append("</ul>")

    ce_hot = compute_charge_end_max_voltage_temp_records(cells_res, aux_res, max_items=3)
    if ce_hot:
        parts.append("<h3>Charge-end Max-V Cell: T1/T2/T3</h3>")
        parts.append("<p class='note'>At each charge end, pick the highest-voltage cell; list its T1/T2/T3 temps, highlight the hottest probe, and show the current.</p>")
        rows = []
        for idx, rec in enumerate(ce_hot, start=1):
            ts_disp = _fmt_ts(rec.get("time"))
            cell = _html.escape(str(rec.get("cell", "")) or "--")
            v_val = rec.get("voltage"); v_str = f"{v_val:.4f}" if np.isfinite(v_val) else "--"
            sensor = _html.escape(rec.get("sensor") or "--")
            t_val = rec.get("temp"); t_str = f"{t_val:.2f}" if np.isfinite(t_val) else "--"
            t1 = rec.get("temp_T1"); t2 = rec.get("temp_T2"); t3 = rec.get("temp_T3")
            cur = rec.get("current")
            rows.append(
                f"<tr><td>#{idx}</td><td>{ts_disp}</td><td>{cell}</td><td>{v_str}</td>"
                f"<td>{sensor}</td><td>{t_str}</td>"
                f"<td>{'' if t1 is None or not np.isfinite(t1) else f'{t1:.2f}'}</td>"
                f"<td>{'' if t2 is None or not np.isfinite(t2) else f'{t2:.2f}'}</td>"
                f"<td>{'' if t3 is None or not np.isfinite(t3) else f'{t3:.2f}'}</td>"
                f"<td>{'' if cur is None or not np.isfinite(cur) else f'{cur:.2f}'}</td></tr>"
            )
        parts.append(
            "<table class='simple'><thead><tr>"
            "<th>#</th><th>Time</th><th>Max-V Cell</th><th>Voltage (V)</th>"
            "<th>Hottest Probe</th><th>Hottest Temp (°C)</th>"
            "<th>T1 (°C)</th><th>T2 (°C)</th><th>T3 (°C)</th><th>Current (A)</th>"
            "</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
        )

    # Segment-level outliers (by event windows, >=10min)
    try:
        if isinstance(cells_df, pd.DataFrame) and isinstance(events, pd.DataFrame) and tseries is not None and len(cells_df) and len(events):
            ch_segs = _pair_event_segments_indexed(tseries, events, "charge")
            di_segs = _pair_event_segments_indexed(tseries, events, "discharge")
            rows = []
            def _seg_metrics(i0: int, i1: int) -> Optional[pd.DataFrame]:
                if i1 <= i0 + 1:
                    return None
                try:
                    dur_s = float((pd.to_datetime(tseries.iloc[int(i1)]) - pd.to_datetime(tseries.iloc[int(i0)])).total_seconds())
                except Exception:
                    dur_s = float('nan')
                if not (np.isfinite(dur_s) and dur_s >= 600):
                    return None
                tsec = (pd.to_datetime(tseries).astype('int64')/1e9).to_numpy()[int(i0):int(i1)+1]
                data_seg = cells_df.iloc[int(i0):int(i1)+1]
                recs = []
                for c in data_seg.columns:
                    y = pd.to_numeric(data_seg[c], errors='coerce').replace([np.inf,-np.inf], np.nan).to_numpy(dtype=float)
                    if _lin_slope_std_vs_time is not None:
                        s, _ = _lin_slope_std_vs_time(y, tsec)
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
                    return None
                for col in ["slope_Vps","deltaV_V","var_V2"]:
                    med = pd.to_numeric(segdf[col], errors='coerce').median()
                    segdf[col+"_dev"] = (pd.to_numeric(segdf[col], errors='coerce') - med).abs()
                def _scale(v: pd.Series) -> float:
                    vv = pd.to_numeric(v, errors='coerce').replace([np.inf,-np.inf], np.nan).dropna()
                    s = float(np.nanmean(np.abs(vv))) if len(vv) else 1.0
                    return s if s > 1e-12 else 1.0
                segdf["z_score"] = segdf["slope_Vps_dev"]/_scale(segdf["slope_Vps_dev"]) + segdf["deltaV_V_dev"]/_scale(segdf["deltaV_V_dev"]) + segdf["var_V2_dev"]/_scale(segdf["var_V2_dev"])
                segdf["_dur_min"] = (dur_s/60.0)
                segdf["_start"] = pd.to_datetime(tseries.iloc[int(i0)])
                segdf["_end"] = pd.to_datetime(tseries.iloc[int(i1)])
                return segdf
            def _add_rows(tag: str, segs: List[Tuple[int,int]]):
                for i0, i1 in segs:
                    segdf = _seg_metrics(i0, i1)
                    if segdf is None or len(segdf) == 0:
                        continue
                    def _top(col: str):
                        try:
                            r = segdf.sort_values(col, ascending=False).iloc[0]
                            return str(r['cell']), float(r[col])
                        except Exception:
                            return "", float('nan')
                    c_z, v_z = _top('z_score')
                    c_s, v_s = _top('slope_Vps_dev')
                    c_d, v_d = _top('deltaV_V_dev')
                    c_v, v_v = _top('var_V2_dev')
                    rows.append({
                        'Type': tag,
                        'Start': str(segdf['_start'].iloc[0]),
                        'End': str(segdf['_end'].iloc[0]),
                        'Duration(min)': round(float(segdf['_dur_min'].iloc[0]), 2),
                        'z_score Top1': f"{c_z} / {v_z:.3f}",
                        'slope_dev Top1': f"{c_s} / {v_s:.6f}",
                        'deltaV_dev Top1': f"{c_d} / {v_d:.6f}",
                        'var_dev Top1': f"{c_v} / {v_v:.6f}",
                    })
            _add_rows('Charge', ch_segs)
            _add_rows('Discharge', di_segs)
            if rows:
                df_show = pd.DataFrame(rows, columns=['Type','Start','End','Duration(min)','z_score Top1','slope_dev Top1','deltaV_dev Top1','var_dev Top1'])
                parts.append("<h3>Segment Outliers (event windows, ≥10min)</h3>")
                parts.append(df_show.to_html(index=False, border=0))
            else:
                parts.append("<h3>Segment Outliers (event windows, ≥10min)</h3><p><em>No segment meeting the duration constraint.</em></p>")
    except Exception:
        pass

    if faults_tbl_html:
        parts.append("<h3>Faults (Level ≥ 3)</h3>")
        parts.append(faults_tbl_html)

    parts.append("<h3>Outlier Cells (whole run)</h3>")
    parts.append("<ul>")
    parts.append(f"<li>Composite z_score Top1: {_html.escape(str(z_top_cell))} ({z_top_val:.3f})</li>")
    parts.append(f"<li>slope_dev Top1: {_html.escape(str(s_top_cell))} ({s_top:.6f})</li>")
    parts.append(f"<li>deltaV_dev Top1: {_html.escape(str(d_top_cell))} ({d_top:.6f})</li>")
    parts.append(f"<li>var_dev Top1: {_html.escape(str(v_top_cell))} ({v_top:.6f})</li>")
    parts.append("</ul>")

    if not (np.isfinite(tmax_val) or np.isfinite(tmin_val) or np.isfinite(dT_max)):
        parts.append("<p class='note'>No temperature CSVs found. To include temperature stats, place Temp1/Temp2/Temp3 logs under the data directory.</p>")

    parts.append("</div>")
    return "".join(parts)
