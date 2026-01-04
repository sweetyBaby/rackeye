from __future__ import annotations

import base64
import io
import re
from collections import defaultdict
from typing import Dict, List, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler

from .cycles import compute_cycle_metrics
from .common import cell_color

try:  # leverage the rack layout helper from voltage_cluster when available
    import voltage_cluster as _vc  # type: ignore

    _draw_rack_layout = getattr(_vc, "draw_rack_layout", None)
except Exception:  # pragma: no cover
    _draw_rack_layout = None

DEFAULT_K = 4

_STYLE = """
#cluster-overview {
  margin-top: 20px;
}
#cluster-overview .cluster-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  justify-content: center;
}
#cluster-overview figure {
  flex: 1 1 320px;
  margin: 0;
  padding: 12px;
  border: 1px solid #e0e0e0;
  border-radius: 8px;
  background: #fafafa;
  box-shadow: 0 1px 2px rgba(0,0,0,0.06);
}
#cluster-overview img {
  width: 100%;
  border-radius: 4px;
  border: 1px solid #d9d9d9;
}
#cluster-overview figcaption {
  margin-top: 8px;
  font-size: 0.9rem;
  text-align: center;
  color: #555;
}
"""


def render_dataset_cluster_section(cells_res: Dict[str, object],
                                   aux_res: Optional[Dict[str, object]],
                                   seed: int = 42) -> Optional[Dict[str, List[str] | str]]:
    """Build a quick cluster overview using only the current dataset (no Summary.xlsx)."""
    data_df = cells_res.get("data")
    cells_df = cells_res.get("cells_df")
    if data_df is None or cells_df is None or "_Time" not in data_df:
        return None
    time_series = pd.to_datetime(data_df["_Time"], errors="coerce")
    if time_series.isna().all():
        return None
    try:
        cycle_df = _extract_cycles(cells_res, aux_res)
    except Exception as exc:
        print("[Cluster] failed to extract cycles:", exc)
        return None
    if cycle_df.empty:
        return None

    charge_map: Dict[int, List[float]] = defaultdict(list)
    charge_start_map: Dict[int, List[float]] = defaultdict(list)
    discharge_map: Dict[int, List[float]] = defaultdict(list)
    for _, row in cycle_df.iterrows():
        charge_vals = _sample_cells_at(time_series, cells_df, row.get("charge_end"))
        # 20s before charge_start
        cs_ts = row.get("charge_start")
        cs_target = None
        try:
            if pd.notna(cs_ts):
                cs_target = pd.to_datetime(cs_ts) - pd.Timedelta(seconds=20)
        except Exception:
            cs_target = None
        charge_start_vals = _sample_cells_at(time_series, cells_df, cs_target, mode="before")
        discharge_vals = _sample_cells_at(time_series, cells_df, row.get("discharge_end"))
        if charge_vals is not None:
            for col, val in charge_vals.items():
                cid = _parse_cell_id(col)
                if cid is not None and np.isfinite(val):
                    charge_map[cid].append(float(val))
        if charge_start_vals is not None:
            for col, val in charge_start_vals.items():
                cid = _parse_cell_id(col)
                if cid is not None and np.isfinite(val):
                    charge_start_map[cid].append(float(val))
        if discharge_vals is not None:
            for col, val in discharge_vals.items():
                cid = _parse_cell_id(col)
                if cid is not None and np.isfinite(val):
                    discharge_map[cid].append(float(val))

    feat_rows = []
    for cid in sorted(set(charge_map) | set(discharge_map)):
        ch_arr = np.array(charge_map.get(cid, []), dtype=float)
        di_arr = np.array(discharge_map.get(cid, []), dtype=float)
        ch_mean = float(np.nanmean(ch_arr)) if ch_arr.size else np.nan
        di_mean = float(np.nanmean(di_arr)) if di_arr.size else np.nan
        feat_rows.append({
            "cell": cid,
            "charge_mean": ch_mean,
            "discharge_mean": di_mean,
            "delta_mean": (ch_mean - di_mean) if np.isfinite(ch_mean) and np.isfinite(di_mean) else np.nan,
        })
    feat_df = pd.DataFrame(feat_rows)
    valid_df = feat_df.dropna(subset=["charge_mean", "discharge_mean"])
    if len(valid_df) < 2:
        return None

    feature_cols = ["discharge_mean", "charge_mean", "delta_mean"]
    valid_df["delta_mean"] = valid_df["charge_mean"] - valid_df["discharge_mean"]
    scaler = StandardScaler()
    try:
        Z = scaler.fit_transform(valid_df[feature_cols].to_numpy(dtype=float))
    except Exception:
        return None
    k_use = int(max(2, min(DEFAULT_K, len(valid_df))))
    try:
        km = KMeans(n_clusters=k_use, n_init=50, random_state=seed)
        labels = km.fit_predict(Z)
    except Exception as exc:
        print("[Cluster] KMeans failed:", exc)
        return None

    order = (
        valid_df.assign(_lbl=labels)
        .groupby("_lbl")["discharge_mean"]
        .mean()
        .sort_values()
        .index
    )
    rank_map = {int(lbl): idx for idx, lbl in enumerate(order)}
    valid_df["cluster"] = [rank_map[int(lbl)] for lbl in labels]

    start_end_uri = None
    if charge_start_map and discharge_map:
        start_rows = []
        for cid, vals in charge_start_map.items():
            v = np.array(vals, dtype=float)
            start_rows.append({"cell": cid, "start_pre_mean": float(np.nanmean(v)) if v.size else np.nan})
        end_rows = []
        for cid, vals in discharge_map.items():
            v = np.array(vals, dtype=float)
            end_rows.append({"cell": cid, "discharge_end_mean": float(np.nanmean(v)) if v.size else np.nan})
        start_df = pd.DataFrame(start_rows)
        end_df = pd.DataFrame(end_rows)
        if len(start_df) and len(end_df):
            merged = valid_df.merge(start_df, on="cell", how="left").merge(end_df, on="cell", how="left")
            merged = merged.dropna(subset=["start_pre_mean", "discharge_end_mean"])
            if len(merged):
                start_end_uri = _plot_scatter_start_end(merged)

    scatter_uri = _plot_scatter(valid_df)
    layout_uri = _plot_layout(valid_df)
    figures = []
    if scatter_uri:
        figures.append(("Discharge vs Charge endpoint scatter", scatter_uri))
    if start_end_uri:
        figures.append(("Pre-charge-start vs Discharge-end scatter", start_end_uri))
    if layout_uri:
        figures.append(("Rack layout (color = cluster)", layout_uri))
    if not figures:
        return None

    body = _render_body(figures, len(valid_df), len(valid_df["cluster"].unique()))
    return {"styles": [_STYLE], "body": body}


