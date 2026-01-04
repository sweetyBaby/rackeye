
from typing import Dict, Optional, Tuple
import pandas as pd
from .legacy_cells_aux import analyze_aux_folder_v3_style

def analyze_aux(aux_dir: str,
                v_min: float = None, v_max: float = None,
                hampel_window_s: float = 8.0, hampel_n_sigma: float = 6.0,
                jump_thresh_arg: float = float("nan"),
                plateau_window_s: float = 3.0, flat_slope_max_vps: float = 0.01, flat_std_max: float = 5.0,
                ramp_window_s: float = 3.0, ramp_slope_min_vps: float = 0.02, ramp_std_max: float = 20.0,
                buffer_min_s: float = 1.0, min_segment_duration_s: float = 60.0,
                min_gap_samples: int = 2, prepost_search_s: float = 300.0,
                time_window: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None) -> Dict[str, object]:
    """
    Thin wrapper to keep the same behavior as the legacy script.
    Returns dict: {"aux_data","aux_events","aux_img_b64","aux_meta"}.
    """
    return analyze_aux_folder_v3_style(
        aux_dir,
        v_min=v_min, v_max=v_max,
        hampel_window_s=hampel_window_s, hampel_n_sigma=hampel_n_sigma,
        jump_thresh_arg=jump_thresh_arg,
        plateau_window_s=plateau_window_s, flat_slope_max_vps=flat_slope_max_vps, flat_std_max=flat_std_max,
        ramp_window_s=ramp_window_s, ramp_slope_min_vps=ramp_slope_min_vps, ramp_std_max=ramp_std_max,
        buffer_min_s=buffer_min_s, min_segment_duration_s=min_segment_duration_s,
        min_gap_samples=min_gap_samples, prepost_search_s=prepost_search_s,
        time_window=time_window
    )
