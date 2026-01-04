
# -*- coding: utf-8 -*-

# --------- Global tunable parameters (update here to affect the rest of the script) ---------
DEFAULT_K = 4                           # Default number of KMeans clusters
DEFAULT_STABLE_THRESHOLD = 0.5          # Stable-cluster voting ratio required for the final assignment
DEFAULT_ABNORMAL_THRESHOLD = 0.7        # Cluster-change ratio threshold to flag abnormal cycles
DEFAULT_ABNORMAL_MIN_CELLS = 5          # Minimum number of cells required when evaluating abnormal cycles
USE_RELATIVE_FEATURES = True            # Whether to use relative voltage/temperature features to improve robustness
APPLY_SEQUENCE_SMOOTH = True            # Whether to smooth the per-cycle cluster sequence
SEQUENCE_SMOOTH_WINDOW = 3              # Smoothing window for cluster sequences (odd value, >=3)
MIN_STABLE_RUN = 2                      # Runs shorter than this are replaced during smoothing
OUTLIER_MIN_CYCLES = 3                  # Minimum cycles required to evaluate a cell when scoring outlier impact
OUTLIER_Z_THRESHOLD = 2.5               # Z-score threshold to mark high deviation points
OUTLIER_STD_ABS_THRESHOLD = 0.002       # Absolute std drop (in volts) considered significant when a cell is removed (~2 mV)
OUTLIER_STD_REL_THRESHOLD = 0.20        # Relative std drop (%) considered significant when a cell is removed
OUTLIER_SLOPE_DELTA_THRESHOLD = 9e-5     # Minimum decrease in cluster std slope (V per cycle) to flag a cell as convergence-impacting
MAX_POTENTIAL_ABNORMAL_SUGGESTIONS = 3  # Maximum number of cells to keep in the convergence-improvement shortlist
SMALL_CLUSTER_MAX_SIZE = 3              # Clusters with size <= threshold are treated as small/anomalous
# ---------------------------------------------------------------------------

SUMMARY_COLUMN_ALIASES = {
    "cycle_complete": ["Cycle Complete?", "测试循环是否完整"],
    "test_time": ["Test Time", "测试时间"],
    "charge_end_voltage_1": ["Charge End Voltages #1", "充电结束电压#1"],
    "discharge_end_voltage_1": ["Discharge End Voltages #1", "放电结束电压#1"],
    "charge_end_temp_1": ["Charge End Temperature #1", "充电结束温度#1"],
    "discharge_end_temp_1": ["Discharge End Temperature #1", "放电结束温度#1"],
    "discharge_end_hsoc_1": ["Discharge End Hybrid SOC #1", "放电结束Hybrid SOC#1"],
    "discharge_end_hsoc_time_1": ["Discharge End Hybrid SOC Time #1", "放电结束Hybrid SOC时间#1"],
    "discharge_end_time_1": ["Discharge End Time #1", "放电结束时间#1"],
    "charge_end_hot_cell_1": ["Charge End Max-V Cell #1", "充电结束最高压电芯#1"],
    "charge_end_hot_voltage_1": ["Charge End Max-V Voltage #1", "充电结束最高压电压#1"],
    "charge_end_hot_temp_1": ["Charge End Max-V Temp #1 (°C)", "充电结束最高压温度#1"],
    "charge_end_hot_sensor_1": ["Charge End Max-V Sensor #1", "充电结束最高压温度探头#1"],
    "charge_end_hot_cell_2": ["Charge End Max-V Cell #2", "充电结束最高压电芯#2"],
    "charge_end_hot_voltage_2": ["Charge End Max-V Voltage #2", "充电结束最高压电压#2"],
    "charge_end_hot_temp_2": ["Charge End Max-V Temp #2 (°C)", "充电结束最高压温度#2"],
    "charge_end_hot_sensor_2": ["Charge End Max-V Sensor #2", "充电结束最高压温度探头#2"],
    "charge_end_time_1": ["Charge End Time #1", "充电结束时间#1"],
    "charge_end_current_1": ["Charge End Current #1", "充电结束电流#1"],
    "charge_end_current_2": ["Charge End Current #2", "充电结束电流#2"],
    "charge_end_temp_t1_1": ["Charge End Temp T1 #1 (°C)", "充电结束T1温度#1"],
    "charge_end_temp_t2_1": ["Charge End Temp T2 #1 (°C)", "充电结束T2温度#1"],
    "charge_end_temp_t3_1": ["Charge End Temp T3 #1 (°C)", "充电结束T3温度#1"],
    "charge_end_temp_t1_2": ["Charge End Temp T1 #2 (°C)", "充电结束T1温度#2"],
    "charge_end_temp_t2_2": ["Charge End Temp T2 #2 (°C)", "充电结束T2温度#2"],
    "charge_end_temp_t3_2": ["Charge End Temp T3 #2 (°C)", "充电结束T3温度#2"],
}

SUMMARY_METRIC_ALIASES = {
    "capacity_eff": ["Total Capacity Efficiency (%)", "总容量效率(%)"],
    "energy_eff": ["Total Energy Efficiency (%)", "总能量效率(%)"],
    "discharge_energy": ["Total Discharge Energy (kWh)", "总放电能量(kWh)"],
    "discharge_capacity": ["Total Discharge Capacity (Ah)", "总放电容量(Ah)"],
    "charge_capacity": ["Total Charge Capacity (Ah)", "总充电容量(Ah)", "Charge Capacity (Ah)"],
    "avg_temperature": ["Average Temperature (°C)", "Average Temperature (C)", "平均温度(°C)"],
    "max_delta_v": ["Max ΔV (V)", "最大压差ΔV(V)", "最大ΔV(V)", "Max dV (V)"],
    "delta_v_time": ["ΔV Time", "Delta V Time", "压差时间", "DeltaV Time"],
    "max_delta_t": ["Max ΔT (°C)", "最大温差(°C)", "最大ΔT(°C)", "Max dT (°C)"],
    "delta_t_time": ["ΔT Time", "Delta T Time", "温差时间", "DeltaT Time"],
    "ac_charge_kwh": ["AC Charge (kWh)", "AC充电(kWh)"],
    "ac_discharge_kwh": ["AC Discharge (kWh)", "AC放电(kWh)"],
    "system_ee_meter": ["System EE (Meter) (%)", "系统EE(表计)(%)"],
    "aux_charge_kwh": ["Aux Charge (kWh)", "辅助充(kWh)"],
    "aux_charge_avg_kw": ["Aux Charge Avg (kW)", "辅助充均功率(kW)"],
    "aux_discharge_kwh": ["Aux Discharge (kWh)", "辅助放(kWh)"],
    "aux_discharge_avg_kw": ["Aux Discharge Avg (kW)", "辅助放均功率(kW)"],
    "charge_duration_meter": ["Charge Duration (Meter)", "充电时长(表计)"],
    "discharge_duration_meter": ["Discharge Duration (Meter)", "放电时长(表计)"],
    "idle_gap_meter": ["Rest Duration (Meter)", "静置时长(表计)"],
    "system_loss_kwh": ["System Loss (kWh)", "系统损耗(kWh)"],
    "aux_pct_loss": ["Aux % of Loss", "辅助占损耗(%)"],
    "aux_total_kwh": ["Aux Total (kWh)", "辅助总电(kWh)"],
}

__doc__ = f"""
voltage_cluster_cn.py
=====================
Per-cycle clustering + stable cluster detection + temperature/structure correspondence checks + trend anomaly detection (English report)

Workflow overview:
1) Read Summary.xlsx (default paths: ./test report/Summary.xlsx or ./Summary.xlsx) and parse end-of-charge/discharge voltages alongside temperature JSON payloads.
2) Fit global KMeans centroids using the cross-cycle average features (sorted by discharge voltage from low to high).
3) Use the global centroids as anchors when clustering each cycle (default uses the same k) and, when enabled, rely on relative voltage/temperature offsets to increase robustness.
4) Aggregate cluster ranks for every cell across all cycles, apply majority voting, and require a stable ratio >= {DEFAULT_STABLE_THRESHOLD:.2f}; cells below the threshold are marked as cluster-unstable.
5) Based on the final clusters, evaluate the alignment with temperature (T2) and the three-column rack layout, assess intra-cluster convergence and trend anomalies, and generate an English HTML report plus CSV/PNG artifacts.

Dependencies: pandas numpy scikit-learn matplotlib scipy
Usage:
  python voltage_cluster_cn.py
Optional:
  python voltage_cluster_cn.py --summary "./test report/Summary.xlsx" --outdir "./test report" --k {DEFAULT_K} --stable-threshold {DEFAULT_STABLE_THRESHOLD} --abnormal-threshold {DEFAULT_ABNORMAL_THRESHOLD}
Arguments:
  --stable-threshold sets the required stable ratio for the final cluster assignment (default {DEFAULT_STABLE_THRESHOLD}, configurable)
  --abnormal-threshold defines the cluster-change ratio that marks a cycle as abnormal (default {DEFAULT_ABNORMAL_THRESHOLD}, configurable)
"""

import os, json, math, argparse, base64, io, datetime, re, numpy as np, pandas as pd, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib import font_manager
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler
from scipy import stats
from scipy.optimize import linear_sum_assignment
from typing import Optional, List, Dict, Tuple, Any
from collections import Counter

# ------------------ Utility helpers ------------------
def _cell_color(cell_id: int, palette_name: str = "tab20") -> str:
    """Deterministic color per cell id so the same cell keeps the same color across plots."""
    try:
        idx = int(cell_id) - 1
    except Exception:
        idx = hash(str(cell_id)) if cell_id is not None else 0
    cmap = plt.get_cmap(palette_name, 20)
    return cmap(idx % cmap.N)

def _ensure_dir(d: str):
    os.makedirs(d, exist_ok=True)