def _extract_cycles(cells_res: Dict[str, object],
                    aux_res: Optional[Dict[str, object]]) -> pd.DataFrame:
    try:
        metrics = compute_cycle_metrics(cells_res, aux_res)
        cycle_df = metrics.get("cycle_df")
        if isinstance(cycle_df, pd.DataFrame) and len(cycle_df):
            cols = ["cycle_id", "charge_start", "charge_end", "discharge_start", "discharge_end"]
            keep = [c for c in cols if c in cycle_df.columns]
            out = cycle_df[keep].copy()
            out["charge_end"] = pd.to_datetime(out["charge_end"], errors="coerce")
            out["discharge_end"] = pd.to_datetime(out["discharge_end"], errors="coerce")
            if "charge_start" in out.columns:
                out["charge_start"] = pd.to_datetime(out["charge_start"], errors="coerce")
            if "discharge_start" in out.columns:
                out["discharge_start"] = pd.to_datetime(out["discharge_start"], errors="coerce")
            out = out.dropna(subset=["charge_end", "discharge_end"])
            if len(out):
                return out.reset_index(drop=True)
    except Exception as exc:
        print("[Cluster] compute_cycle_metrics failed:", exc)
    events_df = cells_res.get("events")
    if isinstance(events_df, pd.DataFrame) and len(events_df):
        ev = events_df.copy()
        ev["time"] = pd.to_datetime(ev["time"], errors="coerce")
        charge_times = ev[ev["event_type"] == "charge_end"]["time"].dropna().sort_values().tolist()
        discharge_times = ev[ev["event_type"] == "discharge_end"]["time"].dropna().sort_values().tolist()
        pairs = []
        j = 0
        for ct in charge_times:
            while j < len(discharge_times) and discharge_times[j] <= ct:
                j += 1
            if j >= len(discharge_times):
                break
            pairs.append((ct, discharge_times[j]))
            j += 1
        if pairs:
            rows = [{
                "cycle_id": idx + 1,
                "charge_start": pd.NaT,
                "charge_end": c,
                "discharge_start": pd.NaT,
                "discharge_end": d
            } for idx, (c, d) in enumerate(pairs)]
            return pd.DataFrame(rows)
    data_df = cells_res.get("data")
    if data_df is None or "_Time" not in data_df:
        return pd.DataFrame()
    times = pd.to_datetime(data_df["_Time"], errors="coerce").dropna()
    if not len(times):
        return pd.DataFrame()
    mid = times.iloc[int(len(times) * 0.6)]
    end = times.iloc[-1]
    start = times.iloc[0]
    return pd.DataFrame([{
        "cycle_id": 1,
        "charge_start": start,
        "charge_end": mid,
        "discharge_start": pd.NaT,
        "discharge_end": end
    }])