def _fig_to_data_uri(fig, dpi: int = 200) -> str:
    """Convert a Matplotlib figure to a base64 PNG data URI."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight")
    buf.seek(0)
    encoded = base64.b64encode(buf.read()).decode("ascii")
    plt.close(fig)
    return f"data:image/png;base64,{encoded}"

def _setup_chinese_font():
    """Configure Matplotlib to use a font that supports CJK characters so plots remain readable."""
    candidates = [
        "PingFang SC",
        "Microsoft YaHei",
        "Noto Sans CJK SC",
        "Songti SC",
        "SimHei",
        "WenQuanYi Zen Hei",
    ]
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in candidates:
        if name in available:
            matplotlib.rcParams["font.sans-serif"] = [name]
            break
    matplotlib.rcParams["axes.unicode_minus"] = False

_setup_chinese_font()

def _first_available_column(df: pd.DataFrame, aliases: List[str]) -> Optional[str]:
    for name in aliases:
        if name in df.columns:
            return name
    return None

def _safe_json_loads(x):
    if isinstance(x, dict): return x
    if not isinstance(x, str): return None
    s = x.strip()
    if not s: return None
    try: return json.loads(s)
    except Exception:
        s2 = s.replace("'", '"').replace("None","null").replace("nan","null").replace("NaN","null")
        try: return json.loads(s2)
        except Exception: return None

def _parse_voltage_map(s: str):
    d = _safe_json_loads(s); out = {}
    if not isinstance(d, dict): return out
    for k, v in d.items():
        try: kk = int(str(k).strip().lstrip("V").lstrip("v"))
        except Exception: continue
        try: vv = float(v)
        except Exception: continue
        out[kk] = vv
    return out

def _parse_temp_map(s: str):
    d = _safe_json_loads(s); out = {}
    if not isinstance(d, dict): return out
    for k, v in d.items():
        try: vv = float(v)
        except Exception: continue
        out[str(k)] = vv
    return out

def _parse_hybrid_soc_map(s: str):
    d = _safe_json_loads(s); out = {}
    if not isinstance(d, dict): return out
    for k, v in d.items():
        try: kk = int(str(k).strip().lstrip("V").lstrip("v"))
        except Exception: continue
        try: vv = float(v)
        except Exception: continue
        out[kk] = vv
    return out

def _summary_value(row: pd.Series, candidates: List[str]) -> Optional[object]:
    for name in candidates:
        if not name:
            continue
        if name in row.index:
            val = row.get(name)
            if isinstance(val, str) and not val.strip():
                continue
            if pd.isna(val):
                continue
            return val
    return None

def _nan(x):
    try:
        xx = float(x)
        if math.isfinite(xx): return xx
        return np.nan
    except Exception:
        return np.nan

def _safe_nanmean(values) -> float:
    """Mean without RuntimeWarning when all values are NaN/empty."""
    try:
        arr = np.asarray(pd.to_numeric(values, errors="coerce"), dtype=float)
        arr = arr[np.isfinite(arr)]
        if arr.size == 0:
            return float("nan")
        return float(arr.mean())
    except Exception:
        return float("nan")

def _safe_nanstd(values) -> float:
    """Std without warnings when data are empty/all-NaN."""
    try:
        arr = np.asarray(pd.to_numeric(values, errors="coerce"), dtype=float)
        arr = arr[np.isfinite(arr)]
        if arr.size == 0:
            return float("nan")
        return float(arr.std())
    except Exception:
        return float("nan")

def _slope_xy(x, y):
    x = np.asarray(x, dtype=float); y = np.asarray(y, dtype=float)
    m = np.isfinite(x) & np.isfinite(y)
    if m.sum() < 2: return np.nan
    xm, ym = x[m].mean(), y[m].mean()
    den = np.sum((x[m]-xm)**2)
    if den <= 0: return np.nan
    return float(np.sum((x[m]-xm)*(y[m]-ym))/den)

def _nanquantile(arr, q: float):
    if arr is None:
        return np.nan
    series = pd.Series(arr, dtype=float).replace([np.inf, -np.inf], np.nan).dropna()
    if series.empty:
        return np.nan
    try:
        return float(np.nanquantile(series.to_numpy(dtype=float), q))
    except Exception:
        return np.nan

def _format_time_label(val):
    if val is None:
        return None
    if isinstance(val, pd.Timestamp):
        if pd.isna(val):
            return None
        return val.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, (datetime.datetime, datetime.date)):
        return pd.Timestamp(val).strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, (int, float)):
        if not math.isfinite(val):
            return None
        return str(val)
    s = str(val).strip()
    if not s or s.lower() in {"nan", "nat"}:
        return None
    parsed = pd.to_datetime(s, errors="coerce")
    if pd.notna(parsed):
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    return s

def _smooth_cluster_sequence(labels: List[int], window: int = SEQUENCE_SMOOTH_WINDOW, min_run: int = MIN_STABLE_RUN) -> List[int]:
    if not labels:
        return labels
    arr = list(labels)

    if APPLY_SEQUENCE_SMOOTH and window >= 3 and len(arr) >= 3:
        half = window // 2
        smoothed = arr.copy()
        for i in range(len(arr)):
            start = max(0, i - half)
            end = min(len(arr), i + half + 1)
            window_vals = arr[start:end]
            cnt = Counter(window_vals)
            smoothed[i] = cnt.most_common(1)[0][0]
        arr = smoothed

    if APPLY_SEQUENCE_SMOOTH and min_run >= 1 and len(arr) >= 2:
        smoothed = arr.copy()
        i = 0
        while i < len(arr):
            j = i
            while j < len(arr) and arr[j] == arr[i]:
                j += 1
            run_len = j - i
            if run_len < min_run:
                prev_val = arr[i - 1] if i > 0 else None
                next_val = arr[j] if j < len(arr) else None
                replacement = None
                if prev_val is not None and next_val is not None:
                    if prev_val == next_val:
                        replacement = prev_val
                elif prev_val is not None:
                    replacement = prev_val
                elif next_val is not None:
                    replacement = next_val
                if replacement is not None:
                    for k in range(i, j):
                        smoothed[k] = replacement
                        arr[k] = replacement
            i = j
        arr = smoothed

    return arr

def compute_stability_metrics(stability_df: pd.DataFrame, majority_threshold: float = DEFAULT_STABLE_THRESHOLD) -> Dict[str, float]:
    """
    Summarise the cluster stability indicators and return a headline score with supporting stats.
    overall_stability_score defaults to the mean stable_ratio across all cells.
    """
    if stability_df.empty:
        return {
            "overall_stability_score": float("nan"),
            "mean_stable_ratio": float("nan"),
            "median_stable_ratio": float("nan"),
            "fraction_completely_stable": float("nan"),
            "mean_switch_count": float("nan"),
            "total_cells": 0,
            "stable_majority_count": 0,
            "stable_majority_fraction": float("nan"),
            "majority_threshold": majority_threshold,
        }
    mean_ratio = float(stability_df["stable_ratio"].mean())
    median_ratio = float(stability_df["stable_ratio"].median())
    total_cells = int(len(stability_df))
    completely_stable = int((stability_df["unique_clusters"] == 1).sum())
    fraction_stable = float(completely_stable / total_cells)
    mean_switch = float(stability_df["switch_count"].mean())
    if "is_stable_majority" in stability_df.columns:
        stable_majority_count = int((stability_df["is_stable_majority"].astype(int) == 1).sum())
    else:
        stable_majority_count = int((stability_df["stable_ratio"] >= majority_threshold).sum())
    stable_majority_fraction = float(stable_majority_count / total_cells)
    return {
        "overall_stability_score": mean_ratio,
        "mean_stable_ratio": mean_ratio,
        "median_stable_ratio": median_ratio,
        "fraction_completely_stable": fraction_stable,
        "mean_switch_count": mean_switch,
        "total_cells": total_cells,
        "stable_majority_count": stable_majority_count,
        "stable_majority_fraction": stable_majority_fraction,
        "majority_threshold": majority_threshold,
    }

def flag_small_clusters(stability_df: pd.DataFrame, max_size: int = SMALL_CLUSTER_MAX_SIZE):
    """
    Mark clusters whose size <= max_size as small/anomalous.
    Returns the augmented dataframe and a summary dictionary.
    """
    info = {"clusters": [], "cells": [], "threshold": int(max_size)}
    if stability_df is None:
        return stability_df, info
    df = stability_df.copy()
    df["is_small_cluster"] = 0
    if df.empty or "final_cluster" not in df.columns:
        return df, info
    counts = (
        df.loc[df["final_cluster"] >= 0, "final_cluster"]
        .value_counts()
        .sort_index()
    )
    if counts.empty:
        return df, info
    small_clusters = counts[counts <= max_size]
    if not small_clusters.empty:
        small_ids = small_clusters.index.tolist()
        df.loc[df["final_cluster"].isin(small_ids), "is_small_cluster"] = 1
        info["clusters"] = [{"cluster": int(cl), "size": int(small_clusters.loc[cl])} for cl in small_ids]
        try:
            info["cells"] = sorted(df.loc[df["is_small_cluster"] == 1, "cell"].astype(int).unique().tolist())
        except Exception:
            info["cells"] = []
    return df, info

def prepare_global_kmeans(feat: pd.DataFrame, k: int, seed: int = 42, include_temp: bool = True):
    """
    Fit a global KMeans model using cross-cycle average features to obtain stable initial centroids.
    Returns (scaler, centers_z_sorted, centers_orig_sorted)
    """
    base_cols = ["discharge_raw_mean", "charge_raw_mean"]
    extra_cols = []
    if USE_RELATIVE_FEATURES:
        extra_cols.extend([
            "discharge_rel_mean",
            "charge_rel_mean",
        ])
    if include_temp:
        extra_cols.append("T2_rel_mean")
    extra_cols.append("delta_raw_mean")
    if include_temp:
        extra_cols.append("T2_avg_mean")
    cols = [c for c in base_cols + extra_cols if c in feat.columns]
    if not cols:
        return None, None, None, []
    X = feat[cols].replace([np.inf, -np.inf], np.nan)
    if X.isnull().all(axis=None):
        return None, None, None, []
    X_filled = X.fillna(X.median())
    scaler = StandardScaler()
    Z = scaler.fit_transform(X_filled.to_numpy(dtype=float))
    n_samples = len(X_filled)
    k_use = int(min(max(1, n_samples), k))
    if k_use < 1:
        return None, None, None, []
    km = KMeans(n_clusters=k_use, n_init=50, random_state=seed)
    labels = km.fit_predict(Z)
    centers_z = km.cluster_centers_
    centers_orig = scaler.inverse_transform(centers_z)
    order = np.argsort(centers_orig[:, 0])  # Sort by discharge mean for consistent ordering
    centers_z_sorted = centers_z[order]
    centers_orig_sorted = centers_orig[order]
    return scaler, centers_z_sorted, centers_orig_sorted, cols

def detect_abnormal_cycles(per_cycle_df: pd.DataFrame, threshold: float = DEFAULT_ABNORMAL_THRESHOLD, min_cells: int = DEFAULT_ABNORMAL_MIN_CELLS):
    """
    Identify abnormal cycles by measuring the fraction of cluster label changes between consecutive cycles.
    Returns (abnormal_cycle_list, change_stats_df)
    """
    if per_cycle_df.empty:
        return [], pd.DataFrame(columns=["cycle_idx","change_fraction","used_cells"])
    pivot = per_cycle_df.pivot_table(index="cell", columns="cycle_idx", values="cluster_rank", aggfunc="first")
    cycle_ids = sorted(pivot.columns.dropna())
    records = []
    abnormal = []
    prev_series = None
    prev_cycle = None
    for cycle in cycle_ids:
        series = pivot[cycle]
        change_frac = np.nan
        used_cells = 0
        if prev_series is not None:
            mask = series.notna() & prev_series.notna()
            used_cells = int(mask.sum())
            if used_cells >= max(1, min_cells):
                change_frac = float((series[mask] != prev_series[mask]).mean())
                if change_frac >= threshold:
                    abnormal.append(int(cycle))
        records.append({
            "cycle_idx": int(cycle),
            "change_fraction": change_frac,
            "used_cells": used_cells,
        })
        prev_series = series
        prev_cycle = cycle
    stats_df = pd.DataFrame(records)
    return sorted(abnormal), stats_df

def run_per_cycle_clustering(
    cyc: pd.DataFrame,
    k: int,
    seed: int = 42,
    outdir: str = ".",
    max_plot_cycles: int = 6,
    include_temp: bool = True,
    global_scaler: Optional[StandardScaler] = None,
    global_centers_z: Optional[np.ndarray] = None,
    feature_cols_global: Optional[List[str]] = None,
):
    """
    Cluster every test cycle independently using KMeans on discharge/charge end voltages.
    When global scaler/centroids are provided, reuse them to stabilise cross-cycle alignment.
    Cluster labels are sorted by discharge mean to preserve comparability.
    Returns: per_cycle_df, summary_df, plot_paths
    """
    records = []
    cycle_summaries = []
    plot_artifacts = []
    colors = ['#d73027','#4575b4','#91bfdb','#fc8d59','#fee090','#abd9e9','#8073ac','#8c510a','#01665e','#fdae61']

    feature_map = {
        "discharge_rel_mean": ["discharge_rel", "discharge_V_raw"],
        "charge_rel_mean": ["charge_rel", "charge_V_raw"],
        "discharge_raw_mean": ["discharge_V_raw"],
        "charge_raw_mean": ["charge_V_raw"],
        "delta_raw_mean": ["deltaV_raw"],
    }
    if include_temp:
        feature_map.update({
            "T2_rel_mean": ["T2_cell_rel", "T2_avg_rel", "T2_cell", "T2_avg"],
            "T2_avg_mean": ["T2_cell", "T2_avg"],
        })

    for cycle_idx, g in cyc.groupby("cycle_idx"):
        g_cycle = g.copy()

        mapped_cols = []
        use_global_mapping = False
        if USE_RELATIVE_FEATURES and global_scaler is not None and global_centers_z is not None and feature_cols_global:
            temp_cols = []
            mapping_ok = True
            for col in feature_cols_global:
                candidates = feature_map.get(col, [])
                target = next((cand for cand in candidates if cand in g_cycle.columns), None)
                if target is None:
                    mapping_ok = False
                    break
                temp_cols.append(target)
            if mapping_ok:
                mapped_cols = temp_cols
                use_global_mapping = True

        if not mapped_cols:
            if USE_RELATIVE_FEATURES and {"discharge_rel","charge_rel"}.issubset(g_cycle.columns):
                mapped_cols = ["discharge_rel", "charge_rel"]
                if include_temp and "T2_cell_rel" in g_cycle.columns:
                    mapped_cols.append("T2_cell_rel")
            else:
                mapped_cols = ["discharge_V_raw", "charge_V_raw"]
                if include_temp and "T2_cell" in g_cycle.columns:
                    mapped_cols.append("T2_cell")
            use_global_mapping = False

        cols_needed = ["cell"] + mapped_cols
        df_feat = g_cycle[cols_needed].replace([np.inf, -np.inf], np.nan).dropna(subset=mapped_cols)
        if df_feat.empty or len(df_feat) < max(2, k):
            cycle_summaries.append({
                "cycle_idx": int(cycle_idx),
                "usable_cells": int(len(df_feat)),
                "status": "skipped (insufficient data)"
            })
            continue

        X = df_feat[mapped_cols].to_numpy(dtype=float)

        use_global_scaler = use_global_mapping
        if use_global_scaler:
            try:
                Z = global_scaler.transform(X)
            except Exception:
                use_global_scaler = False
        if not use_global_scaler:
            scaler_local = StandardScaler()
            try:
                Z = scaler_local.fit_transform(X)
            except Exception:
                cycle_summaries.append({
                    "cycle_idx": int(cycle_idx),
                    "usable_cells": int(len(df_feat)),
                    "status": "failed_scaler"
                })
                continue

        try:
            if use_global_scaler and global_centers_z is not None:
                km = KMeans(
                    n_clusters=int(k),
                    init=global_centers_z,
                    n_init=1,
                    random_state=seed,
                )
            else:
                km = KMeans(n_clusters=int(k), n_init=50, random_state=seed)
            labels = km.fit_predict(Z)
        except Exception:
            cycle_summaries.append({
                "cycle_idx": int(cycle_idx),
                "usable_cells": int(len(df_feat)),
                "status": "failed_kmeans"
            })
            continue

        output_cols = [
            "cell",
            "discharge_V_raw",
            "charge_V_raw",
            "deltaV_raw",
            "T2_cell",
            "T2_avg",
            "discharge_rel",
            "charge_rel",
            "T2_cell_rel",
            "T2_avg_rel",
        ]
        available_cols = [c for c in output_cols if c in g_cycle.columns]
        df_out = g_cycle.loc[df_feat.index, available_cols].copy()
        df_out["cluster_raw"] = labels

        rank_map = None
        if use_global_scaler and global_centers_z is not None:
            centers_cycle = km.cluster_centers_
            if centers_cycle.shape[0] == global_centers_z.shape[0]:
                try:
                    dist_mat = np.linalg.norm(
                        centers_cycle[:, None, :] - global_centers_z[None, :, :],
                        axis=2,
                    )
                    row_ind, col_ind = linear_sum_assignment(dist_mat)
                    rank_map = {int(row): int(col) for row, col in zip(row_ind, col_ind)}
                except Exception:
                    rank_map = None

        if rank_map is None:
            order = (
                df_out.groupby("cluster_raw")["discharge_V_raw"]
                .mean()
                .sort_values()
                .index
                .tolist()
            ) if "discharge_V_raw" in df_out.columns else sorted(set(labels))
            rank_map = {orig: idx for idx, orig in enumerate(order)}

        df_out["cluster_rank"] = df_out["cluster_raw"].map(rank_map).astype(int)
        df_out["cycle_idx"] = int(cycle_idx)
        records.extend(df_out.to_dict(orient="records"))

        cnts = df_out["cluster_rank"].value_counts().sort_index()
        for rank, cnt in cnts.items():
            summary = {
                "cycle_idx": int(cycle_idx),
                "cluster_rank": int(rank),
                "cell_count": int(cnt),
                "status": "ok",
            }
            if "discharge_V_raw" in df_out.columns:
                summary["discharge_mean"] = float(df_out[df_out["cluster_rank"]==rank]["discharge_V_raw"].mean())
            if "charge_V_raw" in df_out.columns:
                summary["charge_mean"] = float(df_out[df_out["cluster_rank"]==rank]["charge_V_raw"].mean())
            if "discharge_rel" in df_out.columns:
                summary["discharge_rel_mean"] = float(df_out[df_out["cluster_rank"]==rank]["discharge_rel"].mean())
            if "charge_rel" in df_out.columns:
                summary["charge_rel_mean"] = float(df_out[df_out["cluster_rank"]==rank]["charge_rel"].mean())
            if "T2_cell_rel" in df_out.columns:
                summary["T2_rel_mean"] = float(df_out[df_out["cluster_rank"]==rank]["T2_cell_rel"].mean())
            cycle_summaries.append(summary)

        if len(plot_artifacts) < max_plot_cycles:
            fig, ax = plt.subplots(figsize=(6,5))
            for rank in sorted(df_out["cluster_rank"].unique()):
                sub = df_out[df_out["cluster_rank"]==rank]
                color = colors[rank % len(colors)]
                ax.scatter(
                    sub["discharge_V_raw"],
                    sub["charge_V_raw"],
                    s=60,
                    color=color,
                    alpha=0.75,
                    label=f"Cluster {rank} (n={len(sub)})"
                    )
                for _, row in sub.iterrows():
                    ax.annotate(
                        str(int(row["cell"])),
                        (row["discharge_V_raw"], row["charge_V_raw"]),
                        textcoords="offset points",
                        xytext=(6,6),
                        fontsize=8
                    )
            ax.set_xlabel("Discharge cutoff voltage")
            ax.set_ylabel("Charge cutoff voltage")
            ax.set_title(f"Cycle {int(cycle_idx)} clustering (k={k})")
            ax.legend(loc="best", fontsize=8)
            ax.grid(True, linestyle="--", alpha=0.4)
            fig.tight_layout()
            plot_artifacts.append({
                "cycle_idx": int(cycle_idx),
                "title": f"Cycle {int(cycle_idx)} clustering (k={k})",
                "data_uri": _fig_to_data_uri(fig),
            })

    per_cycle_df = pd.DataFrame(records)
    summary_df = pd.DataFrame(cycle_summaries)
    if not per_cycle_df.empty:
        per_cycle_df = per_cycle_df.sort_values(["cycle_idx","cell"]).reset_index(drop=True)
    return per_cycle_df, summary_df, plot_artifacts

def derive_stable_clusters(per_cycle_df: pd.DataFrame, majority_threshold: float = DEFAULT_STABLE_THRESHOLD) -> pd.DataFrame:
    """
    Aggregate cluster ranks across cycles to derive a stable cluster per cell (majority vote) and stability metrics.
    """
    rows = []
    if per_cycle_df.empty:
        return pd.DataFrame(columns=[
            "cell","stable_cluster","n_cycles_observed","unique_clusters",
            "stable_ratio","switch_count","switch_count_raw","cluster_sequence",
            "cluster_sequence_smoothed","first_cycle_cluster","last_cycle_cluster",
            "majority_threshold","is_stable_majority","final_cluster"
        ])
    for cell, g in per_cycle_df.sort_values("cycle_idx").groupby("cell"):
        labels_raw = g["cluster_rank"].tolist()
        labels_smooth = _smooth_cluster_sequence(labels_raw, SEQUENCE_SMOOTH_WINDOW, MIN_STABLE_RUN) if APPLY_SEQUENCE_SMOOTH else labels_raw[:]
        counts = pd.Series(labels_smooth).value_counts()
        stable_cluster = int(counts.idxmax())
        stable_ratio = float(counts.max()/len(labels_smooth))
        unique_clusters = int(counts.size)
        switch_raw = int(sum(1 for i in range(1,len(labels_raw)) if labels_raw[i]!=labels_raw[i-1]))
        switches = int(sum(1 for i in range(1,len(labels_smooth)) if labels_smooth[i]!=labels_smooth[i-1]))
        is_majority = bool(stable_ratio >= majority_threshold)
        final_cluster = int(stable_cluster) if is_majority else -1
        n_obs = len(labels_raw)
        rows.append({
            "cell": int(cell),
            "stable_cluster": stable_cluster,
            "n_cycles_observed": int(n_obs),
            "unique_clusters": unique_clusters,
            "stable_ratio": stable_ratio,
            "switch_count": switches,
            "switch_count_raw": switch_raw,
            "cluster_sequence": ",".join(str(x) for x in labels_raw),
            "cluster_sequence_smoothed": ",".join(str(x) for x in labels_smooth),
            "first_cycle_cluster": int(labels_smooth[0]),
            "last_cycle_cluster": int(labels_smooth[-1]),
            "majority_threshold": float(majority_threshold),
            "is_stable_majority": int(is_majority),
            "final_cluster": int(final_cluster),
        })
    return pd.DataFrame(rows).sort_values("cell").reset_index(drop=True)

# ------------------ Load data and build the long-format table ------------------
def build_cycle_cell_table(summary_path: str) -> Tuple[pd.DataFrame, pd.DataFrame]:
    xls = pd.ExcelFile(summary_path)
    df = pd.read_excel(xls, sheet_name=xls.sheet_names[0])
    cycle_col = _first_available_column(df, SUMMARY_COLUMN_ALIASES["cycle_complete"])
    if cycle_col is None:
        raise KeyError("Summary.xlsx is missing 'Cycle Complete?' (or equivalent) column.")
    completeness = df[cycle_col].astype(str).str.strip().str.lower()
    truthy = {"yes", "y", "true", "1", "是", "ok"}
    ok_mask = completeness.isin(truthy) | completeness.str.startswith("yes")
    ok = df[ok_mask].copy()

    rows = []
    meta_rows = []
    for i, r in ok.reset_index(drop=True).iterrows():
        t = _summary_value(r, SUMMARY_COLUMN_ALIASES["test_time"])
        tt = pd.to_datetime(t, errors='coerce')

        ch1 = _summary_value(r, SUMMARY_COLUMN_ALIASES["charge_end_voltage_1"])
        di1 = _summary_value(r, SUMMARY_COLUMN_ALIASES["discharge_end_voltage_1"])
        ct1 = _summary_value(r, SUMMARY_COLUMN_ALIASES["charge_end_temp_1"])
        dt1 = _summary_value(r, SUMMARY_COLUMN_ALIASES["discharge_end_temp_1"])
        hsoc1 = _summary_value(r, SUMMARY_COLUMN_ALIASES["discharge_end_hsoc_1"])
        hsoc_time = _summary_value(r, SUMMARY_COLUMN_ALIASES["discharge_end_hsoc_time_1"])
        discharge_end_time_raw = _summary_value(r, SUMMARY_COLUMN_ALIASES["discharge_end_time_1"])
        charge_end_time_raw = _summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_time_1", []))

        hot_cell = _summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_hot_cell_1", []))
        hot_voltage = _nan(_summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_hot_voltage_1", [])))
        hot_temp = _nan(_summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_hot_temp_1", [])))
        hot_sensor = _summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_hot_sensor_1", []))
        hot_temp_cell = _summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_max_temp_cell_1", []))
        hot_temp_val = _nan(_summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_max_temp_1", [])))
        hot_current = _nan(_summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_current_1", [])))
        hot_t1 = _nan(_summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_temp_t1_1", [])))
        hot_t2 = _nan(_summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_temp_t2_1", [])))
        hot_t3 = _nan(_summary_value(r, SUMMARY_COLUMN_ALIASES.get("charge_end_temp_t3_1", [])))

        ch_map = _parse_voltage_map(ch1)
        di_map = _parse_voltage_map(di1)
        hsoc_map = _parse_hybrid_soc_map(hsoc1)
        temp_charge = _parse_temp_map(ct1)
        temp_dis    = _parse_temp_map(dt1)
        temp_use = temp_dis if temp_dis else temp_charge

        if temp_use:
            vals = [v for v in temp_use.values() if isinstance(v,(int,float)) and math.isfinite(v)]
            T2_avg = float(np.nanmean(vals)) if vals else np.nan
        else:
            T2_avg = np.nan

        if (not math.isfinite(hot_temp)) or (not hot_sensor):
            try:
                src = temp_use if temp_use else {}
                if src:
                    best_key, best_val = None, float("nan")
                    for k, v in src.items():
                        try:
                            vv = float(v)
                        except Exception:
                            continue
                        if not math.isfinite(vv):
                            continue
                        if (not np.isfinite(best_val)) or vv > best_val:
                            best_val = vv; best_key = k
                    if best_key is not None and np.isfinite(best_val):
                        hot_temp = best_val if not np.isfinite(hot_temp) else hot_temp
                        if not hot_sensor:
                            hot_sensor = best_key
            except Exception:
                pass

        avg_temp_summary = _nan(_summary_value(r, SUMMARY_METRIC_ALIASES["avg_temperature"]))
        if not np.isfinite(avg_temp_summary):
            avg_temp_summary = _nan(T2_avg)

        charge_avg_vals: List[float] = []
        charge_end_avg_vals: List[float] = []
        for col_name, val in r.items():
            name = str(col_name)
            if re.match(r"(Charge Avg Temperature #\d+)|(充电平均温度#\d+)", name):
                v = _nan(val)
                if np.isfinite(v):
                    charge_avg_vals.append(float(v))
            if re.match(r"(Charge End Avg Temperature #\d+)|(充电结束平均温度#\d+)", name):
                v = _nan(val)
                if np.isfinite(v):
                    charge_end_avg_vals.append(float(v))
        charge_avg_temp_mean = float(np.nanmean(charge_avg_vals)) if charge_avg_vals else np.nan
        charge_end_avg_temp_mean = float(np.nanmean(charge_end_avg_vals)) if charge_end_avg_vals else np.nan

        meta_rows.append({
            "cycle_idx": int(i),
            "test_time": tt,
            "capacity_eff": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES["capacity_eff"])),
            "energy_eff": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES["energy_eff"])),
            "discharge_energy_kwh": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES["discharge_energy"])),
            "discharge_capacity_ah": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES["discharge_capacity"])),
            "charge_capacity_ah": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("charge_capacity", []))),
            "avg_temperature": avg_temp_summary,
            "charge_avg_temp_mean": charge_avg_temp_mean,
            "charge_end_avg_temp_mean": charge_end_avg_temp_mean,
            "ac_charge_kwh": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("ac_charge_kwh", []))),
            "ac_discharge_kwh": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("ac_discharge_kwh", []))),
            "system_ee_meter": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("system_ee_meter", []))),
            "aux_charge_kwh": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("aux_charge_kwh", []))),
            "aux_charge_avg_kw": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("aux_charge_avg_kw", []))),
            "aux_discharge_kwh": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("aux_discharge_kwh", []))),
            "aux_discharge_avg_kw": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("aux_discharge_avg_kw", []))),
            "charge_duration_meter": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("charge_duration_meter", []))),
            "discharge_duration_meter": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("discharge_duration_meter", []))),
            "idle_gap_meter": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("idle_gap_meter", []))),
            "system_loss_kwh": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("system_loss_kwh", []))),
            "aux_pct_loss": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("aux_pct_loss", []))),
            "aux_total_kwh": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES.get("aux_total_kwh", []))),
            "max_delta_v": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES["max_delta_v"])),
            "max_delta_t": _nan(_summary_value(r, SUMMARY_METRIC_ALIASES["max_delta_t"])),
            "max_delta_v_time": _format_time_label(_summary_value(r, SUMMARY_METRIC_ALIASES["delta_v_time"])),
            "max_delta_t_time": _format_time_label(_summary_value(r, SUMMARY_METRIC_ALIASES["delta_t_time"])),
            "discharge_end_time": pd.to_datetime(discharge_end_time_raw if discharge_end_time_raw is not None else hsoc_time, errors="coerce"),
            "charge_end_time": pd.to_datetime(charge_end_time_raw, errors="coerce"),
            "charge_end_hot_cell": hot_cell if hot_cell is not None else "",
            "charge_end_hot_voltage": hot_voltage,
            "charge_end_hot_temp": hot_temp,
            "charge_end_hot_sensor": hot_sensor if hot_sensor is not None else "",
            "charge_end_max_temp_cell": hot_temp_cell if hot_temp_cell is not None else "",
            "charge_end_max_temp": hot_temp_val,
            "charge_end_current": hot_current,
            "charge_end_temp_t1": hot_t1,
            "charge_end_temp_t2": hot_t2,
            "charge_end_temp_t3": hot_t3,
        })

        cells = set(list(ch_map.keys()) + list(di_map.keys()) + list(hsoc_map.keys()))
        for c in sorted(cells):
            cv = ch_map.get(c, np.nan); dv = di_map.get(c, np.nan)
            dV = cv - dv if (math.isfinite(cv) and math.isfinite(dv)) else np.nan
            key_candidates = [f"Temp2_T{int(c)}", f"Temp_T{int(c)}", f"T{int(c)}"] if temp_use else []
            t_cell_val = None
            for key in key_candidates:
                if key in temp_use:
                    try:
                        t_cell_val = float(temp_use[key])
                    except Exception:
                        t_cell_val = None
                    break

            rows.append({
                "cycle_idx": i,
                "test_time": tt,
                "cell": int(c),
                "charge_V_raw": _nan(cv),
                "discharge_V_raw": _nan(dv),
                "deltaV_raw": _nan(dV),
                "T2_avg": _nan(T2_avg),
                "T2_cell": _nan(t_cell_val),
                "discharge_hsoc_raw": _nan(hsoc_map.get(c, np.nan)),
                "discharge_end_time": pd.to_datetime(discharge_end_time_raw if discharge_end_time_raw is not None else hsoc_time, errors="coerce"),
            })
    out = pd.DataFrame(rows)
    meta_df = pd.DataFrame(meta_rows)

    if not meta_df.empty:
        meta_df["cycle_idx"] = meta_df["cycle_idx"].astype(int)
        if "test_time" in meta_df.columns:
            meta_df["test_time"] = pd.to_datetime(meta_df["test_time"], errors="coerce")
        if "discharge_end_time" in meta_df.columns:
            meta_df["discharge_end_time"] = pd.to_datetime(meta_df["discharge_end_time"], errors="coerce")
            meta_df["discharge_end_time_fmt"] = meta_df["discharge_end_time"].apply(_format_time_label)
        if "avg_temperature" in meta_df.columns:
            meta_df["avg_temperature"] = pd.to_numeric(meta_df["avg_temperature"], errors="coerce")
        for col in ("charge_avg_temp_mean", "charge_end_avg_temp_mean", "charge_capacity_ah"):
            if col in meta_df.columns:
                meta_df[col] = pd.to_numeric(meta_df[col], errors="coerce")
        for col in ("max_delta_v", "max_delta_t"):
            if col in meta_df.columns:
                meta_df[col] = pd.to_numeric(meta_df[col], errors="coerce")
        for col in ("max_delta_v_time", "max_delta_t_time"):
            if col in meta_df.columns:
                meta_df[col] = meta_df[col].apply(_format_time_label)

    if USE_RELATIVE_FEATURES and not out.empty:
        for col, new_col in [
            ("discharge_V_raw", "discharge_rel"),
            ("charge_V_raw", "charge_rel"),
            ("T2_cell", "T2_cell_rel"),
        ]:
            if col in out.columns:
                out[new_col] = out[col] - out.groupby("cycle_idx")[col].transform("median")

        if "T2_avg" in out.columns:
            out["T2_avg_rel"] = out["T2_avg"] - out.groupby("cycle_idx")["T2_avg"].transform("median")

    if meta_df.empty or "cycle_idx" not in meta_df.columns:
        print("[voltage_cluster] Summary.xlsx missing cycle details, skip voltage_cluster.")
        return pd.DataFrame(), pd.DataFrame()

    if not meta_df.empty and not out.empty and "T2_avg" in out.columns:
        temp_series = out.groupby("cycle_idx")["T2_avg"].median()
        meta_df["avg_temperature"] = meta_df["avg_temperature"].where(
            meta_df["avg_temperature"].notna() & np.isfinite(meta_df["avg_temperature"]),
            meta_df["cycle_idx"].map(temp_series)
        )

    meta_df = meta_df.sort_values("cycle_idx").reset_index(drop=True)

    return out, meta_df

# ------------------ Aggregate features (temperature retained) ------------------
def build_raw_features(cyc: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for cell, g in cyc.groupby("cell"):
        row = {"cell": int(cell)}
        for col, name, agg in [
            ("discharge_V_raw", "discharge_raw_mean", "mean"),
            ("discharge_V_raw", "discharge_raw_std",  "std"),
            ("charge_V_raw",    "charge_raw_mean",    "mean"),
            ("charge_V_raw",    "charge_raw_std",     "std"),
            ("deltaV_raw",      "delta_raw_mean",     "mean"),
            ("deltaV_raw",      "delta_raw_std",      "std"),
        ]:
            s = pd.to_numeric(g[col], errors="coerce")
            val = _safe_nanmean(s) if agg=="mean" else _safe_nanstd(s)
            row[name] = val
        temp_col = "T2_cell" if "T2_cell" in g.columns else "T2_avg"
        temp_vals = pd.to_numeric(g[temp_col], errors="coerce")
        row["T2_avg_mean"] = _safe_nanmean(temp_vals)
        row["T2_avg_std"] = _safe_nanstd(temp_vals)
        if USE_RELATIVE_FEATURES:
            if "discharge_rel" in g.columns:
                rel_vals = pd.to_numeric(g["discharge_rel"], errors="coerce")
                row["discharge_rel_mean"] = _safe_nanmean(rel_vals)
                row["discharge_rel_std"] = _safe_nanstd(rel_vals)
            if "charge_rel" in g.columns:
                rel_vals = pd.to_numeric(g["charge_rel"], errors="coerce")
                row["charge_rel_mean"] = _safe_nanmean(rel_vals)
                row["charge_rel_std"] = _safe_nanstd(rel_vals)
            temp_rel_col = None
            if "T2_cell_rel" in g.columns:
                temp_rel_col = "T2_cell_rel"
            elif "T2_avg_rel" in g.columns:
                temp_rel_col = "T2_avg_rel"
            if temp_rel_col:
                temp_rel_vals = pd.to_numeric(g[temp_rel_col], errors="coerce")
                row["T2_rel_mean"] = _safe_nanmean(temp_rel_vals)
                row["T2_rel_std"] = _safe_nanstd(temp_rel_vals)
        row["n_cycles"] = int(len(g))
        rows.append(row)
    feat = pd.DataFrame(rows).sort_values("cell").reset_index(drop=True)
    return feat

# ------------------ Temperature and structural alignment checks ------------------
def temperature_association(out: pd.DataFrame):
    out = out[out["cluster"] >= 0].copy()
    if out.empty or out["cluster"].nunique() < 1:
        return np.nan, np.nan, np.nan, None, None
    # Temperature vs cluster: Kruskal/ANOVA
    groups = [g["T2_avg_mean"].dropna().to_numpy() for _, g in out.groupby("cluster")]
    try:
        p_kruskal = stats.kruskal(*groups).pvalue if all([len(g)>=2 for g in groups]) else np.nan
    except Exception:
        p_kruskal = np.nan
    # Spearman: T2_avg_mean vs discharge_raw_mean
    rho, p_spear = stats.spearmanr(out["T2_avg_mean"], out["discharge_raw_mean"], nan_policy="omit")

    # Box plot
    fig_box, ax_box = plt.subplots(figsize=(6,4))
    data = [g["T2_avg_mean"].dropna().to_numpy() for _, g in out.sort_values("cluster").groupby("cluster")]
    ax_box.boxplot(data, tick_labels=[f"Cluster {c}" for c in sorted(out["cluster"].unique())])
    ax_box.set_ylabel("Average T2 temperature (degC)"); ax_box.set_title("Average T2 temperature per cluster")
    fig_box.tight_layout()
    box_uri = _fig_to_data_uri(fig_box)

    # Scatter: T2 vs discharge mean
    fig_scatter, ax_scatter = plt.subplots(figsize=(6,5))
    for cl, g in out.groupby("cluster"):
        ax_scatter.scatter(g["T2_avg_mean"], g["discharge_raw_mean"], s=40, label=f"Cluster {cl}")
    ax_scatter.set_xlabel("Average T2 temperature (degC)"); ax_scatter.set_ylabel("Discharge cutoff voltage mean (raw)")
    ax_scatter.set_title(f"T2 vs discharge cutoff voltage (Spearman rho={rho:.3f}, p={p_spear:.3g})")
    ax_scatter.legend()
    fig_scatter.tight_layout()
    scatter_uri = _fig_to_data_uri(fig_scatter)

    return p_kruskal, rho, p_spear, box_uri, scatter_uri

def structure_association(out: pd.DataFrame):
    out = out[out["cluster"] >= 0].copy()
    if out.empty:
        return {
            "tab_col": pd.DataFrame(),
            "tab_row": pd.DataFrame(),
            "chi2_col": None,
            "chi2_row": None,
        }
    # Three-column rack layout: right (1-16), middle (17-34), left (35-50)
    def col_group(cell):
        if cell<=16: return "Right column"
        elif cell<=34: return "Middle column"
        else: return "Left column"
    # Approximate vertical position classification (per column height: upper vs lower rows)
    def row_pos(cell):
        # Right column 1..16: 1 bottom, 16 top; middle column 17..34: 17 top, 34 bottom; left column 35..50: 35 bottom, 50 top
        if cell<=16:
            # 1..16 bottom->top
            rank = 1 + (cell-1)//2  # 1..8
            return "Lower" if rank<=4 else "Upper"
        elif cell<=34:
            # 17..34 top->bottom
            rank = 1 + (34 - cell)//2  # 1..9
            return "Upper" if rank<=5 else "Lower"
        else:
            # 35..50 bottom->top
            rank = 1 + (cell-35)//2  # 1..8
            return "Lower" if rank<=4 else "Upper"

    df = out.copy()
    df["column_group"] = df["cell"].astype(int).apply(col_group)
    df["vertical_group"] = df["cell"].astype(int).apply(row_pos)

    # Contingency tables + chi-square tests
    tab_col = pd.crosstab(df["cluster"], df["column_group"])
    tab_row = pd.crosstab(df["cluster"], df["vertical_group"])
    chi2_col = stats.chi2_contingency(tab_col.values) if tab_col.shape==(len(df["cluster"].unique()),3) else (np.nan,)
    chi2_row = stats.chi2_contingency(tab_row.values) if tab_row.shape==(len(df["cluster"].unique()),2) else (np.nan,)

    return {
        "tab_col": tab_col,
        "tab_row": tab_row,
        "chi2_col": chi2_col if isinstance(chi2_col, tuple) and len(chi2_col) >= 3 else None,
        "chi2_row": chi2_row if isinstance(chi2_row, tuple) and len(chi2_row) >= 3 else None,
    }

# ------------------ Intra-cluster convergence and trend anomalies ------------------
def cluster_convergence_and_trend(cyc: pd.DataFrame, labels: pd.DataFrame, small_clusters: Optional[List[int]] = None):
    # With fixed cluster labels, evaluate per-cycle statistics:
    #   - intra-cluster std of discharge cutoff voltage (to see whether clusters converge)
    #   - trend slope of |dev| against the cluster median for each cell (>0 means drifting away)
    m = pd.merge(cyc, labels[["cell","cluster"]], on="cell", how="left")
    cluster_map = dict(zip(labels["cell"].astype(int), labels["cluster"].astype(int)))
    m = m[np.isfinite(m["discharge_V_raw"])].copy()
    m = m[np.isfinite(m["cluster"])].copy()
    # 1) Intra-cluster std over cycles
    conv = m.groupby(["cycle_idx","cluster"])["discharge_V_raw"].agg(["count","std","median"]).reset_index()
    conv_counts = conv[["cycle_idx","cluster","count","std"]].rename(columns={"count":"cluster_count","std":"cluster_std"})
    # 2) Record the cluster median per cycle
    med = conv[["cycle_idx","cluster","median"]].rename(columns={"median":"cluster_median"})
    m2 = pd.merge(m, med, on=["cycle_idx","cluster"], how="left")
    m2 = pd.merge(m2, conv_counts, on=["cycle_idx","cluster"], how="left")
    m2["dev_abs"] = (m2["discharge_V_raw"] - m2["cluster_median"]).abs()
    # Normalize: prefer per-cluster MAD (clipped), fallback to pack MAD, then pack std; use the larger of cluster/pack MAD to avoid tiny denominators
    def _mad(series: pd.Series) -> float:
        return (series - series.median()).abs().median()
    conv_mad = m.groupby(["cycle_idx","cluster"])["discharge_V_raw"].apply(_mad).reset_index(name="mad")
    m2 = pd.merge(m2, conv_mad, on=["cycle_idx","cluster"], how="left")
    pack_std_map = m.groupby("cycle_idx")["discharge_V_raw"].std().to_dict()
    pack_mad_map = m.groupby("cycle_idx")["discharge_V_raw"].apply(_mad).to_dict()
    mad_floor = 0.02
    mad_cap = 0.06
    base_min_points_slope = 10
    def _norm(row):
        mad_val = row.get("mad", np.nan)
        pack_mad = row.get("pack_mad", np.nan)
        pack_std = row.get("pack_std_cycle", np.nan)
        denom = np.nan
        if np.isfinite(mad_val) or np.isfinite(pack_mad):
            cand = [x for x in [mad_val, pack_mad] if np.isfinite(x)]
            denom = float(np.clip(max(cand), mad_floor, mad_cap)) if cand else np.nan
        elif np.isfinite(pack_std):
            denom = float(max(pack_std, mad_floor))
        else:
            return np.nan
        if denom <= 1e-9:
            return np.nan
        return row["dev_abs"] / denom
    m2["pack_std_cycle"] = m2["cycle_idx"].map(pack_std_map)
    m2["pack_mad"] = m2["cycle_idx"].map(pack_mad_map)
    m2["dev_abs_norm"] = m2.apply(_norm, axis=1)
    # Light smoothing for display (rolling median per cell)
    m2 = m2.sort_values(["cell","cycle_idx"])
    m2["dev_abs_norm_smooth"] = (
        m2.groupby("cell")["dev_abs_norm"]
        .transform(lambda s: s.rolling(window=3, min_periods=1, center=True).median())
    )

    # 3) Slope of std versus cycle index for each cluster
    slopes_cluster = []
    for cl, g in conv.groupby("cluster"):
        x = g["cycle_idx"].to_numpy(); y = g["std"].to_numpy()
        s = _slope_xy(x,y); slopes_cluster.append({"cluster": int(cl), "std_slope_per_cycle": s, "n_points": int(len(g))})
    slopes_cluster_df = pd.DataFrame(slopes_cluster)

    # 4) Plot std per cluster across cycles
    fig_std, ax_std = plt.subplots(figsize=(7,4))
    for cl, g in conv.groupby("cluster"):
        ax_std.plot(g["cycle_idx"], g["std"], marker='o', label=f"Cluster {cl}")
    ax_std.set_xlabel("Cycle index"); ax_std.set_ylabel("Intra-cluster std (discharge cutoff voltage)")
    ax_std.set_title("Intra-cluster convergence (std vs cycle)")
    ax_std.legend()
    fig_std.tight_layout()
    std_plot_uri = _fig_to_data_uri(fig_std)

    # 5) Trend slope of |dev| per cell (normalized where possible)
    slopes_cell = []
    total_cycles = int(m2["cycle_idx"].nunique())
    min_points_slope = max(3, min(base_min_points_slope, total_cycles))

    for cell, g in m2.groupby("cell"):
        cl_val = g["cluster"].iloc[0]
        if not np.isfinite(cl_val):
            continue
        dev_use = g["dev_abs_norm"].to_numpy()
        mask = np.isfinite(dev_use)
        if mask.sum() < min_points_slope:
            continue
        s = _slope_xy(g["cycle_idx"].to_numpy()[mask], dev_use[mask])
        slopes_cell.append({"cell": int(cell), "cluster": int(cl_val), "trend_slope_absdev": s, "n_points": int(mask.sum())})
    slopes_cell_df = pd.DataFrame(slopes_cell)
    # Flag trend outliers: slopes above the 85th percentile (cells drifting away)
    if not slopes_cell_df.empty and "trend_slope_absdev" in slopes_cell_df.columns:
        thr = np.nanquantile(slopes_cell_df["trend_slope_absdev"].replace([np.inf,-np.inf], np.nan).dropna(), 0.85) if len(slopes_cell_df) else np.inf
        slopes_cell_df["trend_outlier"] = (slopes_cell_df["trend_slope_absdev"] >= thr).astype(int)
    else:
        slopes_cell_df["trend_outlier"] = []

    # 6) Plot |dev| trajectories for the top anomalies (exclude tiny clusters; one trace per remaining cluster)
    valid_clusters = set(slopes_cell_df["cluster"].unique().tolist()) if "cluster" in slopes_cell_df.columns else set()
    if small_clusters:
        valid_clusters -= set([int(c) for c in small_clusters])
    trend_examples_uri = None
    top_cells: List[int] = []
    if valid_clusters:
        top_per_cluster: List[int] = []
        for cl in sorted(valid_clusters):
            sub = slopes_cell_df[slopes_cell_df["cluster"] == cl]
            if sub.empty:
                continue
            top_ids = sub.sort_values("trend_slope_absdev", ascending=False).head(2)["cell"].astype(int).tolist()
            top_per_cluster.extend(top_ids)
        top_cells = top_per_cluster
        if top_per_cluster:
            fig_trend, ax_trend = plt.subplots(figsize=(7.5,6.5))
            for cid in top_per_cluster:
                gg = m2[m2["cell"]==cid].sort_values("cycle_idx")
                cl = int(gg["cluster"].iloc[0]) if not gg.empty else -1
                dev_plot = gg["dev_abs_norm_smooth"]
                if dev_plot.isna().all():
                    dev_plot = gg["dev_abs_norm"]
                if dev_plot.isna().all():
                    dev_plot = gg["dev_abs"]
                line = ax_trend.plot(gg["cycle_idx"], dev_plot.to_numpy(), marker='o', label=f"Cluster {cl} · Cell {cid}")
                x = gg["cycle_idx"].to_numpy(dtype=float)
                y = dev_plot.to_numpy(dtype=float)
                mask = np.isfinite(x) & np.isfinite(y)
                if mask.sum() >= 2:
                    slope, intercept = np.polyfit(x[mask], y[mask], 1)
                    xfit = np.linspace(x[mask].min(), x[mask].max(), 50)
                    yfit = slope * xfit + intercept
                    ax_trend.plot(xfit, yfit, linestyle="--", linewidth=1.0, color=line[0].get_color(), alpha=0.8)
                # Add a small text tag with the cell id near the tail for easier reading
                if mask.sum() >= 1:
                    x_end = x[mask][-1]; y_end = y[mask][-1]
                    ax_trend.annotate(
                        f"Cell {cid}",
                        (x_end, y_end),
                        textcoords="offset points",
                        xytext=(8, 0),
                        color=line[0].get_color(),
                        fontsize=9,
                        ha="left",
                        va="center",
                    )
            ax_trend.set_xlabel("Cycle index")
            ax_trend.set_ylabel("|Cell V - cluster median| (cluster MAD-clipped norm, 3-pt median)")
            ax_trend.set_title("Trending anomalies (one/cluster, tiny clusters removed, robust norm)")
            ax_trend.legend(loc="upper left", framealpha=0.9)
            fig_trend.tight_layout()
            trend_examples_uri = _fig_to_data_uri(fig_trend)

    # Whole-pack convergence/trend (treat all cells as a single cluster)
    pack_std_plot_uri = None
    pack_trend_examples_uri = None
    pack_top_cells = []
    pack_slopes_cell_df = pd.DataFrame()
    pack_per_cycle_std = pd.DataFrame()
    pack_std_slope = float("nan")
    if not m.empty:
        pack_conv = m.groupby("cycle_idx")["discharge_V_raw"].agg(count="count", std="std", median="median").reset_index()
        pack_per_cycle_std = pack_conv.copy()
        if not pack_conv.empty:
            x_pack = pack_conv["cycle_idx"].to_numpy(dtype=float)
            y_pack = pack_conv["std"].to_numpy(dtype=float)
            pack_std_slope = _slope_xy(x_pack, y_pack)

            fig_pack_std, ax_pack_std = plt.subplots(figsize=(7, 4))
            ax_pack_std.plot(pack_conv["cycle_idx"], pack_conv["std"], marker="o", color="#1f78b4", label="All cells")
            ax_pack_std.set_xlabel("Cycle index")
            ax_pack_std.set_ylabel("Std of discharge cutoff (V)")
            ax_pack_std.set_title("Whole-pack convergence (std vs cycle)")
            ax_pack_std.legend()
            fig_pack_std.tight_layout()
            pack_std_plot_uri = _fig_to_data_uri(fig_pack_std)

            def _mad(series: pd.Series) -> float:
                return (series - series.median()).abs().median()
            pack_mad_map_local = m.groupby("cycle_idx")["discharge_V_raw"].apply(_mad).to_dict()
            mad_tiny = 0.015

            m_pack = pd.merge(
                m[["cell", "cycle_idx", "discharge_V_raw"]],
                pack_conv[["cycle_idx", "median"]].rename(columns={"median": "pack_median"}),
                on="cycle_idx",
                how="left",
            )
            m_pack["pack_dev_abs"] = (m_pack["discharge_V_raw"] - m_pack["pack_median"]).abs()
            m_pack["pack_std_cycle"] = m_pack["cycle_idx"].map(pack_std_map)
            m_pack["pack_mad_cycle"] = m_pack["cycle_idx"].map(pack_mad_map_local)
            def _pack_norm(row):
                mad_val = row.get("pack_mad_cycle", np.nan)
                std_val = row.get("pack_std_cycle", np.nan)
                if np.isfinite(mad_val):
                    denom = float(np.clip(mad_val, mad_floor, mad_cap))
                elif np.isfinite(std_val):
                    denom = float(max(std_val, mad_floor))
                else:
                    return np.nan
                if denom <= 1e-9:
                    return np.nan
                if np.isfinite(mad_val) and mad_val < mad_tiny:
                    return np.nan
                return row["pack_dev_abs"] / denom
            m_pack["pack_dev_abs_norm"] = m_pack.apply(_pack_norm, axis=1)
            m_pack = m_pack.sort_values(["cell","cycle_idx"])
            m_pack["pack_dev_abs_norm_smooth"] = (
                m_pack.groupby("cell")["pack_dev_abs_norm"]
                .transform(lambda s: s.rolling(window=3, min_periods=1, center=True).median())
            )
            m_pack["pack_dev_abs_norm_smooth"] = (
                m_pack.groupby("cell")["pack_dev_abs_norm_smooth"]
                .transform(lambda s: s.ewm(span=4, adjust=False, min_periods=1).mean())
            )
            m_pack["pack_dev_abs_norm_smooth"] = (
                m_pack.groupby("cell")["pack_dev_abs_norm_smooth"]
                .transform(lambda s: s.ewm(span=4, adjust=False, min_periods=1).mean())
            )

            pack_slopes = []
            total_cycles_pack = int(m_pack["cycle_idx"].nunique())
            min_points_slope_pack = max(3, min(base_min_points_slope, total_cycles_pack))
            for cell, g in m_pack.groupby("cell"):
                dev_use = g["pack_dev_abs_norm"].to_numpy()
                mask = np.isfinite(dev_use)
                if mask.sum() < min_points_slope_pack:
                    continue
                slope = _slope_xy(g["cycle_idx"].to_numpy(dtype=float)[mask], dev_use[mask])
                pack_slopes.append({
                    "cell": int(cell),
                    "trend_slope_absdev": slope,
                    "n_points": int(mask.sum()),
                })
            pack_slopes_cell_df = pd.DataFrame(pack_slopes)
            if not pack_slopes_cell_df.empty:
                thr_pack = np.nanquantile(
                    pack_slopes_cell_df["trend_slope_absdev"].replace([np.inf, -np.inf], np.nan).dropna(),
                    0.85,
                ) if pack_slopes_cell_df["trend_slope_absdev"].notna().any() else np.inf
                pack_slopes_cell_df["trend_outlier"] = (pack_slopes_cell_df["trend_slope_absdev"] >= thr_pack).astype(int)
                pack_top_cells = (
                    pack_slopes_cell_df.sort_values("trend_slope_absdev", ascending=False)
                    .head(5)["cell"]
                    .tolist()
                )
                pack_best_cell = None
                finite_mask = pack_slopes_cell_df["trend_slope_absdev"].replace([np.inf, -np.inf], np.nan).notna()
                if finite_mask.any():
                    pack_best_cell = int(
                        pack_slopes_cell_df.loc[finite_mask].sort_values("trend_slope_absdev", ascending=True).iloc[0]["cell"]
                    )
                if pack_top_cells:
                    fig_pack_trend, ax_pack_trend = plt.subplots(figsize=(7.5, 6.5))
                    # Background: all cells in light gray (no legend)
                    for cid_all, gg_all in m_pack.groupby("cell"):
                        gg_all = gg_all.sort_values("cycle_idx")
                        dev_plot_all = gg_all["pack_dev_abs_norm_smooth"]
                        if dev_plot_all.isna().all():
                            dev_plot_all = gg_all["pack_dev_abs_norm"]
                        if dev_plot_all.isna().all():
                            dev_plot_all = gg_all["pack_dev_abs"]
                        ax_pack_trend.plot(
                            gg_all["cycle_idx"],
                            dev_plot_all.to_numpy(),
                            color="#b0b0b0",
                            alpha=0.35,
                            linewidth=0.8,
                            label=None,
                        )
                    # Highlight: top cells in color
                    for cid in pack_top_cells:
                        gg = m_pack[m_pack["cell"] == cid].sort_values("cycle_idx")
                        dev_plot = gg["pack_dev_abs_norm_smooth"]
                        if dev_plot.isna().all():
                            dev_plot = gg["pack_dev_abs_norm"]
                        if dev_plot.isna().all():
                            dev_plot = gg["pack_dev_abs"]
                        cl_label = cluster_map.get(int(cid), "-")
                        ax_pack_trend.plot(
                            gg["cycle_idx"],
                            dev_plot.to_numpy(),
                            marker="o",
                            label=f"Cluster {cl_label} · Cell {cid}",
                        )
                    if pack_best_cell is not None:
                        gg_best = m_pack[m_pack["cell"] == pack_best_cell].sort_values("cycle_idx")
                        dev_plot = gg_best["pack_dev_abs_norm_smooth"]
                        if dev_plot.isna().all():
                            dev_plot = gg_best["pack_dev_abs_norm"]
                        if dev_plot.isna().all():
                            dev_plot = gg_best["pack_dev_abs"]
                        cl_label_best = cluster_map.get(int(pack_best_cell), "-")
                        ax_pack_trend.plot(
                            gg_best["cycle_idx"],
                            dev_plot.to_numpy(),
                            marker="o",
                            color="#1b9e77",
                            linewidth=2.4,
                            label=f"Cluster {cl_label_best} · Best (lowest slope) {pack_best_cell}",
                    )
                    ax_pack_trend.set_xlabel("Cycle index")
                    ax_pack_trend.set_ylabel("|Cell voltage - pack median| (pack MAD-clipped norm, 3-pt median)")
                    ax_pack_trend.set_title("Whole-pack trending anomalies (robust norm)")
                    ax_pack_trend.legend(loc="upper left", framealpha=0.9)
                    fig_pack_trend.tight_layout()
                    pack_trend_examples_uri = _fig_to_data_uri(fig_pack_trend)

    return {
        "slopes_cluster": slopes_cluster_df,
        "slopes_cell": slopes_cell_df,
        "std_plot": std_plot_uri,
        "trend_examples": trend_examples_uri,
        "top_cells": top_cells,
        "per_cycle_std": conv.copy(),
        "pack_std_plot": pack_std_plot_uri,
        "pack_trend_examples": pack_trend_examples_uri,
        "pack_top_cells": pack_top_cells,
        "pack_slopes_cell": pack_slopes_cell_df,
        "pack_per_cycle_std": pack_per_cycle_std,
        "pack_std_slope": pack_std_slope,
    }

def compute_outlier_candidates(
    per_cycle_df: pd.DataFrame,
    stability_df: pd.DataFrame,
    convergence_artifacts: Dict[str, pd.DataFrame],
    min_cycles: int = OUTLIER_MIN_CYCLES,
    z_threshold: float = OUTLIER_Z_THRESHOLD,
    std_abs_threshold: float = OUTLIER_STD_ABS_THRESHOLD,
    std_rel_threshold: float = OUTLIER_STD_REL_THRESHOLD,
) -> pd.DataFrame:
    """
    Estimate which cells degrade pack convergence by measuring how much the whole-pack
    standard deviation would shrink if the cell were excluded.
    Returns a ranked DataFrame with impact metrics (higher impact_score -> more suspicious).
    """
    required_cols = {"cell", "cycle_idx", "discharge_V_raw"}
    if per_cycle_df is None or per_cycle_df.empty or not required_cols.issubset(per_cycle_df.columns):
        return pd.DataFrame()
    df = per_cycle_df[list(required_cols)].copy()
    df = df.replace([np.inf, -np.inf], np.nan).dropna(subset=["discharge_V_raw"])
    if df.empty:
        return pd.DataFrame()

    df["discharge_sq"] = df["discharge_V_raw"] ** 2
    pack_stats = df.groupby("cycle_idx").agg(
        cluster_count=("discharge_V_raw", "count"),
        cluster_mean=("discharge_V_raw", "mean"),
        cluster_std=("discharge_V_raw", "std"),
        cluster_median=("discharge_V_raw", "median"),
        cluster_sum=("discharge_V_raw", "sum"),
        cluster_sum_sq=("discharge_sq", "sum"),
    ).reset_index()
    df = pd.merge(df, pack_stats, on=["cycle_idx"], how="left")
    df["cluster_std"] = df["cluster_std"].fillna(0.0)
    df["abs_dev"] = (df["discharge_V_raw"] - df["cluster_median"]).abs()
    std_mask = df["cluster_std"] > 1e-9
    df["zscore"] = np.where(
        std_mask,
        (df["discharge_V_raw"] - df["cluster_mean"]).abs() / df["cluster_std"].replace(0, np.nan),
        np.nan,
    )

    df["std_without"] = 0.0
    mask_multi = df["cluster_count"] > 1
    if mask_multi.any():
        n_without = (df.loc[mask_multi, "cluster_count"] - 1).to_numpy(dtype=float)
        sum_without = (df.loc[mask_multi, "cluster_sum"] - df.loc[mask_multi, "discharge_V_raw"]).to_numpy(dtype=float)
        sum_sq_without = (df.loc[mask_multi, "cluster_sum_sq"] - df.loc[mask_multi, "discharge_sq"]).to_numpy(dtype=float)
        std_without = np.full_like(sum_without, np.nan, dtype=float)
        mask_ge2 = n_without > 1
        if mask_ge2.any():
            var_without = (sum_sq_without[mask_ge2] - (sum_without[mask_ge2] ** 2) / n_without[mask_ge2]) / (n_without[mask_ge2] - 1)
            var_without = np.where(var_without < 0, 0, var_without)
            std_without[mask_ge2] = np.sqrt(var_without)
        mask_eq1 = n_without == 1
        if mask_eq1.any():
            std_without[mask_eq1] = 0.0
        df.loc[mask_multi, "std_without"] = std_without

    df["std_drop"] = df["cluster_std"] - df["std_without"]
    df["std_rel_drop"] = np.where(
        df["cluster_std"] > 1e-9,
        df["std_drop"] / df["cluster_std"].replace(0, np.nan),
        np.nan,
    )
    df["std_rel_drop"] = df["std_rel_drop"].clip(lower=-1, upper=1)
    df["high_z"] = (df["zscore"] >= z_threshold).astype(int)
    df["std_drop_sig"] = (
        (df["std_drop"] >= std_abs_threshold) &
        (df["std_rel_drop"] >= std_rel_threshold)
    ).astype(int)
    df["std_drop_pos"] = (df["std_drop"] > 0).astype(int)

    grouped = df.groupby("cell", as_index=False)
    out = grouped.agg(
        cycles_observed=("cycle_idx", "nunique"),
        records=("cycle_idx", "count"),
        mean_abs_dev_v=("abs_dev", "mean"),
        p95_abs_dev_v=("abs_dev", lambda x: _nanquantile(x, 0.95)),
        max_abs_dev_v=("abs_dev", "max"),
        mean_zscore=("zscore", "mean"),
        p95_zscore=("zscore", lambda x: _nanquantile(x, 0.95)),
        high_z_ratio=("high_z", "mean"),
        mean_cluster_std_v=("cluster_std", "mean"),
        mean_std_drop_v=("std_drop", "mean"),
        mean_std_drop_pos_v=("std_drop", lambda x: float(np.nanmean([v for v in x if v > 0])) if np.any(np.asarray(x) > 0) else 0.0),
        mean_std_rel_drop=("std_rel_drop", "mean"),
        p95_std_rel_drop=("std_rel_drop", lambda x: _nanquantile(x, 0.95)),
        std_drop_sig_ratio=("std_drop_sig", "mean"),
        std_drop_pos_ratio=("std_drop_pos", "mean"),
    )

    if out.empty:
        return out

    out = out[out["cycles_observed"] >= max(1, int(min_cycles))]
    if out.empty:
        return pd.DataFrame(columns=out.columns)

    stability_cols = ["cell", "stable_ratio", "switch_count", "is_stable_majority", "final_cluster"]
    stability_merge = stability_df[stability_cols].copy() if not stability_df.empty else pd.DataFrame(columns=stability_cols)
    out = pd.merge(out, stability_merge, on="cell", how="left")
    if "final_cluster" in out.columns:
        out["cluster"] = out["final_cluster"].fillna(-1).astype(int)
    else:
        out["cluster"] = -1

    # For this section we use pack-based slope if available
    slopes_cell = None
    if isinstance(convergence_artifacts, dict):
        if "pack_slopes_cell" in convergence_artifacts and convergence_artifacts["pack_slopes_cell"] is not None:
            slopes_cell = convergence_artifacts["pack_slopes_cell"]
        elif "slopes_cell" in convergence_artifacts:
            slopes_cell = convergence_artifacts["slopes_cell"]
    if slopes_cell is not None and not slopes_cell.empty and "trend_slope_absdev" in slopes_cell.columns:
        out = pd.merge(out, slopes_cell[["cell", "trend_slope_absdev"]], on="cell", how="left")
    else:
        out["trend_slope_absdev"] = np.nan

    out["mean_abs_dev_mV"] = out["mean_abs_dev_v"] * 1e3
    out["p95_abs_dev_mV"] = out["p95_abs_dev_v"] * 1e3
    out["mean_cluster_std_mV"] = out["mean_cluster_std_v"] * 1e3
    out["mean_std_drop_pos_mV"] = out["mean_std_drop_pos_v"] * 1e3
    out["mean_std_drop_mV"] = out["mean_std_drop_v"] * 1e3

    impact = out["mean_std_drop_pos_v"].fillna(0).clip(lower=0)
    impact *= (1 + out["high_z_ratio"].fillna(0))
    # Do not scale impact by std_drop_sig_ratio/std_drop_pos_ratio/trend_slope_absdev to keep it focused on single-cycle deviation/std-drop
    stable_adj = 1 + np.maximum(0, (0.6 - out["stable_ratio"].fillna(1.0)))
    impact *= stable_adj
    out["impact_score"] = impact

    out["suggest_exclude"] = (out["impact_score"] >= 0.004)

    out = out.sort_values("impact_score", ascending=False).reset_index(drop=True)
    out["rank"] = out.index + 1
    return out

def compute_cell_slope_impact(
    cyc: pd.DataFrame,
    valid_clustered: pd.DataFrame,
    per_cycle_std: Optional[pd.DataFrame],
    min_cycles: int = OUTLIER_MIN_CYCLES,
    slope_threshold: float = OUTLIER_SLOPE_DELTA_THRESHOLD,
) -> pd.DataFrame:
    """
    Use whole-pack std (no cluster split) to see if removing a cell improves the pack-level
    convergence slope.
    """
    if valid_clustered is None or valid_clustered.empty:
        return pd.DataFrame()
    if per_cycle_std is None or per_cycle_std.empty:
        return pd.DataFrame()

    per_cycle_std = per_cycle_std.sort_values("cycle_idx")
    base_series = per_cycle_std.set_index("cycle_idx")["std"].astype(float)
    idx = base_series.index.to_numpy(dtype=float)
    vals = base_series.to_numpy(dtype=float)
    mask = np.isfinite(vals)
    baseline_slope = _slope_xy(idx[mask], vals[mask]) if mask.sum() >= 2 else np.nan

    m = pd.merge(cyc, valid_clustered[["cell","cluster"]], on="cell", how="inner")
    m = m[np.isfinite(m["discharge_V_raw"])].copy()
    if m.empty:
        return pd.DataFrame()

    m["discharge_sq"] = m["discharge_V_raw"] ** 2
    agg = m.groupby(["cycle_idx"]).agg(
        count=("discharge_V_raw","count"),
        sum=("discharge_V_raw","sum"),
        sum_sq=("discharge_sq","sum"),
    ).reset_index()
    agg = pd.merge(
        agg,
        per_cycle_std[["cycle_idx","std"]].rename(columns={"std": "std_all"}),
        on="cycle_idx",
        how="left",
    )
    data = pd.merge(m, agg, on=["cycle_idx"], how="left")

    data["std_without"] = np.nan
    mask_multi = data["count"] > 1
    if mask_multi.any():
        n_without = (data.loc[mask_multi, "count"] - 1).to_numpy(dtype=float)
        sum_without = (data.loc[mask_multi, "sum"] - data.loc[mask_multi, "discharge_V_raw"]).to_numpy(dtype=float)
        sum_sq_without = (data.loc[mask_multi, "sum_sq"] - data.loc[mask_multi, "discharge_sq"]).to_numpy(dtype=float)
        std_without = np.full_like(n_without, np.nan, dtype=float)
        mask_ge2 = n_without > 1
        if mask_ge2.any():
            var_without = (
                sum_sq_without[mask_ge2]
                - (sum_without[mask_ge2] ** 2) / n_without[mask_ge2]
            ) / (n_without[mask_ge2] - 1)
            var_without = np.where(var_without < 0, np.clip(var_without, 0, None), var_without)
            std_without[mask_ge2] = np.sqrt(var_without)
        mask_eq1 = n_without == 1
        if mask_eq1.any():
            std_without[mask_eq1] = 0.0
        data.loc[mask_multi, "std_without"] = std_without

    cell_counts = data.groupby("cell")["cycle_idx"].nunique()
    eligible_cells = cell_counts[cell_counts >= max(1, int(min_cycles))].index
    data = data[data["cell"].isin(eligible_cells)].copy()
    if data.empty:
        return pd.DataFrame()

    results = []
    for cell, g in data.groupby("cell"):
        cluster_vals = g["cluster"].dropna().unique()
        cluster_id = int(cluster_vals[0]) if len(cluster_vals)==1 else -1
        adjusted = base_series.copy()
        for row in g.itertuples(index=False):
            cycle = int(row.cycle_idx)
            std_wo = row.std_without
            if cycle not in adjusted.index:
                continue
            if np.isnan(std_wo):
                adjusted.loc[cycle] = np.nan
            else:
                adjusted.loc[cycle] = float(std_wo)

        comp = pd.DataFrame({
            "cycle_idx": adjusted.index.astype(float),
            "std_all": base_series.reindex(adjusted.index).to_numpy(dtype=float),
            "std_without": adjusted.to_numpy(dtype=float),
        })
        mask_without = np.isfinite(comp["std_without"].to_numpy(dtype=float))
        if mask_without.sum() >= 2:
            slope_without = _slope_xy(
                comp.loc[mask_without, "cycle_idx"].to_numpy(dtype=float),
                comp.loc[mask_without, "std_without"].to_numpy(dtype=float),
            )
        else:
            slope_without = np.nan
        slope_all = baseline_slope
        if np.isfinite(slope_all) and np.isfinite(slope_without):
            slope_delta = slope_all - slope_without
        else:
            slope_delta = np.nan

        comp["delta"] = comp["std_all"] - comp["std_without"]
        delta_arr = comp["delta"].to_numpy(dtype=float)
        delta_valid = delta_arr[np.isfinite(delta_arr)]
        if delta_valid.size:
            mean_delta_mV = float(np.nanmean(delta_valid)) * 1e3
            median_delta_mV = float(np.nanmedian(delta_valid)) * 1e3
        else:
            mean_delta_mV = np.nan
            median_delta_mV = np.nan

        results.append({
            "cell": int(cell),
            "cluster": cluster_id,
            "cycles_observed": int(g["cycle_idx"].nunique()),
            "std_slope_per_cycle_all": slope_all,
            "std_slope_per_cycle_excluded": slope_without,
            "slope_delta": slope_delta,
            "slope_delta_mV": slope_delta * 1e3 if np.isfinite(slope_delta) else np.nan,
            "mean_std_delta_mV": mean_delta_mV,
            "median_std_delta_mV": median_delta_mV,
            "slope_improves_flag": int(np.isfinite(slope_delta) and slope_delta >= float(slope_threshold)),
            "cycles_used_for_slope": int(mask_without.sum()),
        })

    result_df = pd.DataFrame(results)
    if result_df.empty:
        return result_df
    result_df = result_df.sort_values("slope_delta", ascending=False).reset_index(drop=True)
    return result_df

def plot_global_voltage_trends(per_cycle_df: pd.DataFrame, max_cells_for_legend: int = 14):
    """
    Plot all cells' discharge/charge cutoff voltages vs cycle (without cluster grouping).
    Returns {"title": str, "data_uri": str} or None.
    """
    if per_cycle_df is None or per_cycle_df.empty:
        return None
    required = {"cycle_idx", "cell"}
    if not required.issubset(per_cycle_df.columns):
        return None
    has_discharge = "discharge_V_raw" in per_cycle_df.columns
    has_charge = "charge_V_raw" in per_cycle_df.columns
    if not (has_discharge or has_charge):
        return None

    df = per_cycle_df.sort_values(["cell", "cycle_idx"]).copy()
    cells = sorted(df["cell"].dropna().astype(int).unique().tolist())
    if not cells:
        return None

    fig, (ax_dis, ax_cha) = plt.subplots(2, 1, figsize=(8.2, 6.2), sharex=True)
    line_handles = []
    line_labels = []
    for idx, cell in enumerate(cells):
        sub = df[df["cell"] == cell]
        if sub.empty:
            continue
        x = sub["cycle_idx"].to_numpy()
        color = _cell_color(cell)
        label = str(cell)
        if has_discharge:
            dis = sub["discharge_V_raw"].to_numpy(dtype=float)
            if np.isfinite(dis).any():
                (line_dis,) = ax_dis.plot(x, dis, marker="o", linewidth=1.3, alpha=0.85, color=color, label=label)
                line_handles.append(line_dis)
                line_labels.append(label)
        if has_charge:
            cha = sub["charge_V_raw"].to_numpy(dtype=float)
            if np.isfinite(cha).any():
                ax_cha.plot(x, cha, marker="o", linewidth=1.3, alpha=0.85, color=color, label=label)

    ax_dis.set_title("Pack discharge cutoff vs cycle")
    ax_cha.set_title("Pack charge cutoff vs cycle")
    ax_cha.set_xlabel("Cycle index")
    ax_dis.set_ylabel("Voltage (V)")
    ax_cha.set_ylabel("Voltage (V)")
    ax_dis.grid(True, linestyle="--", alpha=0.3)
    ax_cha.grid(True, linestyle="--", alpha=0.3)

    if len(cells) <= max_cells_for_legend:
        ax_dis.legend(loc="best", ncol=2, fontsize=8)
        fig.tight_layout()
    else:
        if line_handles:
            fig.legend(
                line_handles,
                line_labels,
                loc="lower center",
                ncol=min(len(line_labels), 8),
                fontsize=8,
                frameon=False,
                bbox_to_anchor=(0.5, 0.02),
            )
        current_w, current_h = fig.get_size_inches()
        fig.set_size_inches(current_w, current_h + 0.8)
        fig.tight_layout(rect=[0, 0.12, 1, 1])

    return {
        "title": "Pack-wide voltage trends (all cells)",
        "data_uri": _fig_to_data_uri(fig),
    }

def plot_cluster_voltage_trends(per_cycle_df: pd.DataFrame, stability_df: pd.DataFrame, outdir: str, max_cells_for_legend: int = 12):
    plots = []
    mapping = stability_df[stability_df["final_cluster"] >= 0][["cell","final_cluster"]]
    if mapping.empty:
        return plots
    map_dict = mapping.groupby("final_cluster")
    for cluster_id, group in map_dict:
        cells = sorted(group["cell"].astype(int).tolist())
        subset = per_cycle_df[per_cycle_df["cell"].isin(cells)].copy()
        if subset.empty:
            continue
        subset = subset.sort_values(["cell","cycle_idx"])
        fig, axes = plt.subplots(2, 1, figsize=(8, 6), sharex=True)
        axes_dis, axes_cha = axes
        line_handles = []
        line_labels = []
        for cell in cells:
            line = subset[subset["cell"] == cell]
            if line.empty:
                continue
            x = line["cycle_idx"].to_numpy()
            dis = line.get("discharge_V_raw", pd.Series(dtype=float)).to_numpy()
            cha = line.get("charge_V_raw", pd.Series(dtype=float)).to_numpy()
            label = str(cell)
            line_dis, = axes_dis.plot(x, dis, marker="o", linewidth=1.5, alpha=0.8, label=label)
            line_cha, = axes_cha.plot(x, cha, marker="o", linewidth=1.5, alpha=0.8, label=label)
            line_handles.append(line_dis)
            line_labels.append(label)

            # Annotate the last valid point on each curve with the cell id
            dis_valid = np.isfinite(dis)
            if dis_valid.any():
                idx = np.where(dis_valid)[0][-1]
                axes_dis.annotate(
                    label,
                    xy=(x[idx], dis[idx]),
                    xytext=(4, 4),
                    textcoords="offset points",
                    fontsize=8,
                    color=line_dis.get_color(),
                    ha="left",
                    va="bottom",
                )
            cha_valid = np.isfinite(cha)
            if cha_valid.any():
                idx = np.where(cha_valid)[0][-1]
                axes_cha.annotate(
                    label,
                    xy=(x[idx], cha[idx]),
                    xytext=(4, 4),
                    textcoords="offset points",
                    fontsize=8,
                    color=line_cha.get_color(),
                    ha="left",
                    va="bottom",
                )
        axes_dis.set_title(f"Cluster {cluster_id} discharge cutoff voltage")
        axes_cha.set_title(f"Cluster {cluster_id} charge cutoff voltage")
        axes_cha.set_xlabel("Cycle index")
        axes_dis.set_ylabel("Voltage (V)")
        axes_cha.set_ylabel("Voltage (V)")
        if len(cells) <= max_cells_for_legend:
            axes_dis.legend(loc="best", fontsize=8, ncol=2)
            fig.tight_layout()
        else:
            current_w, current_h = fig.get_size_inches()
            fig.set_size_inches(current_w, current_h + 0.8)
            if line_handles:
                fig.legend(
                    line_handles,
                    line_labels,
                    loc="lower center",
                    ncol=min(len(line_labels), 8),
                    fontsize=8,
                    frameon=False,
                    bbox_to_anchor=(0.5, 0.03),
                )
            fig.tight_layout(rect=[0, 0.12, 1, 1])
        axes_dis.grid(True, linestyle="--", alpha=0.3)
        axes_cha.grid(True, linestyle="--", alpha=0.3)
        plots.append({
            "cluster_id": int(cluster_id),
            "title": f"Cluster {cluster_id} voltage trends",
            "data_uri": _fig_to_data_uri(fig),
        })
    return plots

def compute_global_scatter_limits(per_cycle_df: pd.DataFrame, padding_ratio: float = 0.005):
    """Compute global x/y limits for discharge/charge scatter so first/latest cycles share the same scale."""
    if per_cycle_df is None or per_cycle_df.empty:
        return None, None
    if ("discharge_V_raw" not in per_cycle_df.columns) or ("charge_V_raw" not in per_cycle_df.columns):
        return None, None
    dis = pd.to_numeric(per_cycle_df["discharge_V_raw"], errors="coerce")
    cha = pd.to_numeric(per_cycle_df["charge_V_raw"], errors="coerce")
    dis_min, dis_max = dis.min(skipna=True), dis.max(skipna=True)
    cha_min, cha_max = cha.min(skipna=True), cha.max(skipna=True)
    if not np.isfinite(dis_min) or not np.isfinite(dis_max) or not np.isfinite(cha_min) or not np.isfinite(cha_max):
        return None, None

    def _pad(lo, hi):
        rng = hi - lo
        if not np.isfinite(rng) or rng <= 0:
            delta = 0.0015
        else:
            delta = max(0.0015, rng * padding_ratio)
        return lo - delta, hi + delta

    return _pad(dis_min, dis_max), _pad(cha_min, cha_max)


def make_cycle_scatter(per_cycle_df: pd.DataFrame, cycle_idx: Optional[int] = None, title_prefix: str = "", xlim=None, ylim=None) -> Optional[str]:
    """Plot the scatter for a specific cycle (discharge vs charge cutoff, colored by that cycle's clusters)."""
    if per_cycle_df is None or per_cycle_df.empty:
        return None
    if cycle_idx is None:
        cycle_idx = per_cycle_df["cycle_idx"].max()
    df = per_cycle_df[per_cycle_df["cycle_idx"] == cycle_idx].copy()
    if df.empty or "discharge_V_raw" not in df.columns or "charge_V_raw" not in df.columns:
        return None
    colors = ['#d73027','#4575b4','#91bfdb','#fc8d59','#fee090','#abd9e9','#8073ac','#8c510a','#01665e','#fdae61']
    fig, ax = plt.subplots(figsize=(4.4, 4.0))
    for rank in sorted(df["cluster_rank"].unique()):
        sub = df[df["cluster_rank"] == rank]
        color = colors[rank % len(colors)]
        ax.scatter(sub["discharge_V_raw"], sub["charge_V_raw"], s=60, color=color, alpha=0.75, label=f"Cluster {rank} (n={len(sub)})")
        for _, row in sub.iterrows():
            ax.annotate(str(int(row["cell"])), (row["discharge_V_raw"], row["charge_V_raw"]), textcoords="offset points", xytext=(6, 6), fontsize=8)
    ax.set_xlabel("Discharge cutoff voltage")
    ax.set_ylabel("Charge cutoff voltage")
    prefix = f"{title_prefix} " if title_prefix else ""
    ax.set_title(f"{prefix}scatter (cycle {int(cycle_idx)})")
    if xlim is not None and isinstance(xlim, (list, tuple)) and len(xlim) == 2:
        ax.set_xlim(xlim)
    if ylim is not None and isinstance(ylim, (list, tuple)) and len(ylim) == 2:
        ax.set_ylim(ylim)
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    return _fig_to_data_uri(fig)


def make_stable_cluster_scatter(feat_raw: pd.DataFrame, stability_df: pd.DataFrame) -> Optional[str]:
    """Plot discharge vs charge scatter colored by final stable clusters."""
    if feat_raw is None or stability_df is None or feat_raw.empty or stability_df.empty:
        return None
    merged = pd.merge(feat_raw, stability_df, on="cell", how="left")
    merged["cluster"] = merged["final_cluster"].fillna(-1).astype(int)
    df = merged[merged["cluster"] >= 0]
    if df.empty or "discharge_raw_mean" not in df.columns or "charge_raw_mean" not in df.columns:
        return None
    colors = ['#d73027','#4575b4','#91bfdb','#fc8d59','#fee090','#abd9e9','#8073ac','#8c510a','#01665e','#fdae61']
    fig, ax = plt.subplots(figsize=(6, 5))
    for cl in sorted(df["cluster"].unique()):
        sub = df[df["cluster"] == cl]
        color = colors[cl % len(colors)]
        ax.scatter(sub["discharge_raw_mean"], sub["charge_raw_mean"], s=70, color=color, alpha=0.8, label=f"Cluster {cl} (n={len(sub)})")
        for _, row in sub.iterrows():
            ax.annotate(str(int(row["cell"])), (row["discharge_raw_mean"], row["charge_raw_mean"]), textcoords="offset points", xytext=(6, 6), fontsize=8)
    ax.set_xlabel("Discharge cutoff mean (raw)")
    ax.set_ylabel("Charge cutoff mean (raw)")
    ax.set_title("Stable-cluster scatter (discharge vs charge)")
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    return _fig_to_data_uri(fig)

# ------------------ Three-column rack layout ------------------
def draw_rack_layout(labels: pd.DataFrame, temp_mode=False, temp_map=None) -> str:
    # Three columns: right (1..16), middle (17..34), left (35..50); odd IDs front row, even IDs back row
    right_odd  = [15,13,11,9,7,5,3,1]
    right_even = [16,14,12,10,8,6,4,2]
    center_odd = [17,19,21,23,25,27,29,31,33]   # top to bottom
    center_even= [18,20,22,24,26,28,30,32,34]   # top to bottom
    left_odd   = [49,47,45,43,41,39,37,35]
    left_even  = [50,48,46,44,42,40,38,36]
    cols = [left_even, left_odd, center_even, center_odd, right_even, right_odd]

    lbl_map = dict(zip(labels["cell"].astype(int), labels["cluster"].astype(int)))
    color_cycle = plt.rcParams.get('axes.prop_cycle', None)
    colors = color_cycle.by_key().get('color', ['#1f77b4','#ff7f0e','#2ca02c','#d62728','#9467bd','#8c564b','#e377c2','#7f7f7f','#bcbd22','#17becf']) if color_cycle else ['#1f77b4','#ff7f0e','#2ca02c']
    unique_clusters = sorted({cl for cl in lbl_map.values() if cl >= 0})
    color_map = {cl: colors[i % len(colors)] for i, cl in enumerate(unique_clusters)}

    fig_w = 7.2; fig_h = 10.0
    plt.figure(figsize=(fig_w, fig_h)); ax = plt.gca(); ax.set_aspect('equal'); ax.axis('off')
    cell_w = 1.1; cell_h = 0.55; pad_x = 0.25; pad_y = 0.25

    for ci, col in enumerate(cols):
        for ri, cell_id in enumerate(col):
            x = ci*(cell_w+pad_x); y = ri*(cell_h+pad_y)
            if temp_mode and temp_map is not None and cell_id in temp_map and np.isfinite(temp_map[cell_id]):
                # Map temperature to grayscale: low=light, high=dark
                v = float(temp_map[cell_id])
                # Map linearly to [0.2, 0.95] to maintain readability
                vmin = np.nanmin(list(temp_map.values())); vmax = np.nanmax(list(temp_map.values()))
                if vmax - vmin < 1e-9: shade = 0.7
                else: shade = 0.95 - 0.75*(v - vmin)/(vmax - vmin)
                face_color = (shade, shade, shade)
                edge = 'white'; lw=1.0
            else:
                cl = lbl_map.get(cell_id, -1)
                face_color = color_map.get(cl, "#CCCCCC")
                edge = 'white'; lw=1.0
            rect = plt.Rectangle((x,y), cell_w, cell_h, facecolor=face_color, edgecolor=edge, linewidth=lw)
            ax.add_patch(rect)
            ax.text(x+cell_w/2, y+cell_h/2, str(cell_id), ha='center', va='center', fontsize=9, color='black')
    ax.set_xlim(0, len(cols)*(cell_w+pad_x)); ax.set_ylim(0, max(len(c) for c in cols)*(cell_h+pad_y)); ax.invert_yaxis()
    plt.title("Three-column rack layout" + (" (grayscale = cooler/lighter, hotter/darker)" if temp_mode else " (color = cluster)"), fontsize=12)
    fig = plt.gcf()
    fig.tight_layout()
    return _fig_to_data_uri(fig)

def make_cycle_efficiency_charts(cycle_meta: pd.DataFrame) -> Dict[str, str]:
    charts: Dict[str, str] = {}
    if cycle_meta is None or cycle_meta.empty:
        return charts

    df = cycle_meta.copy()
    if "test_time" in df.columns and df["test_time"].notna().any():
        df = df.sort_values("test_time")
    else:
        df = df.sort_values("cycle_idx")
    df = df.reset_index(drop=True)

    if "test_time" in df.columns:
        df["label"] = df["test_time"].dt.strftime("%Y-%m-%d")
    else:
        df["label"] = ""
    mask_label = df["label"].isna() | (df["label"].astype(str) == "NaT") | (df["label"].astype(str).str.strip() == "")
    df.loc[mask_label, "label"] = df.loc[mask_label, "cycle_idx"].apply(lambda x: f"Cycle {x}")
    labels = df["label"].astype(str).tolist()
    x = np.arange(len(df))

    def _chart_system_eff(df_use: pd.DataFrame) -> Optional[str]:
        ee = pd.to_numeric(df_use.get("system_ee_meter"), errors="coerce").to_numpy(dtype=float)
        ac_c = pd.to_numeric(df_use.get("ac_charge_kwh"), errors="coerce").to_numpy(dtype=float)
        ac_d = pd.to_numeric(df_use.get("ac_discharge_kwh"), errors="coerce").to_numpy(dtype=float)
        has_data = np.isfinite(ee) | np.isfinite(ac_c) | np.isfinite(ac_d)
        if not has_data.any():
            return None
        fig, ax1 = plt.subplots(figsize=(9, 4.0))
        width = 0.35
        if np.isfinite(ac_c).any():
            ax1.bar(x - width/2, ac_c, width=width, color="#9ecae1", label="AC Charge")
        if np.isfinite(ac_d).any():
            ax1.bar(x + width/2, ac_d, width=width, color="#3182bd", label="AC Discharge")
        ax1.set_ylabel("AC Energy (kWh)")
        ax2 = ax1.twinx()
        if np.isfinite(ee).any():
            ax2.plot(x, ee, color="#e6550d", marker="o", linewidth=1.6, label="System EE (%)")
            ee_fin = ee[np.isfinite(ee)]
            if ee_fin.size:
                ymin = float(np.nanmin(ee_fin)) - 3.0
                ymax = float(np.nanmax(ee_fin)) + 3.0
                if ymin >= ymax:
                    ymax = ymin + 5.0
                ax2.set_ylim(max(0.0, ymin), ymax)
        ax1.set_xticks(x); ax1.set_xticklabels(labels, rotation=25, ha="right")
        ax1.grid(True, axis="y", linestyle="--", alpha=0.3)
        ax2.set_ylabel("System EE (%)")
        lines1, labels1 = ax1.get_legend_handles_labels()
        lines2, labels2 = ax2.get_legend_handles_labels()
        if lines1 or lines2:
            ax2.legend(lines1 + lines2, labels1 + labels2, loc="upper right")
        ax1.set_title("System Efficiency (meter)")
        fig.tight_layout()
        return _fig_to_data_uri(fig)

    def _chart_loss_aux(df_use: pd.DataFrame) -> Optional[str]:
        loss = pd.to_numeric(df_use.get("system_loss_kwh"), errors="coerce").to_numpy(dtype=float)
        aux_pct = pd.to_numeric(df_use.get("aux_pct_loss"), errors="coerce").to_numpy(dtype=float)
        aux_total = pd.to_numeric(df_use.get("aux_total_kwh"), errors="coerce").to_numpy(dtype=float)
        has_data = np.isfinite(loss) | np.isfinite(aux_pct) | np.isfinite(aux_total)
        if not has_data.any():
            return None
        fig, ax1 = plt.subplots(figsize=(9, 4.0))
        width = 0.45
        if np.isfinite(loss).any():
            ax1.bar(x, loss, width=width, color="#9e9ac8", label="System Loss")
        ax1.set_ylabel("System Loss (kWh)")
        ax2 = ax1.twinx()
        lines = []; labels_line = []
        if np.isfinite(aux_pct).any():
            l1, = ax2.plot(x, aux_pct, color="#fb6a4a", marker="o", linewidth=1.5, label="Aux % of Loss")
            lines.append(l1); labels_line.append(l1.get_label())
        if np.isfinite(aux_total).any():
            l2, = ax2.plot(x, aux_total, color="#31a354", marker="s", linewidth=1.5, label="Aux Total (kWh)")
            lines.append(l2); labels_line.append(l2.get_label())
        ax1.set_xticks(x); ax1.set_xticklabels(labels, rotation=25, ha="right")
        ax1.grid(True, axis="y", linestyle="--", alpha=0.3)
        if lines:
            ax2.legend(lines, labels_line, loc="upper right")
        ax2.set_ylabel("Aux metrics")
        ax1.set_title("System Loss & Aux (meter)")
        fig.tight_layout()
        return _fig_to_data_uri(fig)

    def _to_percent(series: pd.Series) -> np.ndarray:
        arr = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
        finite = np.isfinite(arr)
        if finite.any():
            max_abs = np.nanmax(np.abs(arr[finite]))
            if max_abs <= 1.5:
                arr[finite] = arr[finite] * 100.0
        return arr

    ce_vals = _to_percent(df.get("capacity_eff"))
    ee_vals = _to_percent(df.get("energy_eff"))
    temp_vals = pd.to_numeric(df.get("avg_temperature"), errors="coerce").to_numpy(dtype=float)
    ce_mask = np.isfinite(ce_vals)
    ee_mask = np.isfinite(ee_vals)
    temp_mask = np.isfinite(temp_vals)

    if ce_mask.any() or ee_mask.any():
        fig, ax1 = plt.subplots(figsize=(9, 4.5))
        width = 0.35
        if ce_mask.any():
            ax1.bar(x - width / 2, ce_vals, width=width, color="#9ecae1", label="CE")
        if ee_mask.any():
            ax1.bar(x + width / 2, ee_vals, width=width, color="#3182bd", label="EE")
        ax2 = None
        if temp_mask.any():
            ax2 = ax1.twinx()
            ax2.plot(x, temp_vals, color="#ff7f0e", marker="o", linewidth=1.5, label="Average temperature (°C)")
            temp_finite = temp_vals[temp_mask]
            if temp_finite.size:
                tmin = float(np.nanmin(temp_finite)) - 2.0
                tmax = float(np.nanmax(temp_finite)) + 2.0
                if tmin >= tmax:
                    tmax = tmin + 5.0
                ax2.set_ylim(tmin, tmax)
            ax2.set_ylabel("Average temperature (°C)")
        eff_values = np.concatenate([
            ce_vals[ce_mask] if ce_mask.any() else np.array([]),
            ee_vals[ee_mask] if ee_mask.any() else np.array([]),
        ])
        if eff_values.size:
            vmin = float(np.nanmin(eff_values)) - 3.0
            vmax = float(np.nanmax(eff_values)) + 3.0
            if vmin < 0:
                vmin = max(0.0, vmin)
            if vmin >= vmax:
                vmax = vmin + 5.0
            ax1.set_ylim(vmin, vmax)
        ax1.set_ylabel("Efficiency (%)")
        ax1.set_xlabel("Test time")
        ax1.set_xticks(x)
        ax1.set_xticklabels(labels, rotation=45, ha="right")
        ax1.set_title("CE-EE (capacity & energy efficiency)")
        ax1.grid(True, linestyle="--", alpha=0.3)
        handles1, labels1 = ax1.get_legend_handles_labels()
        if ax2 is not None:
            handles2, labels2 = ax2.get_legend_handles_labels()
        else:
            handles2, labels2 = [], []
        ax1.legend(handles1 + handles2, labels1 + labels2, loc="upper left")
        fig.tight_layout()
        charts["efficiency"] = _fig_to_data_uri(fig)

    energy_vals = pd.to_numeric(df.get("discharge_energy_kwh"), errors="coerce").to_numpy(dtype=float)
    capacity_vals = pd.to_numeric(df.get("discharge_capacity_ah"), errors="coerce").to_numpy(dtype=float)
    energy_mask = np.isfinite(energy_vals)
    capacity_mask = np.isfinite(capacity_vals)

    if energy_mask.any() or capacity_mask.any():
        fig, ax1 = plt.subplots(figsize=(9, 4.5))
        ax2 = None
        if energy_mask.any():
            ax1.plot(x, energy_vals, color="#1f77b4", marker="o", linewidth=1.5, label="Discharge energy (kWh)")
            e_vals = energy_vals[energy_mask]
            if e_vals.size:
                emin = float(np.nanmin(e_vals)) - 5.0
                emax = float(np.nanmax(e_vals)) + 5.0
                if emin >= emax:
                    emax = emin + 5.0
                ax1.set_ylim(emin, emax)
        if capacity_mask.any():
            ax2 = ax1.twinx()
            ax2.plot(x, capacity_vals, color="#ff7f0e", marker="s", linewidth=1.5, label="Discharge capacity (Ah)")
            c_vals = capacity_vals[capacity_mask]
            if c_vals.size:
                cmin = float(np.nanmin(c_vals)) - 5.0
                cmax = float(np.nanmax(c_vals)) + 5.0
                if cmin >= cmax:
                    cmax = cmin + 5.0
                ax2.set_ylim(cmin, cmax)
            ax2.set_ylabel("Discharge capacity (Ah)")
        ax1.set_ylabel("Discharge energy (kWh)")
        ax1.set_xlabel("Test time")
        ax1.set_xticks(x)
        ax1.set_xticklabels(labels, rotation=45, ha="right")
        ax1.set_title("Discharging capacity - Energy curve")
        ax1.grid(True, linestyle="--", alpha=0.3)
        handles1, labels1 = ax1.get_legend_handles_labels()
        if ax2 is not None:
            handles2, labels2 = ax2.get_legend_handles_labels()
        else:
            handles2, labels2 = [], []
        ax1.legend(handles1 + handles2, labels1 + labels2, loc="upper left")
        fig.tight_layout()
        charts["discharge"] = _fig_to_data_uri(fig)

    charge_capacity_vals = pd.to_numeric(df.get("charge_capacity_ah"), errors="coerce").to_numpy(dtype=float)
    charge_avg_temp_vals = pd.to_numeric(df.get("charge_avg_temp_mean"), errors="coerce").to_numpy(dtype=float)
    cap_mask = np.isfinite(charge_capacity_vals)
    temp_mask = np.isfinite(charge_avg_temp_vals)
    if cap_mask.any() or temp_mask.any():
        fig, ax1 = plt.subplots(figsize=(9, 4.5))
        ax2 = None
        if cap_mask.any():
            y_cap = charge_capacity_vals.copy()
            y_cap[~cap_mask] = np.nan
            ax1.plot(x, y_cap, color="#1f77b4", marker="o", linewidth=1.5, label="Charge capacity (Ah)")
            finite = y_cap[np.isfinite(y_cap)]
            if finite.size:
                ymin = float(np.nanmin(finite)) - 3.0
                ymax = float(np.nanmax(finite)) + 3.0
                if ymin >= ymax:
                    ymax = ymin + 5.0
                ax1.set_ylim(ymin, ymax)
        if temp_mask.any():
            y_temp = charge_avg_temp_vals.copy()
            y_temp[~temp_mask] = np.nan
            ax2 = ax1.twinx()
            ax2.plot(x, y_temp, color="#d62728", marker="s", linewidth=1.5, label="Charge avg temp (°C)")
            finite_t = y_temp[np.isfinite(y_temp)]
            if finite_t.size:
                tmin = float(np.nanmin(finite_t)) - 2.0
                tmax = float(np.nanmax(finite_t)) + 2.0
                if tmin >= tmax:
                    tmax = tmin + 5.0
                ax2.set_ylim(tmin, tmax)
            ax2.set_ylabel("Charge avg temp (°C)")
        ax1.set_ylabel("Charge capacity (Ah)")
        ax1.set_xlabel("Test time")
        ax1.set_xticks(x)
        ax1.set_xticklabels(labels, rotation=45, ha="right")
        ax1.set_title("Charge capacity / charge average temperature")
        ax1.grid(True, linestyle="--", alpha=0.3)
        handles1, labels1 = ax1.get_legend_handles_labels()
        if ax2 is not None:
            handles2, labels2 = ax2.get_legend_handles_labels()
        else:
            handles2, labels2 = [], []
        ax1.legend(handles1 + handles2, labels1 + labels2, loc="upper left")
        fig.tight_layout()
        charts["charge_temp_capacity"] = _fig_to_data_uri(fig)

    sys_eff_uri = _chart_system_eff(df)
    if sys_eff_uri:
        charts["system_efficiency_meter"] = sys_eff_uri
    loss_aux_uri = _chart_loss_aux(df)
    if loss_aux_uri:
        charts["system_loss_aux"] = loss_aux_uri

    return charts

def make_delta_trend_assets(cycle_meta: pd.DataFrame) -> Dict[str, Any]:
    """
    Build artifacts that track Max ΔV / Max ΔT across cycles, including the timestamp annotations.
    Returns {"chart": data_uri, "table": DataFrame} when data exists.
    """
    assets: Dict[str, Any] = {}
    if cycle_meta is None or cycle_meta.empty:
        return assets
    required = {"cycle_idx", "max_delta_v", "max_delta_t"}
    if not required.issubset(cycle_meta.columns):
        return assets

    df = cycle_meta.copy()
    df = df.sort_values("cycle_idx").reset_index(drop=True)
    df["cycle_idx"] = pd.to_numeric(df["cycle_idx"], errors="coerce")
    df = df.dropna(subset=["cycle_idx"])
    if df.empty:
        return assets
    df["cycle_idx"] = df["cycle_idx"].astype(int)
    df["max_delta_v"] = pd.to_numeric(df["max_delta_v"], errors="coerce")
    df["max_delta_t"] = pd.to_numeric(df["max_delta_t"], errors="coerce")
    if df[["max_delta_v", "max_delta_t"]].dropna(how="all").empty:
        return assets

    for col in ("max_delta_v_time", "max_delta_t_time"):
        if col in df.columns:
            df[col] = df[col].apply(_format_time_label)
        else:
            df[col] = None
    if "test_time" in df.columns:
        df["test_time_fmt"] = df["test_time"].apply(_format_time_label)
    else:
        df["test_time_fmt"] = ""

    has_v = df["max_delta_v"].notna().any()
    has_t = df["max_delta_t"].notna().any()
    if not (has_v or has_t):
        return assets

    fig, (ax_v, ax_t) = plt.subplots(2, 1, figsize=(8.4, 6.2), sharex=True)
    if has_v:
        ax_v.plot(df["cycle_idx"], df["max_delta_v"], marker="o", linewidth=1.6, color="#c51b7d")
        for _, row in df.iterrows():
            val = row.get("max_delta_v")
            label = row.get("max_delta_v_time")
            if label and isinstance(val, (int, float)) and math.isfinite(val):
                ax_v.annotate(
                    label,
                    (row["cycle_idx"], val),
                    textcoords="offset points",
                    xytext=(4, 4),
                    fontsize=7,
                    rotation=25,
                    color="#444444",
                )
        ax_v.set_ylabel("Max ΔV (V)")
        ax_v.grid(True, linestyle="--", alpha=0.3)
    else:
        ax_v.text(0.5, 0.5, "Max ΔV unavailable", ha="center", va="center", fontsize=10)
        ax_v.set_axis_off()

    if has_t:
        ax_t.plot(df["cycle_idx"], df["max_delta_t"], marker="o", linewidth=1.6, color="#2c7fb8")
        for _, row in df.iterrows():
            val = row.get("max_delta_t")
            label = row.get("max_delta_t_time")
            if label and isinstance(val, (int, float)) and math.isfinite(val):
                ax_t.annotate(
                    label,
                    (row["cycle_idx"], val),
                    textcoords="offset points",
                    xytext=(4, 4),
                    fontsize=7,
                    rotation=25,
                    color="#444444",
                )
        ax_t.set_ylabel("Max ΔT (°C)")
        ax_t.grid(True, linestyle="--", alpha=0.3)
    else:
        ax_t.text(0.5, 0.5, "Max ΔT unavailable", ha="center", va="center", fontsize=10)
        ax_t.set_axis_off()

    ax_v.set_title("Max ΔV trajectory")
    ax_t.set_title("Max ΔT trajectory")
    ax_t.set_xlabel("Cycle index")
    fig.tight_layout()
    assets["chart"] = _fig_to_data_uri(fig)

    display_df = pd.DataFrame({
        "Cycle": df["cycle_idx"],
        "Test Time": df["test_time_fmt"],
        "Max ΔV (V)": df["max_delta_v"].astype(float).round(4),
        "ΔV Time": df["max_delta_v_time"].fillna("").astype(str),
        "Max ΔT (°C)": df["max_delta_t"].astype(float).round(4),
        "ΔT Time": df["max_delta_t_time"].fillna("").astype(str),
    })
    assets["table"] = display_df
    return assets


def make_charge_end_hot_assets(cycle_meta: pd.DataFrame) -> Dict[str, Any]:
    """Plot charge-end max-V cell temp/voltage trend; use time labels on cycle index."""
    assets: Dict[str, Any] = {}
    if cycle_meta is None or cycle_meta.empty:
        return assets
    needed = {"cycle_idx", "charge_end_hot_temp", "charge_end_hot_voltage"}
    if not needed.issubset(cycle_meta.columns):
        return assets

    df = cycle_meta.copy().sort_values("cycle_idx").reset_index(drop=True)
    df["cycle_idx"] = pd.to_numeric(df["cycle_idx"], errors="coerce")
    df = df.dropna(subset=["cycle_idx"])
    if df.empty:
        return assets
    df["cycle_idx"] = df["cycle_idx"].astype(int)
    df["charge_end_hot_temp"] = pd.to_numeric(df["charge_end_hot_temp"], errors="coerce")
    df["charge_end_hot_voltage"] = pd.to_numeric(df["charge_end_hot_voltage"], errors="coerce")

    # time labels (for x ticks)
    if "charge_end_time_fmt" in df.columns:
        time_labels = df["charge_end_time_fmt"].fillna("").astype(str).tolist()
    elif "charge_end_time" in df.columns:
        time_labels = pd.to_datetime(df["charge_end_time"], errors="coerce").dt.strftime("%Y-%m-%d %H:%M:%S").fillna("").tolist()
    elif "test_time_fmt" in df.columns:
        time_labels = df["test_time_fmt"].fillna("").astype(str).tolist()
    else:
        time_labels = ["" for _ in range(len(df))]

    for col in ("charge_end_hot_cell", "charge_end_hot_sensor"):
        if col not in df.columns:
            df[col] = ""
        else:
            df[col] = df[col].fillna("").astype(str)
    for col in ("charge_end_current", "charge_end_temp_t1", "charge_end_temp_t2", "charge_end_temp_t3"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    x = df["cycle_idx"].to_numpy(dtype=int)
    temps = df["charge_end_hot_temp"].to_numpy(dtype=float)
    volts = df["charge_end_hot_voltage"].to_numpy(dtype=float)
    sensors = df["charge_end_hot_sensor"].tolist()
    cells = df["charge_end_hot_cell"].tolist()

    fig, ax1 = plt.subplots(figsize=(8.4, 4.6))
    palette = {"T1": "#d62728", "T2": "#ff7f0e", "T3": "#1f77b4"}
    colors = []
    for s in sensors:
        key = str(s).strip().upper()
        colors.append(palette.get(key, "#2ca02c"))

    if pd.notna(temps).any():
        ax1.plot(x, temps, color="#d62728", alpha=0.35, linewidth=1.2)
        ax1.scatter(x, temps, c=colors, s=54, edgecolors="#333333", linewidths=0.6, label="Charge-end max-V temp (°C)")
        for xi, tv, sensor, cell, v in zip(x, temps, sensors, cells, volts):
            if not (isinstance(tv, (int, float)) and math.isfinite(tv)):
                continue
            lbl_parts = []
            sensor_s = str(sensor).strip()
            if sensor_s:
                lbl_parts.append(f"{sensor_s} {tv:.2f}°C")
            cell_s = str(cell).strip()
            if cell_s:
                lbl_parts.append(f"cell {cell_s}")
            if isinstance(v, (int, float)) and math.isfinite(v):
                lbl_parts.append(f"{v:.3f}V")
            if lbl_parts:
                ax1.annotate(
                    "/".join(lbl_parts),
                    (xi, tv),
                    textcoords="offset points",
                    xytext=(4, 4),
                    fontsize=8,
                    rotation=18,
                    color="#444444",
                )
    ax1.set_xlabel("Cycle Index")
    ax1.set_ylabel("Temperature (°C)")
    ax1.grid(True, linestyle="--", alpha=0.3)

    ax2 = None
    if pd.notna(volts).any():
        ax2 = ax1.twinx()
        ax2.plot(x, volts, color="#1f77b4", marker="s", linewidth=1.4, label="Voltage (V)")
        ax2.set_ylabel("Voltage (V)")
    handles1, labels1 = ax1.get_legend_handles_labels()
    handles2, labels2 = ax2.get_legend_handles_labels() if ax2 else ([], [])
    if handles1 or handles2:
        ax1.legend(handles1 + handles2, labels1 + labels2, loc="best")
    try:
        ax1.set_xticks(x)
        if any(lbl.strip() for lbl in time_labels):
            ax1.set_xticklabels(time_labels, rotation=30, ha="right")
    except Exception:
        pass
    fig.tight_layout()
    assets["chart"] = _fig_to_data_uri(fig)

    display_cols: List[str] = []
    ordered = [
        "cycle_idx",
        "charge_end_time_fmt" if "charge_end_time_fmt" in df.columns else None,
        "test_time_fmt" if "test_time_fmt" in df.columns else None,
        "charge_end_hot_cell",
        "charge_end_hot_sensor",
        "charge_end_hot_temp",
        "charge_end_hot_voltage",
        "charge_end_current" if "charge_end_current" in df.columns else None,
        "charge_end_temp_t1" if "charge_end_temp_t1" in df.columns else None,
        "charge_end_temp_t2" if "charge_end_temp_t2" in df.columns else None,
        "charge_end_temp_t3" if "charge_end_temp_t3" in df.columns else None,
    ]
    for c in ordered:
        if c and c in df.columns:
            display_cols.append(c)
    if display_cols:
        table_df = df[display_cols].copy()
        rename_map = {
            "cycle_idx": "Cycle",
            "charge_end_time_fmt": "Charge End Time",
            "test_time_fmt": "Test Time",
            "charge_end_hot_cell": "Max-V Cell",
            "charge_end_hot_sensor": "Sensor",
            "charge_end_hot_temp": "Temp (°C)",
            "charge_end_hot_voltage": "Voltage (V)",
            "charge_end_current": "Current (A)",
            "charge_end_temp_t1": "Temp T1 (°C)",
            "charge_end_temp_t2": "Temp T2 (°C)",
            "charge_end_temp_t3": "Temp T3 (°C)",
        }
        table_df = table_df.rename(columns={k: v for k, v in rename_map.items() if k in table_df.columns})
        for col in ["Temp (°C)", "Voltage (V)", "Current (A)", "Temp T1 (°C)", "Temp T2 (°C)", "Temp T3 (°C)"]:
            if col in table_df.columns:
                table_df[col] = pd.to_numeric(table_df[col], errors="coerce").round(2 if "Temp" in col or "Current" in col else 3)
        assets["table"] = table_df

    return assets

def make_hybrid_soc_assets(cyc: pd.DataFrame, cycle_meta: pd.DataFrame) -> Dict[str, Any]:
    assets: Dict[str, Any] = {}
    if cyc is None or cyc.empty or "discharge_hsoc_raw" not in cyc.columns:
        return assets
    df = cyc[["cycle_idx", "cell", "discharge_hsoc_raw", "discharge_end_time"]].copy()
    df["discharge_hsoc_raw"] = pd.to_numeric(df["discharge_hsoc_raw"], errors="coerce")
    df = df.dropna(subset=["discharge_hsoc_raw"])
    if df.empty:
        return assets

    time_map: Dict[int, Optional[pd.Timestamp]] = {}
    if isinstance(cycle_meta, pd.DataFrame) and not cycle_meta.empty and "cycle_idx" in cycle_meta.columns:
        for _, row in cycle_meta.iterrows():
            try:
                cidx = int(row.get("cycle_idx"))
            except Exception:
                continue
            t = row.get("discharge_end_time")
            if t is None or (isinstance(t, float) and math.isnan(t)):
                t = row.get("test_time")
            t_parsed = pd.to_datetime(t, errors="coerce")
            time_map[cidx] = t_parsed if t_parsed is not None else pd.NaT

    df["cycle_idx"] = df["cycle_idx"].astype(int)
    df["cycle_time"] = df["cycle_idx"].map(time_map)
    df["cycle_time"] = pd.to_datetime(df["cycle_time"], errors="coerce")
    use_time_axis = df["cycle_time"].notna().all() and df["cycle_time"].notna().any()

    cycle_stats = df.groupby("cycle_idx")["discharge_hsoc_raw"].agg(
        count="count",
        std="std",
        soc_min="min",
        soc_max="max",
    ).reset_index()
    cycle_stats["soc_range"] = cycle_stats["soc_max"] - cycle_stats["soc_min"]
    cycle_stats["time"] = cycle_stats["cycle_idx"].map(time_map)
    cycle_stats["time"] = pd.to_datetime(cycle_stats["time"], errors="coerce")
    cycle_stats["time_fmt"] = cycle_stats["time"].apply(_format_time_label)

    if not cycle_stats[["std", "soc_range"]].dropna(how="all").empty:
        fig1, ax1 = plt.subplots(figsize=(8.6, 4.6))
        x_vals = cycle_stats["time"] if use_time_axis else cycle_stats["cycle_idx"]
        ax1.plot(x_vals, cycle_stats["std"], marker="o", linewidth=1.6, label="Std")
        ax1.plot(x_vals, cycle_stats["soc_range"], marker="s", linewidth=1.6, label="Range")
        ax1.set_ylabel("Hybrid SOC (%)")
        ax1.set_xlabel("Discharge end time" if use_time_axis else "Cycle index")
        ax1.set_title("Hybrid SOC variation (std/range)")
        ax1.grid(True, linestyle="--", alpha=0.3)
        if use_time_axis:
            ax1.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d\n%H:%M"))
            fig1.autofmt_xdate()
        else:
            ax1.set_xticks(cycle_stats["cycle_idx"])
        ax1.legend()
        fig1.tight_layout()
        assets["std_range_plot"] = _fig_to_data_uri(fig1)

    df["x_val"] = df["cycle_time"] if use_time_axis else df["cycle_idx"]
    if not df.empty:
        fig2, ax2 = plt.subplots(figsize=(9.2, 5.4))
        for cell, g in df.groupby("cell"):
            g_sorted = g.sort_values("x_val")
            ax2.plot(g_sorted["x_val"], g_sorted["discharge_hsoc_raw"], marker="o", linewidth=1.0, alpha=0.35)

        extremes = []
        for cycle_idx, g_cycle in df.groupby("cycle_idx"):
            g_valid = g_cycle.dropna(subset=["discharge_hsoc_raw"])
            if g_valid.empty:
                continue
            g_sorted = g_valid.sort_values("discharge_hsoc_raw")
            min_row = g_sorted.iloc[0]
            max_row = g_sorted.iloc[-1]
            extremes.append(("min", min_row))
            extremes.append(("max", max_row))
        for kind, row in extremes:
            color = "#1f77b4" if kind == "min" else "#d62728"
            label = f"{'Min' if kind=='min' else 'Max'} C{int(row['cell'])}"
            ax2.scatter(row["x_val"], row["discharge_hsoc_raw"], color=color, zorder=4, s=50)
            ax2.annotate(
                f"{label}: {row['discharge_hsoc_raw']:.2f}",
                (row["x_val"], row["discharge_hsoc_raw"]),
                textcoords="offset points",
                xytext=(4, 6 if kind == 'max' else -10),
                fontsize=8,
                color=color,
            )

        ax2.set_ylabel("Hybrid SOC (%)")
        ax2.set_xlabel("Discharge end time" if use_time_axis else "Cycle index")
        ax2.set_title("Hybrid SOC per cell across cycles (with per-cycle min/max)")
        ax2.grid(True, linestyle="--", alpha=0.3)
        if use_time_axis:
            ax2.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d\n%H:%M"))
            fig2.autofmt_xdate()
        else:
            ax2.set_xticks(sorted(df["cycle_idx"].unique()))
        fig2.tight_layout()
        assets["all_cells_plot"] = _fig_to_data_uri(fig2)

    assets["per_cycle_table"] = cycle_stats
    return assets

# ------------------ Reporting ------------------
def write_report(
    outdir,
    feat_raw,
    clustered,
    temp_assets,
    cyc,
    per_cycle_df,
    stability_df,
    unstable_df,
    cycle_plots,
    delta_trend_assets,
    charge_end_hot_assets,
    hybrid_soc_assets,
    global_voltage_plot,
    cluster_voltage_plots,
    stability_metrics,
    cycle_summary_df,
    cycle_kpi_charts,
    change_stats_df,
    rack_images,
    structure_info,
    convergence_artifacts,
    most_outlier_cells=None,
    potential_abnormal_cells=None,
    convergence_artifacts_removed=None,
    cluster_slope_compare=None,
    excluded_cells_effect=None,
    stable_scatter_uri=None,
    first_cycle_plot_uri=None,
    latest_cycle_plot_uri=None,
    middle_cycle_plot_uri=None,
    middle_cycle_plot_uri_early=None,
    middle_cycle_plot_uri_late=None,
    first_cycle_plot_uri_loose=None,
    middle_cycle_plot_uri_loose=None,
    middle_cycle_plot_uri_early_loose=None,
    middle_cycle_plot_uri_late_loose=None,
    latest_cycle_plot_uri_loose=None,
    first_cycle_plot_uri_voltage_only=None,
    latest_cycle_plot_uri_voltage_only=None,
    stable_scatter_uri_voltage_only=None,
    stability_df_voltage_only=None,
    stability_metrics_voltage_only=None,
    per_cycle_df_voltage_only=None,
    rack_images_voltage_only=None,
    pack_std_compare_uri=None,
):
    import html
    total_cycles = int(cyc["cycle_idx"].nunique())
    total_cells = int(feat_raw["cell"].nunique())
    p_kruskal = temp_assets.get("p_kruskal", np.nan)
    rho = temp_assets.get("rho", np.nan)
    p_spear = temp_assets.get("p_spear", np.nan)
    flagged_outliers = []
    if most_outlier_cells is not None and not most_outlier_cells.empty:
        try:
            flagged_outliers = [int(c) for c in most_outlier_cells.loc[most_outlier_cells.get("suggest_exclude") == True, "cell"].tolist()]
        except Exception:
            flagged_outliers = []
    outlier_trend_info = {}
    if most_outlier_cells is not None and not most_outlier_cells.empty and "cell" in most_outlier_cells.columns:
        try:
            df_rank = most_outlier_cells.copy()
            if "trend_rank" not in df_rank.columns and "trend_slope_absdev" in df_rank.columns:
                df_rank["trend_rank"] = df_rank["trend_slope_absdev"].rank(method="min").astype(int)
                df_rank["trend_band"] = df_rank["trend_rank"].apply(
                    lambda r: "Strong" if r <= 15 else ("Moderate" if r <= 30 else ("Weak" if r <= 50 else "None"))
                )
            for _, row in df_rank.iterrows():
                cid = int(row.get("cell"))
                rank_val = row.get("trend_rank")
                band_val = row.get("trend_band")
                outlier_trend_info[cid] = (rank_val, band_val)
        except Exception:
            outlier_trend_info = {}
    flagged_potential = []
    if potential_abnormal_cells is not None and not potential_abnormal_cells.empty:
        try:
            flagged_potential = [int(c) for c in potential_abnormal_cells.loc[potential_abnormal_cells.get("suggest_exclude") == True, "cell"].tolist()]
        except Exception:
            flagged_potential = []

    parts = []
    parts.append("<!doctype html><meta charset='utf-8'><title>Cell Voltage Cluster Stability Report</title>")
    parts.append("<style>body{font-family:system-ui,Segoe UI,Roboto,Arial,sans-serif;margin:20px;line-height:1.55} table{border-collapse:collapse;margin:10px 0} td,th{border:1px solid #ddd;padding:6px 8px} h2{margin-top:22px} .note{color:#666;font-size:13px}</style>")
    parts.append("<h1>Cell Voltage Cluster Stability (cycle-by-cycle clustering)</h1>")
    parts.append("<p><b>Method overview:</b> we first fit global KMeans centroids from cross-cycle discharge/charge means (sorted by discharge voltage), then cluster each cycle using those centroids as anchors to reduce drift from noise. Majority voting across cycles yields the <b>stable cluster</b> for each cell; cells that frequently jump clusters are marked <b>unstable</b>. We then relate the stable clusters to temperature and rack structure, plus evaluate convergence and trend anomalies.</p>")

    # Quick look
    parts.append("<h2 id='quick'>Quick look</h2>")
    small_cluster_cells_map: Dict[int, List[int]] = {}
    if isinstance(stability_df, pd.DataFrame) and not stability_df.empty and "is_small_cluster" in stability_df.columns:
        df_small = stability_df[(stability_df["is_small_cluster"] == 1) & (stability_df["final_cluster"] >= 0)]
        for cl, g in df_small.groupby("final_cluster"):
            try:
                small_cluster_cells_map[int(cl)] = sorted(g["cell"].astype(int).tolist())
            except Exception:
                small_cluster_cells_map[int(cl)] = []
    quick_items: List[str] = []
    score_q = stability_metrics.get("overall_stability_score", float("nan")) if stability_metrics else np.nan
    stable_count_q = stability_metrics.get("stable_majority_count", 0) if stability_metrics else 0
    total_cells_q = total_cells
    small_clusters_q = stability_metrics.get("small_clusters", []) if stability_metrics else []
    small_thr_q = stability_metrics.get("small_cluster_threshold", SMALL_CLUSTER_MAX_SIZE) if stability_metrics else SMALL_CLUSTER_MAX_SIZE
    excl_cycles_q = stability_metrics.get("excluded_cycles", []) if stability_metrics else []
    if np.isfinite(score_q):
        excl_str = ", ".join(map(str, excl_cycles_q)) if excl_cycles_q else "none"
        quick_items.append(f"Stability score ≈ {score_q:.4f}; stable cells {stable_count_q}/{total_cells_q}; excluded abnormal cycles: {excl_str}")
    if small_clusters_q:
        desc_list = []
        for item in small_clusters_q:
            cl = item.get("cluster")
            size = item.get("size")
            cells = small_cluster_cells_map.get(int(cl), [])
            cell_str = ", ".join(map(str, cells)) if cells else "n/a"
            desc_list.append(f"Cluster {cl} (n={size}, cells: {cell_str})")
        desc_small = "; ".join(desc_list)
        quick_items.append(f"Small/rare clusters (size ≤ {small_thr_q}): {desc_small}")
    outlier_trend_info = {}
    if most_outlier_cells is not None and not most_outlier_cells.empty and "cell" in most_outlier_cells.columns:
        try:
            df_rank = most_outlier_cells.copy()
            if "trend_rank" not in df_rank.columns and "trend_slope_absdev" in df_rank.columns:
                df_rank["trend_rank"] = df_rank["trend_slope_absdev"].rank(method="min").astype(int)
                df_rank["trend_band"] = df_rank["trend_rank"].apply(
                    lambda r: "Strong" if r <= 15 else ("Moderate" if r <= 30 else ("Weak" if r <= 50 else "None"))
                )
            for _, row in df_rank.iterrows():
                cid = int(row.get("cell"))
                rank_val = row.get("trend_rank")
                band_val = row.get("trend_band")
                outlier_trend_info[cid] = (rank_val, band_val)
        except Exception:
            outlier_trend_info = {}
    if flagged_outliers:
        detail_list = []
        for c in flagged_outliers:
            desc = str(c)
            if c in outlier_trend_info:
                rank_val, band_val = outlier_trend_info.get(c, (None, None))
                if pd.notna(rank_val) or pd.notna(band_val):
                    band_str = str(band_val) if pd.notna(band_val) else "unknown"
                    if pd.notna(rank_val):
                        desc = f"{c} (trend rank {int(rank_val)}, {band_str})"
                    else:
                        desc = f"{c} ({band_str})"
            detail_list.append(desc)
        quick_items.append(f"Recommended check (single-cycle deviation/std drop): {', '.join(detail_list)}")
    if flagged_potential:
        quick_items.append(f"Recommended check (convergence-slope improvement): {', '.join(map(str, flagged_potential))}")
    if stability_metrics:
        improved = stability_metrics.get("cluster_slope_improved")
        total_cmp = stability_metrics.get("cluster_slope_total")
        max_delta = stability_metrics.get("max_slope_delta_mV", np.nan)
        if improved is not None and total_cmp:
            quick_items.append(f"After excluding convergence-improvement cells: slope improved in {improved}/{total_cmp} clusters; max slope drop ≈ {max_delta:.3f} mV/cycle")
    quick_items.append(
        "Navigation: "
        "<a href='#sec0'>Efficiency & energy</a> · "
        "<a href='#sec1'>Trend area (convergence improving?)</a> · "
        "<a href='#sec2'>Cycle clustering overview</a> · "
        "<a href='#sec3'>Association analysis</a> · "
        "<a href='#sec4'>Deep-dive anomalies</a> · "
        "<a href='#sec5'>Data details</a>"
    )
    parts.append("<ul>" + "".join([f"<li>{item}</li>" for item in quick_items]) + "</ul>")

    if cycle_kpi_charts:
        parts.append("<h2 id='sec0'>0) Efficiency & energy trends</h2>")
        parts.append("<p>Summary.xlsx pack-level metrics: capacity/energy efficiency, average temperature, discharge energy/capacity and charge capacity/charge-average temperature.</p>")
        uri_eff = cycle_kpi_charts.get("efficiency")
        if uri_eff:
            parts.append(f"<p><img src='{uri_eff}' style='max-width:780px'></p>")
        uri_dis = cycle_kpi_charts.get("discharge")
        if uri_dis:
            parts.append(f"<p><img src='{uri_dis}' style='max-width:780px'></p>")
        uri_ct = cycle_kpi_charts.get("charge_temp_capacity")
        if uri_ct:
            parts.append(f"<p><img src='{uri_ct}' style='max-width:780px'></p>")
        uri_sys = cycle_kpi_charts.get("system_efficiency_meter")
        uri_loss = cycle_kpi_charts.get("system_loss_aux")
        if uri_sys or uri_loss:
            parts.append("<p><b>System efficiency (meter):</b> System EE (line) with AC charge/discharge (bars); System Loss (bar) with Aux % of Loss and Aux Total (lines).</p>")
            if uri_sys:
                parts.append(f"<p><img src='{uri_sys}' style='max-width:780px'></p>")
            if uri_loss:
                parts.append(f"<p><img src='{uri_loss}' style='max-width:780px'></p>")

    # Trend area
    parts.append("<h2 id='sec1'>1) Trend area</h2>")
    pack_std_plot_uri = convergence_artifacts.get("pack_std_plot") if isinstance(convergence_artifacts, dict) else None
    if pack_std_plot_uri:
        parts.append("<p><b>Pack std vs cycle:</b></p>")
        parts.append(f"<p><img src='{pack_std_plot_uri}' style='max-width:720px'></p>")
    std_plot_uri = convergence_artifacts.get("std_plot") if isinstance(convergence_artifacts, dict) else None
    if std_plot_uri:
        parts.append("<p><b>Cluster std vs cycle:</b></p>")
        parts.append(f"<p><img src='{std_plot_uri}' style='max-width:720px'></p>")
    if global_voltage_plot:
        parts.append("<p><b>Voltage trend overview:</b></p>")
        parts.append(f"<p><img src='{global_voltage_plot['data_uri']}' alt='{html.escape(global_voltage_plot['title'])}' style='max-width:720px'></p>")
    if not (pack_std_plot_uri or std_plot_uri or global_voltage_plot):
        parts.append("<p>No trend charts are available (insufficient data).</p>")

    parts.append("<h2 id='sec2'>2) Cycle clustering overview</h2>")
    if not per_cycle_df.empty and per_cycle_df["cluster_rank"].notna().any():
        k_used = int(per_cycle_df["cluster_rank"].max()) + 1
    else:
        k_used = "N/A"
    parts.append(f"<p>Processed {total_cycles} cycles covering {total_cells} cells; clusters per cycle k = {k_used}.</p>")
    if stability_metrics:
        score = stability_metrics.get("overall_stability_score", float("nan"))
        mean_switch = stability_metrics.get("mean_switch_count", float("nan"))
        frac_stable = stability_metrics.get("fraction_completely_stable", float("nan"))
        excluded_cycles = stability_metrics.get("excluded_cycles", [])
        parts.append("<p><b>Overall stability score:</b> {:.4f} (mean stable_ratio across all cells); fraction fully stable {:.1%}; mean switch count {:.2f}.</p>".format(
            score if np.isfinite(score) else float("nan"),
            frac_stable if np.isfinite(frac_stable) else float("nan"),
            mean_switch if np.isfinite(mean_switch) else float("nan"),
        ))
        if excluded_cycles:
            parts.append(f"<p class='note'>Excluded abnormal cycles: {', '.join(map(str, excluded_cycles))} (cluster change ratio between adjacent cycles >= {stability_metrics.get('abnormal_threshold','?')}).</p>")
            if change_stats_df is not None and not change_stats_df.empty:
                reason_df = change_stats_df[change_stats_df["cycle_idx"].isin(excluded_cycles)]
                if not reason_df.empty:
                    parts.append("<p><b>Cluster change ratios for abnormal cycles:</b></p>")
                    parts.append(reason_df.to_html(index=False))
        stable_count = stability_metrics.get("stable_majority_count", 0)
        threshold_val = stability_metrics.get("stable_threshold", stability_metrics.get("majority_threshold", DEFAULT_STABLE_THRESHOLD))
        parts.append(f"<p><b>Final cluster decision:</b> {stable_count}/{total_cells} cells meet the stable-ratio threshold >= {threshold_val:.2f}; the remainder are marked cluster-unstable.</p>")
        small_clusters = stability_metrics.get("small_clusters", [])
        if small_clusters:
            thr_small = stability_metrics.get("small_cluster_threshold", SMALL_CLUSTER_MAX_SIZE)
            desc = "; ".join([f"Cluster {item['cluster']} (n={item['size']})" for item in small_clusters])
            parts.append(f"<p class='note'><b>Small/rare clusters:</b> {desc} (cluster size <= {thr_small} is treated as anomalously small).</p>")

    parts.append("<p class='note'>Full stability table: <a href='#data-stability-table'>see section 5.4</a>. Global centroids and cycle×cluster examples: <a href='#data-global-centers'>5.2</a> / <a href='#data-cycle-summary'>5.3</a>.</p>")
    # Scatter comparisons: first vs latest cycle (common axes), stable scatter, rack layout
    parts.append("<h3>2.1) Cluster scatter highlights</h3>")
    if first_cycle_plot_uri and latest_cycle_plot_uri:
        arrow_div = "<div style='padding:0 4px;font-size:16px;color:#444;align-self:center;'>→</div>"
        def _block(uri, label):
            return f"<div style='flex:1 1 240px;max-width:280px;text-align:center;'><div><b>{label}</b></div><img src='{uri}' style='width:100%;max-width:280px;height:auto;'></div>"
        labels_unified = [
            ("First", first_cycle_plot_uri),
            ("Early-mid", middle_cycle_plot_uri_early),
            ("Middle", middle_cycle_plot_uri),
            ("Late-mid", middle_cycle_plot_uri_late),
            ("Latest", latest_cycle_plot_uri),
        ]
        blocks = [_block(uri, lbl) for lbl, uri in labels_unified if uri]
        if blocks:
            parts.append(
                "<p><b>First / middle / latest cycle scatter (per-cycle clustering, unified scale):</b></p>"
                "<div style='display:flex;gap:4px;align-items:center;flex-wrap:wrap;justify-content:flex-start;max-width:1400px;'>"
                + f"{arrow_div}".join(blocks)
                + "</div>"
            )
        if first_cycle_plot_uri_loose or latest_cycle_plot_uri_loose:
            labels_loose = [
                ("First", first_cycle_plot_uri_loose),
                ("Early-mid", middle_cycle_plot_uri_early_loose),
                ("Middle", middle_cycle_plot_uri_loose),
                ("Late-mid", middle_cycle_plot_uri_late_loose),
                ("Latest", latest_cycle_plot_uri_loose),
            ]
            blocks_loose = [_block(uri, lbl) for lbl, uri in labels_loose if uri]
            if blocks_loose:
                parts.append(
                    "<p><b>First / middle / latest cycle scatter (per-cycle clustering, auto-scale per cycle):</b></p>"
                    "<div style='display:flex;gap:4px;align-items:center;flex-wrap:wrap;justify-content:flex-start;max-width:1400px;'>"
                    + f"{arrow_div}".join(blocks_loose)
                    + "</div>"
                )
    else:
        if first_cycle_plot_uri:
            parts.append("<p><b>First-cycle scatter (per-cycle clustering):</b></p>")
            parts.append(f"<p><img src='{first_cycle_plot_uri}' style='max-width:720px'></p>")
        if latest_cycle_plot_uri:
            parts.append("<p><b>Latest-cycle scatter (per-cycle clustering):</b></p>")
            parts.append(f"<p><img src='{latest_cycle_plot_uri}' style='max-width:720px'></p>")
    if stable_scatter_uri:
        parts.append("<p><b>Discharge vs charge (colored by stable clusters):</b></p>")
        parts.append(f"<p><img src='{stable_scatter_uri}' style='max-width:720px'></p>")
    if isinstance(rack_images, dict):
        uri_rack_cluster = rack_images.get("clusters")
        uri_rack_temp = rack_images.get("temp")
        if uri_rack_cluster or uri_rack_temp:
            block = "<p><b>Rack layout (side-by-side for comparison):</b></p><div style='display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap;justify-content:flex-start;max-width:760px;'>"
            if uri_rack_cluster:
                block += f"<div style='flex:1 1 340px;max-width:360px;text-align:center;'><div><b>Cluster coloring</b></div><img src='{uri_rack_cluster}' style='width:100%;max-width:340px;height:auto;'></div>"
            if uri_rack_temp:
                block += f"<div style='flex:1 1 340px;max-width:360px;text-align:center;'><div><b>Temperature shading</b></div><img src='{uri_rack_temp}' style='width:100%;max-width:340px;height:auto;'></div>"
            block += "</div>"
            parts.append(block)

    if not unstable_df.empty:
        parts.append("<p><b>Cluster-unstable cells (below the stable-ratio threshold):</b></p>")
        cols2 = ["cell","stable_ratio","switch_count","switch_count_raw","unique_clusters","cluster_sequence"]
        parts.append(unstable_df.sort_values(["stable_ratio","switch_count"], ascending=[True, False])[cols2].head(50).to_html(index=False))
    else:
        parts.append("<p>All cells remained within a single cluster across observed cycles.</p>")

    parts.append("<h2 id='sec3'>3) Temperature / structural correspondence</h2>")
    if np.isnan(p_kruskal):
        parts.append("<p>Temperature statistics are unavailable (insufficient clusters or missing data).</p>")
    else:
        parts.append(f"<p>Kruskal test (cluster T2 mean differences) p = {p_kruskal:.4g}; Spearman correlation (T2 mean vs discharge mean) rho = {rho:.3f}, p = {p_spear:.3g}.</p>")
    for key in ("box", "scatter"):
        uri = temp_assets.get(key)
        if uri:
            parts.append(f"<p><img src='{uri}' style='max-width:720px'></p>")
    uri_rack_cluster = rack_images.get("clusters") if isinstance(rack_images, dict) else None
    uri_rack_temp = rack_images.get("temp") if isinstance(rack_images, dict) else None
    if uri_rack_cluster or uri_rack_temp:
        block = "<p><b>Rack layout (side-by-side for comparison):</b></p><div style='display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap;justify-content:flex-start;max-width:760px;'>"
        if uri_rack_cluster:
            block += f"<div style='flex:1 1 340px;max-width:360px;text-align:center;'><div><b>Cluster coloring</b></div><img src='{uri_rack_cluster}' style='width:100%;max-width:340px;height:auto;'></div>"
        if uri_rack_temp:
            block += f"<div style='flex:1 1 340px;max-width:360px;text-align:center;'><div><b>Temperature shading</b></div><img src='{uri_rack_temp}' style='width:100%;max-width:340px;height:auto;'></div>"
        block += "</div>"
        parts.append(block)
    has_structure = False
    if structure_info["tab_col"].size or structure_info["tab_row"].size:
        has_structure = True
    if has_structure:
        parts.append("<p class='note'>Contingency tables for cluster vs rack structure are moved to the data section: see <a href='#data-structure'>5.12</a>.</p>")

    parts.append("<h2 id='sec4'>4) Deep-dive anomalies</h2>")
    parts.append("<h3>4.0) Convergence / trend anomalies</h3>")
    trend_examples_uri = convergence_artifacts.get("trend_examples")
    if trend_examples_uri:
        parts.append("<p><b>Per-cluster |dev| trend examples:</b></p>")
        parts.append(f"<p><img src='{trend_examples_uri}' style='max-width:720px'></p>")
    pack_trend_examples_uri = convergence_artifacts.get("pack_trend_examples")
    if pack_trend_examples_uri:
        parts.append("<p><b>Pack-level |dev| trend examples:</b></p>")
        parts.append(f"<p><img src='{pack_trend_examples_uri}' style='max-width:720px'></p>")
    pack_std_slope = convergence_artifacts.get("pack_std_slope")
    if pack_std_slope is not None and np.isfinite(pack_std_slope):
        parts.append(f"<p>Pack std slope ≈ {pack_std_slope:.4g} V/cycle (positive = divergence, negative = convergence).</p>")
    parts.append("<p class='note'>|dev| uses |cell voltage − cluster (or pack) median| to highlight drift patterns.</p>")

    sec5_start = len(parts)
    parts.append("<h2 id='sec5'>5) Detailed data (index)</h2>")
    parts.append("<p class='note'>Long tables and secondary charts. Use the links to jump to full detail.</p>")
    if stability_metrics:
        metrics_table = pd.DataFrame([stability_metrics]).T.reset_index()
        metrics_table.columns = ["metric", "value"]
        metrics_table["value"] = metrics_table["value"].apply(
            lambda x: ", ".join(map(str, x)) if isinstance(x, (list, tuple)) else x
        )
        parts.append("<h3 id='data-metrics'>5.1 Metrics summary</h3>")
        parts.append(metrics_table.to_html(index=False))
    if stability_metrics.get("global_centers") is not None:
        centers_df = stability_metrics["global_centers"]
        parts.append("<h3 id='data-global-centers'>5.2 Global centroids (discharge/charge means)</h3>")
        parts.append(centers_df.round(4).to_html(index=True))
    if cycle_summary_df is not None and not cycle_summary_df.empty:
        parts.append("<h3 id='data-cycle-summary'>5.3 Cycle × cluster stats (sample)</h3>")
        ok_rows = cycle_summary_df[cycle_summary_df["status"]=="ok"]
        if not ok_rows.empty:
            parts.append(ok_rows.sort_values(["cycle_idx","cluster_rank"]).head(12).to_html(index=False))
        skipped = cycle_summary_df[cycle_summary_df["status"]!="ok"]
        if not skipped.empty:
            parts.append("<p class='note'>Cycles below had insufficient data or failed clustering:</p>")
            parts.append(skipped.head(10).to_html(index=False))
    merged = pd.merge(feat_raw, clustered[["cell","cluster","stable_ratio","switch_count","is_stable_majority","is_small_cluster"]], on="cell", how="left")
    show_cols = ["cell","cluster","is_small_cluster","is_stable_majority","stable_ratio","switch_count","discharge_raw_mean","charge_raw_mean","T2_avg_mean","n_cycles"]
    merged["is_stable_majority"] = merged["is_stable_majority"].map({1:"Yes",0:"No"})
    if "is_small_cluster" in merged.columns:
        merged["is_small_cluster"] = merged["is_small_cluster"].map({1:"Yes",0:"No"})
    parts.append("<h3 id='data-stability-table'>5.4 Stability table (first 50 rows)</h3>")
    parts.append(merged[show_cols].sort_values(["cluster","cell"]).head(50).to_html(index=False))
    parts.append(
        "<p class='note'><b>Column reference:</b></p>"
        "<ul>"
        "<li><code>cell</code>: Cell identifier.</li>"
        "<li><code>cluster</code>: Final cluster assignment (-1 when the cell is marked unstable).</li>"
        "<li><code>is_small_cluster</code>: Whether the assigned cluster size <= threshold.</li>"
        "<li><code>is_stable_majority</code>: Whether the cell satisfies the stable-ratio threshold.</li>"
        "<li><code>stable_ratio</code>: Share of cycles in which the cell stayed within its dominant cluster.</li>"
        "<li><code>switch_count</code>: Cluster changes after sequence smoothing (lower implies greater stability).</li>"
        "<li><code>discharge_raw_mean</code>: Mean discharge cutoff voltage across observed cycles (V).</li>"
        "<li><code>charge_raw_mean</code>: Mean charge cutoff voltage across observed cycles (V).</li>"
        "<li><code>T2_avg_mean</code>: Mean T2 temperature reported for the cell (°C).</li>"
        "<li><code>n_cycles</code>: Number of cycles that contributed valid data for the cell.</li>"
        "</ul>"
    )
    slopes_cell_df = convergence_artifacts.get("slopes_cell")
    if slopes_cell_df is not None and not slopes_cell_df.empty:
        parts.append("<h3 id='data-slopes'>5.5 Trend slopes</h3>")
        parts.append("<p><b>Top cells by |dev| trend slope:</b></p>")
        parts.append(slopes_cell_df.sort_values("trend_slope_absdev", ascending=False).head(30).to_html(index=False))
        parts.append(
            "<p class='note'><b>Trend columns:</b></p>"
            "<ul>"
            "<li><code>trend_slope_absdev</code>: Linear slope of |cell voltage − cluster median| versus cycle index (&gt;0 indicates divergence).</li>"
            "<li><code>n_points</code>: Number of cycle measurements included in the slope regression.</li>"
            "<li><code>trend_outlier</code>: 1 when the slope falls within the top 15% (flagged as a drifting cell).</li>"
            "</ul>"
        )
    pack_slopes_df = convergence_artifacts.get("pack_slopes_cell")
    if pack_slopes_df is not None and not pack_slopes_df.empty:
        parts.append("<p><b>Pack |dev| trend slopes:</b></p>")
        parts.append(pack_slopes_df.sort_values("trend_slope_absdev", ascending=False).head(30).to_html(index=False))
        parts.append(
            "<p class='note'>Pack |dev| uses |cell voltage − pack median|; the same slope interpretation applies.</p>"
        )
    slopes_cluster_df = convergence_artifacts.get("slopes_cluster")
    if slopes_cluster_df is not None and not slopes_cluster_df.empty:
        parts.append("<p><b>Cluster-level std slopes:</b></p>")
        parts.append(slopes_cluster_df.to_html(index=False))

    if delta_trend_assets:
        parts.append("<h3 id='data-dvdt'>5.6 ΔV / ΔT peak trends</h3>")
        chart_uri = delta_trend_assets.get("chart")
        if chart_uri:
            parts.append(f"<p><img src='{chart_uri}' style='max-width:760px'></p>")
        table_df = delta_trend_assets.get("table")
        if isinstance(table_df, pd.DataFrame) and not table_df.empty:
            parts.append("<p><b>Peak table:</b></p>")
            parts.append(table_df.to_html(index=False))

    if charge_end_hot_assets:
        parts.append("<h3 id='data-charge-hot'>5.7 Charge-end max-V temperature trend</h3>")
        chart_uri = charge_end_hot_assets.get("chart")
        if chart_uri:
            parts.append(f"<p><img src='{chart_uri}' style='max-width:760px'></p>")
        table_df = charge_end_hot_assets.get("table")
        if isinstance(table_df, pd.DataFrame) and not table_df.empty:
            parts.append("<p><b>Per-cycle detail:</b></p>")
            parts.append(table_df.to_html(index=False))

    if hybrid_soc_assets:
        parts.append("<h3 id='data-hsoc'>5.8 Hybrid SOC trends</h3>")
        if "excluded_zero_hsoc_cycles" in hybrid_soc_assets:
            cycles_zero = hybrid_soc_assets.get("excluded_zero_hsoc_cycles") or []
            if cycles_zero:
                parts.append(f"<p class='note'>Cycles with Hybrid SOC all zeros excluded: {', '.join(map(str, cycles_zero))} (values anomalously zero across cells).</p>")
        std_range_uri = hybrid_soc_assets.get("std_range_plot")
        if std_range_uri:
            parts.append("<p><b>Std / range vs cycle:</b></p>")
            parts.append(f"<p><img src='{std_range_uri}' style='max-width:760px'></p>")
        all_cells_uri = hybrid_soc_assets.get("all_cells_plot")
        if all_cells_uri:
            parts.append("<p><b>All cells Hybrid SOC across cycles:</b></p>")
            parts.append(f"<p><img src='{all_cells_uri}' style='max-width:820px'></p>")
        table_df = hybrid_soc_assets.get("per_cycle_table")
        if isinstance(table_df, pd.DataFrame) and not table_df.empty:
            display_cols = ["cycle_idx", "time_fmt", "std", "soc_range", "soc_min", "soc_max", "count"]
            disp = table_df.copy()
            disp["std"] = disp["std"].astype(float).round(3)
            disp["soc_range"] = disp["soc_range"].astype(float).round(3)
            disp["soc_min"] = disp["soc_min"].astype(float).round(3)
            disp["soc_max"] = disp["soc_max"].astype(float).round(3)
            disp = disp.rename(columns={
                "cycle_idx": "Cycle",
                "time_fmt": "Discharge end time",
                "std": "Std (%)",
                "soc_range": "Range (%)",
                "soc_min": "Min SOC (%)",
                "soc_max": "Max SOC (%)",
                "count": "Samples",
            })
            available = [c for c in display_cols if c in disp.columns]
            if available:
                parts.append("<p><b>Per-cycle Hybrid SOC stats:</b></p>")
                parts.append(disp[available].to_html(index=False))

    if global_voltage_plot:
        parts.append("<h3 id='data-global-voltage'>5.9 Voltage trend overview</h3>")
        parts.append(f"<p><img src='{global_voltage_plot['data_uri']}' alt='{html.escape(global_voltage_plot['title'])}' style='max-width:720px'></p>")
    if cluster_voltage_plots:
        parts.append("<h3 id='data-cluster-voltage'>5.10 Cluster voltage trends (per cycle)</h3>")
        for artifact in cluster_voltage_plots:
            parts.append(f"<p><img src='{artifact['data_uri']}' alt='{html.escape(artifact['title'])}' style='max-width:720px'></p>")

    if isinstance(stability_metrics_voltage_only, dict) and isinstance(per_cycle_df_voltage_only, pd.DataFrame):
        parts.append("<h3 id='data-voltage-only'>5.11 Voltage-only clustering (reference)</h3>")
        if not per_cycle_df_voltage_only.empty and per_cycle_df_voltage_only["cluster_rank"].notna().any():
            k_used_v = int(per_cycle_df_voltage_only["cluster_rank"].max()) + 1
        else:
            k_used_v = "N/A"
        score_v = stability_metrics_voltage_only.get("overall_stability_score", float("nan"))
        mean_switch_v = stability_metrics_voltage_only.get("mean_switch_count", float("nan"))
        frac_stable_v = stability_metrics_voltage_only.get("fraction_completely_stable", float("nan"))
        parts.append("<p>Without temperature features (k = {}): stability {:.4f}, fully single-cluster {:.1%}, mean switches {:.2f}.</p>".format(
            k_used_v,
            score_v if np.isfinite(score_v) else float("nan"),
            frac_stable_v if np.isfinite(frac_stable_v) else float("nan"),
            mean_switch_v if np.isfinite(mean_switch_v) else float("nan"),
        ))
        small_clusters_v = stability_metrics_voltage_only.get("small_clusters", [])
        if small_clusters_v:
            thr_small_v = stability_metrics_voltage_only.get("small_cluster_threshold", SMALL_CLUSTER_MAX_SIZE)
            desc_v = "; ".join([f"Cluster {item['cluster']} (n={item['size']})" for item in small_clusters_v])
            parts.append(f"<p class='note'><b>Small/rare clusters (voltage-only):</b> {desc_v} (size <= {thr_small_v}).</p>")
        if isinstance(stability_df_voltage_only, pd.DataFrame) and not stability_df_voltage_only.empty:
            cols_v = ["cell","final_cluster","stable_ratio","switch_count","cluster_sequence_smoothed","cluster_sequence"]
            show_v = [c for c in cols_v if c in stability_df_voltage_only.columns]
            parts.append("<p><b>Voltage-only stable clusters (first 50 rows):</b></p>")
            parts.append(stability_df_voltage_only[show_v].head(50).to_html(index=False))
        if first_cycle_plot_uri_voltage_only:
            parts.append("<p><b>Voltage-only: first-cycle scatter:</b></p>")
            parts.append(f"<p><img src='{first_cycle_plot_uri_voltage_only}' style='max-width:720px'></p>")
        if latest_cycle_plot_uri_voltage_only:
            parts.append("<p><b>Voltage-only: latest-cycle scatter:</b></p>")
            parts.append(f"<p><img src='{latest_cycle_plot_uri_voltage_only}' style='max-width:720px'></p>")
        if stable_scatter_uri_voltage_only:
            parts.append("<p><b>Voltage-only: stable-cluster scatter (discharge vs charge):</b></p>")
            parts.append(f"<p><img src='{stable_scatter_uri_voltage_only}' style='max-width:720px'></p>")
        if isinstance(rack_images_voltage_only, dict):
            uri_rack_v = rack_images_voltage_only.get("clusters")
            if uri_rack_v:
                parts.append("<p><b>Voltage-only cluster layout (rack):</b></p>")
                parts.append(f"<p><img src='{uri_rack_v}' style='max-width:720px'></p>")

    if structure_info["tab_col"].size or structure_info["tab_row"].size:
        parts.append("<h3 id='data-structure'>5.12 Contingency: cluster vs rack layout</h3>")
        parts.append("<p class='note'>Used to check whether clusters align with rack columns or top/bottom positions; smaller chi-square p-values indicate stronger association.</p>")
        if structure_info["tab_col"].size:
            parts.append("<p><b>Cluster × column:</b></p>")
            parts.append(structure_info["tab_col"].to_html())
            chi2_col = structure_info.get("chi2_col")
            if chi2_col:
                parts.append(f"<p class='note'>Chi-square (cluster vs column_group) chi2={chi2_col[0]:.3f}, p={chi2_col[1]:.5g}</p>")
        if structure_info["tab_row"].size:
            parts.append("<p><b>Cluster × top/bottom:</b></p>")
            parts.append(structure_info["tab_row"].to_html())
            chi2_row = structure_info.get("chi2_row")
            if chi2_row:
                parts.append(f"<p class='note'>Chi-square (cluster vs vertical_group) chi2={chi2_row[0]:.3f}, p={chi2_row[1]:.5g}</p>")

    if most_outlier_cells is not None and not most_outlier_cells.empty:
        parts.append("<h3 id='data-outlier'>5.13 Full most-outlier table & fields</h3>")
        available_cols = [c for c in [
            "rank","cell","cycles_observed","stable_ratio","mean_abs_dev_mV","p95_abs_dev_mV",
            "mean_std_drop_pos_mV","mean_std_rel_drop","std_drop_sig_ratio","high_z_ratio",
            "trend_slope_absdev","impact_score","suggest_exclude"
        ] if c in most_outlier_cells.columns]
        display_df = most_outlier_cells[available_cols].copy()
        rounding_map = {
            "stable_ratio": 3,
            "mean_abs_dev_mV": 3,
            "p95_abs_dev_mV": 3,
            "mean_std_drop_pos_mV": 3,
            "mean_std_rel_drop": 3,
            "std_drop_sig_ratio": 3,
            "high_z_ratio": 3,
            "trend_slope_absdev": 4,
            "impact_score": 3,
        }
        for col, decimals in rounding_map.items():
            if col in display_df.columns:
                display_df[col] = display_df[col].astype(float).round(decimals)
        if "suggest_exclude" in display_df.columns:
            display_df["suggest_exclude"] = display_df["suggest_exclude"].map({True: "Yes", False: "No"})
        parts.append(display_df.to_html(index=False))
        parts.append(
            "<p class='note'><b>Field reference:</b></p>"
            "<ul>"
            "<li><code>rank</code>: Sorted by outlier impact score.</li>"
            "<li><code>mean_abs_dev_mV</code> / <code>p95_abs_dev_mV</code>: Average and 95th percentile |voltage − cluster median| (mV).</li>"
            "<li><code>mean_std_drop_pos_mV</code>: Average positive std drop when the cell is removed (mV).</li>"
            "<li><code>std_drop_sig_ratio</code>: Share of cycles with significant std drop.</li>"
            "<li><code>high_z_ratio</code>: Share of cycles with z-score ≥ threshold.</li>"
            "<li><code>trend_slope_absdev</code>: Drift slope of |voltage − cluster median| vs cycle.</li>"
            "<li><code>impact_score</code>: Combined deviation + std-drop score.</li>"
            "<li><code>suggest_exclude</code>: Whether heuristics recommend investigation.</li>"
            "</ul>"
        )
    if potential_abnormal_cells is not None and not potential_abnormal_cells.empty:
        parts.append("<h3 id='data-potential'>5.14 Full potential-abnormal table & fields</h3>")
        available_cols = [c for c in [
            "rank","cell","cluster","cycles_observed","std_slope_per_cycle_all",
            "std_slope_per_cycle_excluded","slope_delta","slope_delta_mV",
            "mean_std_delta_mV","median_std_delta_mV","stable_ratio","suggest_exclude"
        ] if c in potential_abnormal_cells.columns]
        display_df = potential_abnormal_cells[available_cols].copy()
        rounding_map = {
            "std_slope_per_cycle_all": 6,
            "std_slope_per_cycle_excluded": 6,
            "slope_delta": 6,
            "slope_delta_mV": 3,
            "mean_std_delta_mV": 3,
            "median_std_delta_mV": 3,
            "stable_ratio": 3,
        }
        for col, decimals in rounding_map.items():
            if col in display_df.columns:
                display_df[col] = display_df[col].astype(float).round(decimals)
        if "suggest_exclude" in display_df.columns:
            display_df["suggest_exclude"] = display_df["suggest_exclude"].map({True: "Yes", False: "No"})
        parts.append(display_df.to_html(index=False))
        parts.append(
            "<p class='note'><b>Field reference:</b></p>"
            "<ul>"
            "<li><code>std_slope_per_cycle_all</code>: Baseline cluster std slope (V/cycle).</li>"
            "<li><code>std_slope_per_cycle_excluded</code>: Cluster std slope after removing this cell.</li>"
            "<li><code>slope_delta</code> / <code>slope_delta_mV</code>: Slope improvement (positive = better convergence).</li>"
            "<li><code>mean_std_delta_mV</code> / <code>median_std_delta_mV</code>: Average/median std drop per cycle (mV).</li>"
            "<li><code>stable_ratio</code>: Stability context from majority vote.</li>"
            "<li><code>suggest_exclude</code>: Whether slope improvement exceeds the threshold.</li>"
            "</ul>"
        )
    sec5_end = len(parts)

    parts.append("<h3>4.1) Most outlier cells (leave-one-out deviation)</h3>")
    outlier_abs = stability_metrics.get("outlier_std_abs", OUTLIER_STD_ABS_THRESHOLD)
    outlier_rel = stability_metrics.get("outlier_std_rel", OUTLIER_STD_REL_THRESHOLD)
    outlier_z = stability_metrics.get("outlier_z_threshold", OUTLIER_Z_THRESHOLD)
    outlier_min_cycles = stability_metrics.get("outlier_min_cycles", OUTLIER_MIN_CYCLES)
    parts.append(
        "<p class='note'>Pack-based leave-one-out: for each cycle, remove one cell and see if the <b>pack</b> std drops significantly; "
        f"high deviation uses pack z-score (|cell − pack mean| / pack std, >= {outlier_z:.2f}); "
        f"significant std drop means >= {outlier_abs*1e3:.2f} mV and >= {outlier_rel:.0%} relative reduction. "
        f"Only cells with at least {outlier_min_cycles} observed cycles are evaluated.</p>"
    )
    pack_std_cascade_uri = None
    try:
        if most_outlier_cells is not None and not most_outlier_cells.empty and "suggest_exclude" in most_outlier_cells.columns:
            flagged = most_outlier_cells[most_outlier_cells["suggest_exclude"] == True]["cell"].astype(int).tolist()
            flagged = [c for c in flagged if pd.notna(c)]
            flagged = flagged[:5]
            if flagged:
                base = per_cycle_df.groupby("cycle_idx")["discharge_V_raw"].agg(std="std").reset_index()
                series_list = [("Remove 0", base)]
                removed = []
                for cid in flagged:
                    removed.append(cid)
                    sub = per_cycle_df[~per_cycle_df["cell"].isin(removed)]
                    if sub.empty:
                        continue
                    seq = sub.groupby("cycle_idx")["discharge_V_raw"].agg(std="std").reset_index()
                    series_list.append((f"Remove {len(removed)} (incl. {cid})", seq))
                if len(series_list) >= 2:
                    fig_cas, ax_cas = plt.subplots(figsize=(7.2,4.2))
                    cmap = plt.get_cmap("Blues")
                    colors = cmap(np.linspace(0.35, 0.85, len(series_list)))
                    for idx, (label, df_std) in enumerate(series_list):
                        x = df_std["cycle_idx"].to_numpy(dtype=float)
                        y = df_std["std"].to_numpy(dtype=float)
                        color = colors[idx]
                        ax_cas.plot(x, y, marker="o", color=color, linewidth=1.4, alpha=0.95 if idx>0 else 0.75, label=label)
                        mask = np.isfinite(x) & np.isfinite(y)
                        if mask.sum() >= 2:
                            slope = _slope_xy(x[mask], y[mask])
                            xf = np.linspace(x[mask].min(), x[mask].max(), 50)
                            yf = slope*xf + (y[mask].mean() - slope*x[mask].mean())
                            ax_cas.plot(xf, yf, linestyle="--", color=color, alpha=0.75)
                    ax_cas.set_xlabel("Cycle index")
                    ax_cas.set_ylabel("Pack std (V)")
                    ax_cas.set_title("Pack std comparison (remove suggested outliers stepwise)")
                    ax_cas.legend()
                    fig_cas.tight_layout()
                    pack_std_cascade_uri = _fig_to_data_uri(fig_cas)
    except Exception:
        pack_std_cascade_uri = None
    if most_outlier_cells is not None and not most_outlier_cells.empty:
        display_cols = [
            "cell",
            "mean_abs_dev_mV",
            "mean_std_rel_drop",
            "std_drop_sig_ratio",
            "high_z_ratio",
            "trend_slope_absdev",
            "impact_score",
            "suggest_exclude",
        ]
        available_cols = [c for c in display_cols if c in most_outlier_cells.columns]
        display_df = most_outlier_cells[available_cols].copy()
        if "trend_slope_absdev" in display_df.columns:
            display_df["trend_rank"] = display_df["trend_slope_absdev"].rank(method="min").astype(int)
            display_df["trend_band"] = display_df["trend_rank"].apply(
                lambda r: "Strong" if r <= 15 else ("Moderate" if r <= 30 else ("Weak" if r <= 50 else "None"))
            )
        rounding_map = {
            "mean_abs_dev_mV": 3,
            "mean_std_rel_drop": 3,
            "std_drop_sig_ratio": 3,
            "high_z_ratio": 3,
            "trend_slope_absdev": 4,
            "impact_score": 3,
        }
        for col, decimals in rounding_map.items():
            if col in display_df.columns:
                display_df[col] = display_df[col].astype(float).round(decimals)
        if "suggest_exclude" in display_df.columns:
            display_df["suggest_exclude"] = display_df["suggest_exclude"].map({True: "Yes", False: "No"})
            if "mean_abs_dev_mV" in display_df.columns:
                display_df.loc[display_df["mean_abs_dev_mV"] >= 250, "suggest_exclude"] = "Yes"
        parts.append(display_df.head(5).to_html(index=False))
        parts.append("<p class='note'>Full table and column reference: <a href='#data-outlier'>see section 5.13</a>.</p>")
        if pack_std_cascade_uri:
            parts.append("<p><b>Pack std vs cycle (stepwise removal of suggested outliers):</b></p>")
            parts.append(f"<p><img src='{pack_std_cascade_uri}' style='max-width:720px'></p>")
        parts.append(
            "<p class='note'><b>Most-outlier columns:</b> "
        "<code>mean_abs_dev_mV</code>: avg |cell − pack median| (mV); "
        "<code>mean_std_rel_drop</code>: avg relative std drop (pack LOO); "
        "<code>std_drop_sig_ratio</code>: share of cycles with significant std drop; "
        "<code>high_z_ratio</code>: share of cycles with pack z-score ≥ threshold; "
        "<code>trend_slope_absdev</code>: pack-based |dev| slope (MAD-clipped, 3-pt median); "
        "<code>impact_score</code>: weighted by positive std drop and high-z frequency, with stability penalty; "
        "<code>suggest_exclude</code>: flagged when impact_score ≥ 0.004 (based solely on the impact score).</p>"
    )
    else:
        parts.append("<p>No most-outlier cells met the configured heuristics.</p>")

    parts.append("<h3>4.2) Potential abnormal cells (pack convergence impact)</h3>")
    slope_thr = stability_metrics.get("outlier_slope_threshold", OUTLIER_SLOPE_DELTA_THRESHOLD)
    parts.append(
        "<p class='note'>Each cell is removed once to estimate the change in <b>pack</b> std slope. "
        f"Cells with slope decrease ≥ {slope_thr:.6f} V/cycle are flagged as potential convergence issues.</p>"
    )
    parts.append(
        "<p class='note'><b>Focus differs from 4.1:</b> 4.1 = single-cycle deviation/std-drop (pack LOO); "
        "4.2 = long-term convergence (pack std slope drops after removal). "
        "<code>slope_delta</code> is the pack std slope improvement (positive = better convergence); "
        "<code>mean_std_delta_mV</code>/<code>median_std_delta_mV</code> are mean/median pack std reductions per cycle (mV).</p>"
    )
    if stability_metrics.get("potential_abnormal_capped_flag"):
        parts.append(
            f"<p class='note'>To keep recommendations focused, only the top {MAX_POTENTIAL_ABNORMAL_SUGGESTIONS} cells with the largest slope improvement are suggested.</p>"
        )
    if potential_abnormal_cells is not None and not potential_abnormal_cells.empty:
        display_cols = [
            "cell",
            "cluster",
            "slope_delta",
            "mean_std_delta_mV",
            "median_std_delta_mV",
            "suggest_exclude",
        ]
        available_cols = [c for c in display_cols if c in potential_abnormal_cells.columns]
        display_df = potential_abnormal_cells[available_cols].copy()
        rounding_map = {
            "slope_delta": 6,
            "mean_std_delta_mV": 3,
            "median_std_delta_mV": 3,
        }
        for col, decimals in rounding_map.items():
            if col in display_df.columns:
                display_df[col] = display_df[col].astype(float).round(decimals)
        if "suggest_exclude" in display_df.columns:
            display_df["suggest_exclude"] = display_df["suggest_exclude"].map({True: "Yes", False: "No"})
        parts.append(display_df.head(5).to_html(index=False))
        parts.append("<p class='note'>Full table and column reference: <a href='#data-potential'>see section 5.14</a>.</p>")
        parts.append(
            "<p class='note'><b>Potential-abnormal columns:</b> "
            "<code>cluster</code>: stable cluster tag; "
            "<code>slope_delta</code>: pack std slope improvement (positive = better convergence); "
            "<code>mean_std_delta_mV</code>/<code>median_std_delta_mV</code>: avg/median pack std reduction per cycle (mV); "
            "<code>suggest_exclude</code>: whether slope improvement exceeds the configured threshold.</p>"
        )
    else:
        parts.append("<p>No potential abnormal cells were identified via slope improvement.</p>")

    if cluster_slope_compare is not None and not cluster_slope_compare.empty:
        parts.append("<h3>Pack std slope comparison (removing flagged cells)</h3>")
        parts.append("<p class='note'>Positive slopes indicate divergence; a lower pack slope after excluding flagged cells implies better convergence.</p>")
        display_compare = cluster_slope_compare.copy()
        rename_map = {
            "std_slope_per_cycle_all": "slope_all",
            "n_points_all": "n_points_all",
            "std_slope_per_cycle_excluded": "slope_without",
            "n_points_excluded": "n_points_without",
            "slope_delta": "slope_drop",
            "flatter_after_exclusion": "improves",
        }
        display_compare = display_compare.rename(columns=rename_map)
        for col in ["slope_all", "slope_without", "slope_drop"]:
            if col in display_compare.columns:
                display_compare[col] = display_compare[col].astype(float).round(5)
        if "improves" in display_compare.columns:
            display_compare["improves"] = display_compare["improves"].map({1: "Yes", 0: "No"})
        parts.append(display_compare.sort_values("cluster").to_html(index=False))
        if pack_std_compare_uri:
            parts.append("<p><b>Pack std vs cycle (before vs after removal):</b></p>")
            parts.append(f"<p><img src='{pack_std_compare_uri}' style='max-width:720px'></p>")
    else:
        parts.append("<h3>Pack std slope comparison (removing flagged cells)</h3>")
        parts.append("<p class='note'>No cells met the pack-slope improvement threshold, so no before/after comparison is shown.</p>")

    if excluded_cells_effect is not None and not excluded_cells_effect.empty:
        parts.append("<p><b>Flagged cell impact (cluster slope change):</b></p>")
        display_excluded = excluded_cells_effect.copy()
        if "suggest_exclude" in display_excluded.columns:
            display_excluded["suggest_exclude"] = display_excluded["suggest_exclude"].map({True: "Yes", False: "No"})
        for col in [
            "slope_delta",
            "slope_delta_mV",
            "std_slope_per_cycle_all",
            "std_slope_per_cycle_excluded",
            "mean_std_delta_mV",
            "median_std_delta_mV",
        ]:
            if col in display_excluded.columns:
                display_excluded[col] = display_excluded[col].astype(float).round(5)
        parts.append(display_excluded.to_html(index=False))

    if convergence_artifacts_removed and convergence_artifacts_removed.get("std_plot"):
        parts.append("<p><b>Cluster std vs cycle (without flagged cells):</b></p>")
        parts.append(f"<p><img src='{convergence_artifacts_removed['std_plot']}' style='max-width:720px'></p>")
    if convergence_artifacts_removed and convergence_artifacts_removed.get("trend_examples"):
        parts.append("<p><b>|dev| trend examples (without flagged cells):</b></p>")
        parts.append(f"<p><img src='{convergence_artifacts_removed['trend_examples']}' style='max-width:720px'></p>")

    # Reorder: place the detailed data (sec5) after the main 4.x sections
    if 'sec5_start' in locals() and 'sec5_end' in locals():
        sec5_block = parts[sec5_start:sec5_end]
        parts = parts[:sec5_start] + parts[sec5_end:] + sec5_block

    with open(os.path.join(outdir,"report_voltage_first.html"), "w", encoding="utf-8") as f:
        f.write("\n".join(parts))

# ------------------ Main workflow ------------------
def main():
    import argparse, sys
    ap = argparse.ArgumentParser()
    ap.add_argument("--summary", default="", help="Path to Summary.xlsx (defaults to ./test report/ or the current directory)")
    ap.add_argument("--outdir", default="", help="Output directory (defaults to the Summary.xlsx folder)")
    ap.add_argument("--k", type=int, default=DEFAULT_K, help=f"Number of KMeans clusters (default {DEFAULT_K})")
    ap.add_argument("--seed", type=int, default=42, help="Random seed")
    ap.add_argument("--abnormal-threshold", type=float, default=DEFAULT_ABNORMAL_THRESHOLD, help=f"Cluster-change ratio threshold to flag abnormal cycles (default {DEFAULT_ABNORMAL_THRESHOLD})")
    ap.add_argument("--abnormal-min-cells", type=int, default=DEFAULT_ABNORMAL_MIN_CELLS, help=f"Minimum participating cells when computing the change ratio (default {DEFAULT_ABNORMAL_MIN_CELLS})")
    ap.add_argument("--stable-threshold", type=float, default=DEFAULT_STABLE_THRESHOLD, help=f"Stable-ratio threshold required for the final cluster (default {DEFAULT_STABLE_THRESHOLD})")
    ap.add_argument("--outlier-min-cycles", type=int, default=OUTLIER_MIN_CYCLES, help=f"Minimum cycles per cell before scoring outlier impact (default {OUTLIER_MIN_CYCLES})")
    ap.add_argument("--outlier-z-threshold", type=float, default=OUTLIER_Z_THRESHOLD, help=f"Z-score threshold to flag high-deviation points (default {OUTLIER_Z_THRESHOLD})")
    ap.add_argument("--outlier-std-abs", type=float, default=OUTLIER_STD_ABS_THRESHOLD, help=f"Absolute std drop (V) considered significant when removing a cell (default {OUTLIER_STD_ABS_THRESHOLD})")
    ap.add_argument("--outlier-std-rel", type=float, default=OUTLIER_STD_REL_THRESHOLD, help=f"Relative std drop (ratio) considered significant when removing a cell (default {OUTLIER_STD_REL_THRESHOLD})")
    ap.add_argument("--outlier-slope-threshold", type=float, default=OUTLIER_SLOPE_DELTA_THRESHOLD, help=f"Minimum decrease in cluster std slope (V per cycle) to flag a convergence-impacting cell (default {OUTLIER_SLOPE_DELTA_THRESHOLD})")
    args = ap.parse_args()

    # Auto-locate Summary.xlsx
    if not args.summary:
        base = os.path.dirname(os.path.abspath(__file__))
        cand = os.path.join(base, "test report", "Summary.xlsx")
        if not os.path.exists(cand):
            cand2 = os.path.join(os.getcwd(), "test report", "Summary.xlsx")
            cand3 = os.path.join(os.getcwd(), "Summary.xlsx")
            args.summary = cand2 if os.path.exists(cand2) else (cand3 if os.path.exists(cand3) else cand)
        else:
            args.summary = cand
    if not os.path.exists(args.summary):
        print(f"[voltage_cluster] Summary.xlsx not found: {args.summary}; skip clustering.")
        return 0
    if not args.outdir:
        args.outdir = os.path.dirname(os.path.abspath(args.summary))
    _ensure_dir(args.outdir)
    np.random.seed(args.seed)

    print("[1/7] Building cycle-by-cell long table ...")
    cyc, cycle_meta = build_cycle_cell_table(args.summary)
    if cyc.empty:
        print("[voltage_cluster] No cycle/cell data parsed; skip clustering.")
        return 0

    print("[2/7] Building cross-cycle summary features ...")
    feat_raw_initial = build_raw_features(cyc)

    k_request = max(2, int(args.k))

    print("[3/7] Fitting global reference clusters ...")
    global_scaler, global_centers_z, global_centers_orig, global_feature_cols = prepare_global_kmeans(feat_raw_initial, k=k_request, seed=args.seed)
    if global_centers_z is not None:
        k_effective = global_centers_z.shape[0]
    else:
        k_effective = k_request

    print(f"[4/7] Clustering each cycle (anchored to global centers, k={k_effective}) ...")
    per_cycle_df, cycle_summary_df, cycle_plots = run_per_cycle_clustering(
        cyc,
        k=k_effective,
        seed=args.seed,
        outdir=args.outdir,
        global_scaler=global_scaler,
        global_centers_z=global_centers_z,
        feature_cols_global=global_feature_cols,
    )
    abnormal_cycles, change_stats_initial = detect_abnormal_cycles(
        per_cycle_df,
        threshold=args.abnormal_threshold,
        min_cells=args.abnormal_min_cells,
    )
    excluded_cycles = []
    change_stats = change_stats_initial.copy()
    feat_raw = feat_raw_initial.copy()
    if abnormal_cycles:
        excluded_cycles = sorted(set(abnormal_cycles))
        print(f"[Abnormal cycles] Removed {len(excluded_cycles)} cycles (cluster change ratio >= {args.abnormal_threshold}): {excluded_cycles}")
        valid_cycles = set(cyc["cycle_idx"].unique()) - set(excluded_cycles)
        cyc_filtered = cyc[cyc["cycle_idx"].isin(valid_cycles)].copy()
        if cyc_filtered.empty:
            print("No usable data after removing abnormal cycles; skip clustering.")
            return 0
        cyc = cyc_filtered
        cycle_meta = cycle_meta[cycle_meta["cycle_idx"].isin(valid_cycles)].reset_index(drop=True)
        feat_raw = build_raw_features(cyc)
        global_scaler, global_centers_z, global_centers_orig, global_feature_cols = prepare_global_kmeans(feat_raw, k=k_request, seed=args.seed)
        if global_centers_z is not None:
            k_effective = global_centers_z.shape[0]
        else:
            k_effective = k_request
        per_cycle_df, cycle_summary_df, cycle_plots = run_per_cycle_clustering(
            cyc,
            k=k_effective,
            seed=args.seed,
            outdir=args.outdir,
            global_scaler=global_scaler,
            global_centers_z=global_centers_z,
            feature_cols_global=global_feature_cols,
        )
        _, change_stats = detect_abnormal_cycles(
            per_cycle_df,
            threshold=args.abnormal_threshold,
            min_cells=args.abnormal_min_cells,
        )

    if global_centers_orig is not None and global_feature_cols:
        centers_df = pd.DataFrame(global_centers_orig, columns=global_feature_cols)
    else:
        centers_df = None

    print("[5/7] Aggregating stable clusters and flagging unstable cells ...")
    stability_df = derive_stable_clusters(per_cycle_df, majority_threshold=float(args.stable_threshold))
    stability_df, small_cluster_info = flag_small_clusters(stability_df, max_size=SMALL_CLUSTER_MAX_SIZE)
    unstable_df = stability_df[stability_df["is_stable_majority"] == 0].copy()
    stability_metrics = compute_stability_metrics(stability_df, majority_threshold=float(args.stable_threshold))
    stability_metrics["excluded_cycles"] = excluded_cycles
    stability_metrics["abnormal_threshold"] = args.abnormal_threshold
    stability_metrics["abnormal_min_cells"] = args.abnormal_min_cells
    stability_metrics["stable_threshold"] = float(args.stable_threshold)
    stability_metrics["small_clusters"] = small_cluster_info.get("clusters", [])
    stability_metrics["small_cluster_cells"] = small_cluster_info.get("cells", [])
    stability_metrics["small_cluster_threshold"] = small_cluster_info.get("threshold", SMALL_CLUSTER_MAX_SIZE)
    stability_metrics["outlier_min_cycles"] = int(args.outlier_min_cycles)
    stability_metrics["outlier_z_threshold"] = float(args.outlier_z_threshold)
    stability_metrics["outlier_std_abs"] = float(args.outlier_std_abs)
    stability_metrics["outlier_std_rel"] = float(args.outlier_std_rel)
    stability_metrics["outlier_slope_threshold"] = float(args.outlier_slope_threshold)
    if centers_df is not None:
        stability_metrics["global_centers"] = centers_df
    cycle_kpi_charts = make_cycle_efficiency_charts(cycle_meta)
    delta_trend_assets = make_delta_trend_assets(cycle_meta)
    charge_end_hot_assets = make_charge_end_hot_assets(cycle_meta)
    hybrid_soc_assets = make_hybrid_soc_assets(cyc, cycle_meta)
    print(f"[Stability] overall_stability_score = {stability_metrics['overall_stability_score']:.4f} (mean stable_ratio)")

    clustered = pd.merge(feat_raw, stability_df, on="cell", how="left")
    clustered["cluster"] = clustered["final_cluster"].fillna(-1).astype(int)

    print("[6/7] Evaluating temperature/structure alignment ...")
    valid_clustered = clustered[clustered["cluster"] >= 0].copy()
    p_kruskal, rho, p_spear, temp_box_uri, temp_scatter_uri = temperature_association(valid_clustered)
    temp_map = dict(zip(valid_clustered["cell"].astype(int), valid_clustered["T2_avg_mean"]))
    rack_cluster_uri = draw_rack_layout(valid_clustered[["cell","cluster"]])
    rack_temp_uri = draw_rack_layout(valid_clustered[["cell","cluster"]], temp_mode=True, temp_map=temp_map)
    structure_info = structure_association(valid_clustered)

    print("[7/7] Analysing intra-cluster convergence and trend anomalies ...")
    small_clusters_list = [item.get("cluster") for item in stability_metrics.get("small_clusters", [])] if stability_metrics else []
    convergence_artifacts = cluster_convergence_and_trend(cyc, valid_clustered[["cell","cluster"]], small_clusters=small_clusters_list)

    most_outlier_cells = compute_outlier_candidates(
        per_cycle_df,
        stability_df,
        convergence_artifacts,
        min_cycles=int(args.outlier_min_cycles),
        z_threshold=float(args.outlier_z_threshold),
        std_abs_threshold=float(args.outlier_std_abs),
        std_rel_threshold=float(args.outlier_std_rel),
    )
    exclude_outlier_cells = []
    if most_outlier_cells is not None and not most_outlier_cells.empty and "suggest_exclude" in most_outlier_cells.columns:
        try:
            exclude_outlier_cells = [int(c) for c in most_outlier_cells.loc[most_outlier_cells["suggest_exclude"] == True, "cell"].tolist()]
        except Exception:
            exclude_outlier_cells = []

    cyc_for_potential = cyc[~cyc["cell"].isin(exclude_outlier_cells)].copy()
    valid_clustered_for_potential = valid_clustered[~valid_clustered["cell"].isin(exclude_outlier_cells)].copy()
    pack_per_cycle_std_filtered = cyc_for_potential.groupby("cycle_idx")["discharge_V_raw"].agg(std="std", median="median").reset_index()

    slope_impact_df = compute_cell_slope_impact(
        cyc_for_potential,
        valid_clustered_for_potential,
        pack_per_cycle_std_filtered,
        min_cycles=int(args.outlier_min_cycles),
        slope_threshold=float(args.outlier_slope_threshold),
    )

    if most_outlier_cells is not None and not most_outlier_cells.empty:
        stability_metrics["most_outlier_count"] = int(len(most_outlier_cells))
        stability_metrics["most_outlier_top5"] = most_outlier_cells.head(5)["cell"].astype(int).tolist()
        print("[Outliers] Most-outlier cell metrics embedded in report (no CSV written).")
        preview_cols = [c for c in ["cell","impact_score","mean_std_drop_pos_mV","std_drop_sig_ratio","high_z_ratio","stable_ratio"] if c in most_outlier_cells.columns]
        if preview_cols:
            preview_df = most_outlier_cells.head(8)[preview_cols].copy()
            print(preview_df.to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    else:
        most_outlier_cells = pd.DataFrame()
        stability_metrics["most_outlier_count"] = 0
        stability_metrics["most_outlier_top5"] = []
        print("[Outliers] No most-outlier cells identified (insufficient data).")

    capped_potential_suggestions = False
    flagged_before_cap = 0

    if slope_impact_df is not None and not slope_impact_df.empty:
        potential_abnormal_cells = slope_impact_df.merge(
            stability_df[["cell","stable_ratio","switch_count","is_stable_majority"]],
            on="cell",
            how="left",
        )
        potential_abnormal_cells["stable_ratio"] = potential_abnormal_cells["stable_ratio"].fillna(1.0)
        slope_threshold = float(args.outlier_slope_threshold)
        potential_abnormal_cells["suggest_exclude"] = (potential_abnormal_cells["slope_delta"] >= slope_threshold).astype(bool)
        potential_abnormal_cells = potential_abnormal_cells.sort_values(
            ["slope_delta","mean_std_delta_mV"],
            ascending=[False, False],
            na_position="last",
        ).reset_index(drop=True)
        flagged_before_cap = int(potential_abnormal_cells["suggest_exclude"].sum())
        if flagged_before_cap > MAX_POTENTIAL_ABNORMAL_SUGGESTIONS and MAX_POTENTIAL_ABNORMAL_SUGGESTIONS > 0:
            keep_idx = potential_abnormal_cells[potential_abnormal_cells["suggest_exclude"]].index[:MAX_POTENTIAL_ABNORMAL_SUGGESTIONS]
            drop_mask = potential_abnormal_cells["suggest_exclude"] & ~potential_abnormal_cells.index.isin(keep_idx)
            potential_abnormal_cells.loc[drop_mask, "suggest_exclude"] = False
            capped_potential_suggestions = True
        potential_abnormal_cells["rank"] = potential_abnormal_cells.index + 1
        print("[Outliers] Potential abnormal cell metrics embedded in report (no CSV written).")
        flagged_after_cap = int(potential_abnormal_cells["suggest_exclude"].sum())
        stability_metrics["potential_abnormal_count"] = int(len(potential_abnormal_cells))
        stability_metrics["potential_abnormal_top5"] = potential_abnormal_cells.head(5)["cell"].astype(int).tolist()
        stability_metrics["max_slope_delta_mV"] = float(np.nanmax(potential_abnormal_cells["slope_delta"].to_numpy(dtype=float) * 1e3)) if not potential_abnormal_cells["slope_delta"].isnull().all() else float("nan")
        preview_cols = [c for c in ["cell","slope_delta","slope_delta_mV","std_slope_per_cycle_all","std_slope_per_cycle_excluded","mean_std_delta_mV","stable_ratio"] if c in potential_abnormal_cells.columns]
        if preview_cols:
            preview_df = potential_abnormal_cells.head(8)[preview_cols].copy()
            print(preview_df.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
        if capped_potential_suggestions:
            print(f"[Outliers] Keeping only the top {MAX_POTENTIAL_ABNORMAL_SUGGESTIONS} cells with the largest slope improvement; the rest stay as monitor-only.")
    else:
        potential_abnormal_cells = pd.DataFrame()
        flagged_after_cap = 0
        stability_metrics["potential_abnormal_count"] = 0
        stability_metrics["potential_abnormal_top5"] = []
        stability_metrics["max_slope_delta_mV"] = float("nan")
        print("[Outliers] No potential abnormal cells identified by slope improvement.")

    # Voltage-only clustering (reference)
    print("[Optional] Voltage-only clustering ...")
    global_scaler_v, global_centers_z_v, _, global_feature_cols_v = prepare_global_kmeans(
        feat_raw, k=k_request, seed=args.seed, include_temp=False
    )
    per_cycle_df_v, _, _ = run_per_cycle_clustering(
        cyc,
        k=k_effective,
        seed=args.seed,
        outdir=args.outdir,
        global_scaler=global_scaler_v,
        global_centers_z=global_centers_z_v,
        feature_cols_global=global_feature_cols_v,
        include_temp=False,
        max_plot_cycles=0,
    )
    stability_df_v = derive_stable_clusters(per_cycle_df_v, majority_threshold=float(args.stable_threshold))
    stability_df_v, small_cluster_info_v = flag_small_clusters(stability_df_v, max_size=SMALL_CLUSTER_MAX_SIZE)
    stability_metrics_v = compute_stability_metrics(stability_df_v, majority_threshold=float(args.stable_threshold))
    stability_metrics_v["small_clusters"] = small_cluster_info_v.get("clusters", [])
    stability_metrics_v["small_cluster_cells"] = small_cluster_info_v.get("cells", [])
    stability_metrics_v["small_cluster_threshold"] = small_cluster_info_v.get("threshold", SMALL_CLUSTER_MAX_SIZE)
    xlim_global_v, ylim_global_v = compute_global_scatter_limits(per_cycle_df_v) if not per_cycle_df_v.empty else (None, None)
    first_cycle_plot_uri_v = make_cycle_scatter(per_cycle_df_v, cycle_idx=per_cycle_df_v["cycle_idx"].min(), title_prefix="Voltage-only first cycle", xlim=xlim_global_v, ylim=ylim_global_v) if not per_cycle_df_v.empty else None
    latest_cycle_plot_uri_v = make_cycle_scatter(per_cycle_df_v, title_prefix="Voltage-only latest cycle", xlim=xlim_global_v, ylim=ylim_global_v) if not per_cycle_df_v.empty else None
    stable_scatter_uri_v = make_stable_cluster_scatter(feat_raw, stability_df_v)
    rack_images_voltage_only: Dict[str, str] = {}
    if not stability_df_v.empty:
        clustered_v = pd.merge(feat_raw, stability_df_v, on="cell", how="left")
        clustered_v["cluster"] = clustered_v["final_cluster"].fillna(-1).astype(int)
        valid_clustered_v = clustered_v[clustered_v["cluster"] >= 0].copy()
        if not valid_clustered_v.empty:
            rack_images_voltage_only["clusters"] = draw_rack_layout(valid_clustered_v[["cell","cluster"]])

    stability_metrics["potential_abnormal_flagged"] = int(flagged_after_cap)
    stability_metrics["potential_abnormal_capped"] = max(0, flagged_before_cap - flagged_after_cap)
    stability_metrics["potential_abnormal_capped_flag"] = int(capped_potential_suggestions)

    convergence_artifacts_removed = None
    cluster_slope_compare = pd.DataFrame()
    excluded_cells_effect = pd.DataFrame()
    pack_std_compare_uri = None
    if "suggest_exclude" in potential_abnormal_cells.columns:
        mask_flagged = potential_abnormal_cells["suggest_exclude"].astype(bool)
    else:
        mask_flagged = pd.Series(False, index=potential_abnormal_cells.index)
    flagged_df = potential_abnormal_cells[mask_flagged].copy()
    stability_metrics["flagged_cells_excluded"] = 0
    stability_metrics["cluster_slope_total"] = 0
    stability_metrics["cluster_slope_improved"] = 0
    if not flagged_df.empty:
        flagged_cells = flagged_df["cell"].astype(int).unique().tolist()
        stability_metrics["flagged_cells_excluded"] = int(len(flagged_cells))
        valid_clustered_excluded = valid_clustered[~valid_clustered["cell"].isin(flagged_cells)].copy()
        if not valid_clustered_excluded.empty and valid_clustered_excluded["cluster"].nunique() > 0:
            convergence_artifacts_removed = cluster_convergence_and_trend(cyc, valid_clustered_excluded[["cell","cluster"]])
            slope_pack_all = convergence_artifacts.get("pack_std_slope")
            slope_pack_without = convergence_artifacts_removed.get("pack_std_slope") if convergence_artifacts_removed else np.nan
            if np.isfinite(slope_pack_all) and np.isfinite(slope_pack_without):
                compare_df = pd.DataFrame([{
                    "cluster": -1,
                    "cluster_label": "pack",
                    "std_slope_per_cycle_all": slope_pack_all,
                    "std_slope_per_cycle_excluded": slope_pack_without,
                }])
                compare_df["slope_delta"] = compare_df["std_slope_per_cycle_all"] - compare_df["std_slope_per_cycle_excluded"]
                compare_df["flatter_after_exclusion"] = (compare_df["slope_delta"] > 0).astype(int)
                cluster_slope_compare = compare_df
                stability_metrics["cluster_slope_total"] = int(len(compare_df))
                stability_metrics["cluster_slope_improved"] = int((compare_df["flatter_after_exclusion"] == 1).sum())
                print("[Outliers] Pack slope comparison embedded in report (no CSV written).")
            try:
                pc_before = convergence_artifacts.get("pack_per_cycle_std")
                pc_after = convergence_artifacts_removed.get("pack_per_cycle_std") if convergence_artifacts_removed else None
                if pc_before is not None and not pc_before.empty and pc_after is not None and not pc_after.empty:
                    merge_std = pd.merge(
                        pc_before[["cycle_idx","std"]].rename(columns={"std":"std_before"}),
                        pc_after[["cycle_idx","std"]].rename(columns={"std":"std_after"}),
                        on="cycle_idx",
                        how="inner",
                    )
                    if not merge_std.empty:
                        fig_cmp, ax_cmp = plt.subplots(figsize=(7,4))
                        x = merge_std["cycle_idx"].to_numpy(dtype=float)
                        yb = merge_std["std_before"].to_numpy(dtype=float)
                        ya = merge_std["std_after"].to_numpy(dtype=float)
                        ax_cmp.plot(x, yb, color="#b0b0b0", alpha=0.7, marker="o", label="Before removal (pack std)")
                        mask_b = np.isfinite(x) & np.isfinite(yb)
                        if mask_b.sum() >= 2:
                            sb = _slope_xy(x[mask_b], yb[mask_b])
                            xb = np.linspace(x[mask_b].min(), x[mask_b].max(), 50)
                            ybf = sb*xb + (yb[mask_b].mean() - sb*x[mask_b].mean())
                            ax_cmp.plot(xb, ybf, linestyle="--", color="#b0b0b0", alpha=0.7)
                        ax_cmp.plot(x, ya, color="#1f78b4", marker="o", label="After removal (pack std)")
                        mask_a = np.isfinite(x) & np.isfinite(ya)
                        if mask_a.sum() >= 2:
                            sa = _slope_xy(x[mask_a], ya[mask_a])
                            xa = np.linspace(x[mask_a].min(), x[mask_a].max(), 50)
                            yaf = sa*xa + (ya[mask_a].mean() - sa*x[mask_a].mean())
                            ax_cmp.plot(xa, yaf, linestyle="--", color="#1f78b4", alpha=0.9)
                        ax_cmp.set_xlabel("Cycle index")
                        ax_cmp.set_ylabel("Pack std (V)")
                        ax_cmp.set_title("Pack std comparison (before vs after removing flagged cells)")
                        ax_cmp.legend()
                        fig_cmp.tight_layout()
                        pack_std_compare_uri = _fig_to_data_uri(fig_cmp)
            except Exception:
                pack_std_compare_uri = None
        excluded_cells_effect = flagged_df.copy()
        if "cluster" in excluded_cells_effect.columns:
            excluded_cells_effect = excluded_cells_effect.rename(columns={"cluster": "cluster_candidate"})
        excluded_cells_effect = excluded_cells_effect.merge(
            valid_clustered[["cell","cluster"]],
            on="cell",
            how="left",
            suffixes=("", "_mapped"),
        )
        if "cluster_candidate" in excluded_cells_effect.columns:
            excluded_cells_effect["cluster"] = excluded_cells_effect["cluster"].fillna(excluded_cells_effect["cluster_candidate"])
            excluded_cells_effect.drop(columns=["cluster_candidate"], inplace=True)
        if "cluster_mapped" in excluded_cells_effect.columns:
            excluded_cells_effect["cluster"] = excluded_cells_effect["cluster"].fillna(excluded_cells_effect["cluster_mapped"])
            excluded_cells_effect.drop(columns=["cluster_mapped"], inplace=True)
        if np.isfinite(convergence_artifacts.get("pack_std_slope", np.nan)):
            excluded_cells_effect["std_slope_per_cycle_all"] = convergence_artifacts.get("pack_std_slope")
        if convergence_artifacts_removed and np.isfinite(convergence_artifacts_removed.get("pack_std_slope", np.nan)):
            excluded_cells_effect["std_slope_per_cycle_excluded"] = convergence_artifacts_removed.get("pack_std_slope")
            excluded_cells_effect["slope_delta"] = excluded_cells_effect["std_slope_per_cycle_all"] - excluded_cells_effect["std_slope_per_cycle_excluded"]
    if "cluster" not in excluded_cells_effect.columns:
        excluded_cells_effect["cluster"] = -1
    if not cluster_slope_compare.empty:
        excluded_cells_effect = excluded_cells_effect.merge(
            cluster_slope_compare[["cluster","std_slope_per_cycle_all","std_slope_per_cycle_excluded","slope_delta","flatter_after_exclusion"]],
                on="cluster",
                how="left",
            )
        print("[Outliers] Flagged cell slope impact summarized in report (no CSV written).")
    global_voltage_plot = plot_global_voltage_trends(per_cycle_df)
    cluster_voltage_plots = plot_cluster_voltage_trends(per_cycle_df, stability_df, args.outdir)
    xlim_global, ylim_global = compute_global_scatter_limits(per_cycle_df)
    latest_cycle_plot_uri = make_cycle_scatter(per_cycle_df, title_prefix="Latest cycle", xlim=xlim_global, ylim=ylim_global)
    first_cycle_plot_uri = make_cycle_scatter(per_cycle_df, cycle_idx=per_cycle_df["cycle_idx"].min(), title_prefix="First cycle", xlim=xlim_global, ylim=ylim_global)
    middle_cycle_plot_uri = None
    middle_cycle_plot_uri_early = None
    middle_cycle_plot_uri_late = None
    try:
        cycles_sorted = sorted(per_cycle_df["cycle_idx"].dropna().unique().tolist())
        n_cyc = len(cycles_sorted)
        if n_cyc >= 3:
            mid_idx = cycles_sorted[n_cyc//2]
            middle_cycle_plot_uri = make_cycle_scatter(per_cycle_df, cycle_idx=mid_idx, title_prefix=f"Cycle {mid_idx}", xlim=xlim_global, ylim=ylim_global)
        if n_cyc >= 4:
            q1_idx = max(1, n_cyc//4)
            q3_idx = min(n_cyc-2, (3*n_cyc)//4)
            q1 = cycles_sorted[q1_idx]
            q3 = cycles_sorted[q3_idx]
            middle_cycle_plot_uri_early = make_cycle_scatter(per_cycle_df, cycle_idx=q1, title_prefix=f"Cycle {q1}", xlim=xlim_global, ylim=ylim_global)
            middle_cycle_plot_uri_late = make_cycle_scatter(per_cycle_df, cycle_idx=q3, title_prefix=f"Cycle {q3}", xlim=xlim_global, ylim=ylim_global)
    except Exception:
        middle_cycle_plot_uri = None
        middle_cycle_plot_uri_early = None
        middle_cycle_plot_uri_late = None
    first_cycle_plot_uri_loose = make_cycle_scatter(per_cycle_df, cycle_idx=per_cycle_df["cycle_idx"].min(), title_prefix="First cycle", xlim=None, ylim=None)
    latest_cycle_plot_uri_loose = make_cycle_scatter(per_cycle_df, title_prefix="Latest cycle", xlim=None, ylim=None)
    middle_cycle_plot_uri_loose = None
    middle_cycle_plot_uri_early_loose = None
    middle_cycle_plot_uri_late_loose = None
    try:
        cycles_sorted = sorted(per_cycle_df["cycle_idx"].dropna().unique().tolist())
        n_cyc = len(cycles_sorted)
        if n_cyc >= 3:
            mid_idx = cycles_sorted[n_cyc//2]
            middle_cycle_plot_uri_loose = make_cycle_scatter(per_cycle_df, cycle_idx=mid_idx, title_prefix=f"Cycle {mid_idx}", xlim=None, ylim=None)
        if n_cyc >= 4:
            q1_idx = max(1, n_cyc//4)
            q3_idx = min(n_cyc-2, (3*n_cyc)//4)
            q1 = cycles_sorted[q1_idx]
            q3 = cycles_sorted[q3_idx]
            middle_cycle_plot_uri_early_loose = make_cycle_scatter(per_cycle_df, cycle_idx=q1, title_prefix=f"Cycle {q1}", xlim=None, ylim=None)
            middle_cycle_plot_uri_late_loose = make_cycle_scatter(per_cycle_df, cycle_idx=q3, title_prefix=f"Cycle {q3}", xlim=None, ylim=None)
    except Exception:
        middle_cycle_plot_uri_loose = None
        middle_cycle_plot_uri_early_loose = None
        middle_cycle_plot_uri_late_loose = None
    stable_scatter_uri = make_stable_cluster_scatter(feat_raw, stability_df)

    print("[Report] Compiling HTML ...")
    write_report(
        outdir=args.outdir,
        feat_raw=feat_raw,
        clustered=clustered,
        temp_assets={
            "p_kruskal": p_kruskal,
            "rho": rho,
            "p_spear": p_spear,
            "box": temp_box_uri,
            "scatter": temp_scatter_uri,
        },
        cyc=cyc,
        per_cycle_df=per_cycle_df,
        stability_df=stability_df,
        unstable_df=unstable_df,
        cycle_plots=cycle_plots,
        delta_trend_assets=delta_trend_assets,
        charge_end_hot_assets=charge_end_hot_assets,
        hybrid_soc_assets=hybrid_soc_assets,
        global_voltage_plot=global_voltage_plot,
        cluster_voltage_plots=cluster_voltage_plots,
        stability_metrics=stability_metrics,
        cycle_summary_df=cycle_summary_df,
        cycle_kpi_charts=cycle_kpi_charts,
        change_stats_df=change_stats,
        rack_images={"clusters": rack_cluster_uri, "temp": rack_temp_uri},
        structure_info=structure_info,
        convergence_artifacts=convergence_artifacts,
        most_outlier_cells=most_outlier_cells,
        potential_abnormal_cells=potential_abnormal_cells,
        convergence_artifacts_removed=convergence_artifacts_removed,
        cluster_slope_compare=cluster_slope_compare,
        excluded_cells_effect=excluded_cells_effect,
        stable_scatter_uri=stable_scatter_uri,
        first_cycle_plot_uri=first_cycle_plot_uri,
        middle_cycle_plot_uri=middle_cycle_plot_uri,
        middle_cycle_plot_uri_early=middle_cycle_plot_uri_early,
        middle_cycle_plot_uri_late=middle_cycle_plot_uri_late,
        first_cycle_plot_uri_loose=first_cycle_plot_uri_loose,
        middle_cycle_plot_uri_loose=middle_cycle_plot_uri_loose,
        middle_cycle_plot_uri_early_loose=middle_cycle_plot_uri_early_loose,
        middle_cycle_plot_uri_late_loose=middle_cycle_plot_uri_late_loose,
        latest_cycle_plot_uri_loose=latest_cycle_plot_uri_loose,
        latest_cycle_plot_uri=latest_cycle_plot_uri,
        first_cycle_plot_uri_voltage_only=first_cycle_plot_uri_v,
        latest_cycle_plot_uri_voltage_only=latest_cycle_plot_uri_v,
        stable_scatter_uri_voltage_only=stable_scatter_uri_v,
        stability_df_voltage_only=stability_df_v,
        stability_metrics_voltage_only=stability_metrics_v,
        per_cycle_df_voltage_only=per_cycle_df_v,
        rack_images_voltage_only=rack_images_voltage_only,
        pack_std_compare_uri=pack_std_compare_uri,
    )

    print("Done. Output directory:", args.outdir)
    print("Key files: report_voltage_first.html")

if __name__ == "__main__":
    main()