def _sample_cells_at(times: pd.Series,
                     cells_df: pd.DataFrame,
                     target: Optional[pd.Timestamp],
                     mode: str = "nearest") -> Optional[pd.Series]:
    if target is None or pd.isna(target):
        return None
    try:
        arr = times.to_numpy(dtype="datetime64[ns]")
    except Exception:
        arr = times.values
    if arr is None or not len(arr):
        return None
    target_ns = np.datetime64(pd.to_datetime(target))
    try:
        if mode == "before":
            mask = arr <= target_ns
            if not np.any(mask):
                return None
            idx = int(np.max(np.where(mask)))
        elif mode == "after":
            mask = arr >= target_ns
            if not np.any(mask):
                return None
            idx = int(np.min(np.where(mask)))
        else:
            idx = int(np.argmin(np.abs(arr - target_ns)))
    except Exception:
        return None
    if idx < 0 or idx >= len(cells_df):
        return None
    return pd.to_numeric(cells_df.iloc[int(idx)], errors="coerce")


def _parse_cell_id(col: str) -> Optional[int]:
    match = re.search(r"(\d{1,4})", str(col))
    if not match:
        return None
    try:
        return int(match.group(1))
    except Exception:
        return None


def _plot_scatter(df: pd.DataFrame) -> Optional[str]:
    if df.empty:
        return None
    fig, ax = plt.subplots(figsize=(6.2, 5.2), dpi=140)
    for cluster in sorted(df["cluster"].unique()):
        sub = df[df["cluster"] == cluster]
        for _, row in sub.iterrows():
            color = cell_color(row["cell"])
            ax.scatter(row["discharge_mean"], row["charge_mean"], color=color, s=55, alpha=0.85)
            ax.text(row["discharge_mean"], row["charge_mean"], str(int(row["cell"])),
                    fontsize=7.5, ha="center", va="center", color="#222222", alpha=0.9)
        ax.scatter([], [], color="#000000", alpha=0, label=f"Cluster {cluster} (n={len(sub)})")
    ax.set_xlabel("Discharge end voltage (V)")
    ax.set_ylabel("Charge end voltage (V)")
    ax.set_title("Cell clustering by end-of-cycle voltages")
    ax.grid(True, linestyle="--", alpha=0.3)
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    return _fig_to_data_uri(fig)


def _plot_scatter_start_end(df: pd.DataFrame) -> Optional[str]:
    if df.empty:
        return None
    fig, ax = plt.subplots(figsize=(6.2, 5.2), dpi=140)
    for cluster in sorted(df["cluster"].unique()):
        sub = df[df["cluster"] == cluster]
        for _, row in sub.iterrows():
            color = cell_color(row["cell"])
            ax.scatter(row["start_pre_mean"], row["discharge_end_mean"], color=color, s=55, alpha=0.85)
            ax.text(row["start_pre_mean"], row["discharge_end_mean"], str(int(row["cell"])),
                    fontsize=7.5, ha="center", va="center", color="#222222", alpha=0.9)
        ax.scatter([], [], color="#000000", alpha=0, label=f"Cluster {cluster} (n={len(sub)})")
    ax.set_xlabel("Pre-charge-start voltage (V, 20s before)")
    ax.set_ylabel("Discharge end voltage (V)")
    ax.set_title("Pre-charge-start vs Discharge-end voltages")
    ax.grid(True, linestyle="--", alpha=0.3)
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    return _fig_to_data_uri(fig)


def _plot_layout(df: pd.DataFrame) -> Optional[str]:
    if _draw_rack_layout is None or df.empty:
        return None
    try:
        layout = df[["cell", "cluster"]].copy()
        layout["cell"] = layout["cell"].astype(int)
        layout["cluster"] = layout["cluster"].astype(int)
        return _draw_rack_layout(layout)
    except Exception as exc:
        print("[Cluster] layout rendering failed:", exc)
        return None


def _fig_to_data_uri(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return "data:image/png;base64," + base64.b64encode(buf.read()).decode("ascii")


def _render_body(figures: List[tuple[str, str]], cell_count: int, cluster_count: int) -> str:
    fig_html = "\n".join(
        f"<figure><img src=\"{uri}\" alt=\"{title}\" /><figcaption>{title}</figcaption></figure>"
        for title, uri in figures
    )
    return f"""
<section id="cluster-overview" class="card">
  <h2>Cluster Overview (current test)</h2>
  <p>Using this run's key voltages (pre-charge-start, charge start, discharge end), KMeans found {cluster_count} clusters across {cell_count} cells.</p>
  <div class="cluster-grid">
    {fig_html}
  </div>
</section>
""".strip()
