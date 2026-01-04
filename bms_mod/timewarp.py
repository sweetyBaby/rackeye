"""Utilities for compressing long idle periods on time axes.

This module detects long gaps between charge/discharge segments and provides
helpers to warp timelines (data series, event timestamps) so that charts can
shrink those idle spans while keeping earlier/later portions intact.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

_CHARGE_START_EVTS = {"charge_start"}
_CHARGE_END_EVTS = {"charge_end"}
_DISCHARGE_START_EVTS = {"discharge_start"}
_DISCHARGE_END_EVTS = {"discharge_end"}
_START_EVENTS = _CHARGE_START_EVTS | _DISCHARGE_START_EVTS
_END_EVENTS = _CHARGE_END_EVTS | _DISCHARGE_END_EVTS


@dataclass
class TimeWarpSegment:
    """Represents a compressed idle segment on the original timeline."""

    start: pd.Timestamp  # idle start (end event time)
    end: pd.Timestamp  # idle end (next start event time)
    base_type: str  # 'charge' or 'discharge'
    original_duration: pd.Timedelta
    compressed_duration: pd.Timedelta
    ratio: float  # compressed_duration / original_duration
    delta: pd.Timedelta  # amount removed from the axis
    start_ns: int
    end_ns: int
    compressed_duration_ns: int
    delta_ns: int
    shift_before_ns: int
    display_start_ns: int
    display_end_ns: int

    @property
    def display_start(self) -> pd.Timestamp:
        return pd.to_datetime(self.display_start_ns)

    @property
    def display_end(self) -> pd.Timestamp:
        return pd.to_datetime(self.display_end_ns)

    @property
    def compression_factor(self) -> float:
        """How many times shorter the idle span becomes (>1 means compressed)."""
        if self.compressed_duration.total_seconds() <= 0:
            return float("inf")
        return self.original_duration.total_seconds() / self.compressed_duration.total_seconds()


def _prepare_events(events_df: pd.DataFrame) -> pd.DataFrame:
    ev = events_df.copy()
    ev["time"] = pd.to_datetime(ev["time"], errors="coerce")
    ev = ev.dropna(subset=["time"])
    ev = ev.sort_values("time").reset_index(drop=True)
    return ev


def _max_segment_duration(ev: pd.DataFrame, start_types: set[str], end_types: set[str]) -> pd.Timedelta:
    current_start: Optional[pd.Timestamp] = None
    max_duration = pd.Timedelta(0)
    for _, row in ev.iterrows():
        et = str(row.get("event_type", ""))
        t = row["time"]
        if et in start_types:
            current_start = t
        elif et in end_types and current_start is not None:
            diff = t - current_start
            if diff > pd.Timedelta(0) and diff > max_duration:
                max_duration = diff
            current_start = None
    return max_duration


def compute_time_warp_segments(
    events_df: Optional[pd.DataFrame],
    min_idle_factor: float = 3.0,
    target_factor: float = 2.0,
    data_start: Optional[pd.Timestamp] = None,
    data_end: Optional[pd.Timestamp] = None,
) -> List[TimeWarpSegment]:
    """Identify idle gaps to compress.

    Parameters
    ----------
    events_df: DataFrame with at least 'event_type' and 'time'.
    min_idle_factor: compress gaps longer than factor * max segment duration.
    target_factor: compressed gap duration will be factor * max segment duration.

    Returns
    -------
    List[TimeWarpSegment]
        Segments sorted by original start time. Empty list if nothing to compress.
    """
    if events_df is None or events_df.empty:
        return []
    ev = _prepare_events(events_df)
    if ev.empty:
        return []

    max_charge = _max_segment_duration(ev, _CHARGE_START_EVTS, _CHARGE_END_EVTS)
    max_discharge = _max_segment_duration(ev, _DISCHARGE_START_EVTS, _DISCHARGE_END_EVTS)

    def _to_naive(ts: Optional[pd.Timestamp]) -> Optional[pd.Timestamp]:
        if ts is None:
            return None
        try:
            ts = pd.to_datetime(ts)
        except Exception:
            return None
        if pd.isna(ts):
            return None
        if ts.tz is not None:
            ts = ts.tz_convert('UTC').tz_localize(None)
        return ts

    data_start = _to_naive(data_start)
    data_end = _to_naive(data_end)

    segments: List[dict] = []
    times = ev["time"].tolist()
    types = ev["event_type"].astype(str).tolist()
    for idx, (etype, t_start) in enumerate(zip(types, times)):
        if etype not in _END_EVENTS:
            continue
        base_type = "charge" if etype.startswith("charge") else "discharge"
        base_duration = max_charge if base_type == "charge" else max_discharge
        if base_duration <= pd.Timedelta(0):
            continue
        threshold = base_duration * float(min_idle_factor)
        for j in range(idx + 1, len(times)):
            next_type = types[j]
            if next_type not in _START_EVENTS:
                continue
            t_end = times[j]
            gap = t_end - t_start
            if gap <= pd.Timedelta(0):
                break
            if gap <= threshold:
                break
            target = base_duration * float(target_factor)
            if target <= pd.Timedelta(0):
                break
            if target >= gap:
                break
            ratio = float(target / gap)
            delta = gap - target
            start_ns = int(t_start.value)
            end_ns = int(t_end.value)
            comp_ns = int(target.value)
            delta_ns = int(delta.value)
            if delta_ns <= 0:
                break
            segments.append(
                {
                    "start": t_start,
                    "end": t_end,
                    "base_type": base_type,
                    "original_duration": gap,
                    "compressed_duration": target,
                    "ratio": ratio,
                    "delta": delta,
                    "start_ns": start_ns,
                    "end_ns": end_ns,
                    "compressed_ns": comp_ns,
                    "delta_ns": delta_ns,
                }
            )
            break

    # leading idle region: data start -> first event
    if data_start is not None and len(times):
        first_time = times[0]
        if first_time > data_start:
            first_type = types[0]
            base_type = "charge" if first_type.startswith("charge") else "discharge"
            base_duration = max_charge if base_type == "charge" else max_discharge
            if base_duration > pd.Timedelta(0):
                gap = first_time - data_start
                threshold = base_duration * float(min_idle_factor)
                if gap > threshold:
                    target = base_duration * float(target_factor)
                    if target > pd.Timedelta(0) and target < gap:
                        ratio = float(target / gap)
                        delta = gap - target
                        start_ns = int(data_start.value)
                        end_ns = int(first_time.value)
                        comp_ns = int(target.value)
                        delta_ns = int(delta.value)
                        if delta_ns > 0:
                            segments.append(
                                {
                                    "start": data_start,
                                    "end": first_time,
                                    "base_type": base_type,
                                    "original_duration": gap,
                                    "compressed_duration": target,
                                    "ratio": ratio,
                                    "delta": delta,
                                    "start_ns": start_ns,
                                    "end_ns": end_ns,
                                    "compressed_ns": comp_ns,
                                    "delta_ns": delta_ns,
                                }
                            )

    # trailing idle region: last event -> data end
    if data_end is not None and len(times):
        last_time = times[-1]
        if data_end > last_time:
            last_type = types[-1]
            base_type = "charge" if last_type.startswith("charge") else "discharge"
            base_duration = max_charge if base_type == "charge" else max_discharge
            if base_duration > pd.Timedelta(0):
                gap = data_end - last_time
                threshold = base_duration * float(min_idle_factor)
                if gap > threshold:
                    target = base_duration * float(target_factor)
                    if target > pd.Timedelta(0) and target < gap:
                        ratio = float(target / gap)
                        delta = gap - target
                        start_ns = int(last_time.value)
                        end_ns = int(data_end.value)
                        comp_ns = int(target.value)
                        delta_ns = int(delta.value)
                        if delta_ns > 0:
                            segments.append(
                                {
                                    "start": last_time,
                                    "end": data_end,
                                    "base_type": base_type,
                                    "original_duration": gap,
                                    "compressed_duration": target,
                                    "ratio": ratio,
                                    "delta": delta,
                                    "start_ns": start_ns,
                                    "end_ns": end_ns,
                                    "compressed_ns": comp_ns,
                                    "delta_ns": delta_ns,
                                }
                            )

    if not segments:
        return []

    segments.sort(key=lambda s: s["start"])
    result: List[TimeWarpSegment] = []
    shift = 0
    for seg in segments:
        start_ns = seg["start_ns"]
        comp_ns = seg["compressed_ns"]
        delta_ns = seg["delta_ns"]
        display_start_ns = start_ns - shift
        display_end_ns = display_start_ns + comp_ns
        result.append(
            TimeWarpSegment(
                start=seg["start"],
                end=seg["end"],
                base_type=seg["base_type"],
                original_duration=seg["original_duration"],
                compressed_duration=seg["compressed_duration"],
                ratio=seg["ratio"],
                delta=seg["delta"],
                start_ns=start_ns,
                end_ns=seg["end_ns"],
                compressed_duration_ns=comp_ns,
                delta_ns=delta_ns,
                shift_before_ns=shift,
                display_start_ns=display_start_ns,
                display_end_ns=display_end_ns,
            )
        )
        shift += delta_ns
    return result


def _to_naive_series(values) -> Tuple[pd.Series, Union[pd.Series, pd.Index, Sequence[pd.Timestamp]]]:
    if isinstance(values, pd.Series):
        ser = pd.to_datetime(values)
    else:
        ser = pd.Series(pd.to_datetime(values))
    if pd.api.types.is_datetime64tz_dtype(ser):
        ser = ser.dt.tz_convert('UTC').dt.tz_localize(None)
    return ser, values


def _wrap_datetime_result(data: np.ndarray, prototype):
    dt_index = pd.to_datetime(data)
    if isinstance(prototype, pd.Series):
        return pd.Series(dt_index.to_numpy(), index=prototype.index, name=prototype.name)
    if isinstance(prototype, pd.Index):
        return pd.DatetimeIndex(dt_index.to_numpy(), name=prototype.name)
    if np.isscalar(prototype):
        return dt_index[0]
    return dt_index


def apply_time_warp(
    values: Union[pd.Series, pd.Index, Sequence[pd.Timestamp]],
    segments: Sequence[TimeWarpSegment],
) -> Union[pd.Series, pd.Index, pd.DatetimeIndex]:
    """Warp a datetime sequence using precomputed segments."""
    if not segments:
        return pd.to_datetime(values)
    ser, proto = _to_naive_series(values)
    arr_dt = ser.to_numpy(dtype='datetime64[ns]')
    arr_int = arr_dt.astype('int64')
    res = arr_int.astype(np.float64)
    valid = ~np.isnat(arr_dt)
    orig = arr_int.copy()
    for seg in segments:
        start_ns = seg.start_ns
        end_ns = seg.end_ns
        ratio = seg.ratio
        delta_ns = seg.delta_ns
        if ratio <= 0 or delta_ns <= 0:
            continue
        mask_between = valid & (orig >= start_ns) & (orig < end_ns)
        if mask_between.any():
            res[mask_between] = seg.display_start_ns + (orig[mask_between] - start_ns) * ratio
        mask_after = valid & (orig >= end_ns)
        if mask_after.any():
            res[mask_after] -= delta_ns
    warped_int = res.astype(np.int64)
    warped_int[~valid] = arr_int[~valid]
    return _wrap_datetime_result(warped_int, proto)


def inverse_time_warp(
    values: Union[pd.Series, pd.Index, Sequence[pd.Timestamp]],
    segments: Sequence[TimeWarpSegment],
) -> Union[pd.Series, pd.Index, pd.DatetimeIndex]:
    """Map warped timestamps back to their original timeline."""
    if not segments:
        return pd.to_datetime(values)
    segs = list(segments)
    if not segs:
        return pd.to_datetime(values)
    ser, proto = _to_naive_series(values)
    arr_dt = ser.to_numpy(dtype='datetime64[ns]')
    arr_int = arr_dt.astype('int64')
    res = arr_int.astype(np.float64)
    valid = ~np.isnat(arr_dt)
    display = arr_int.copy()
    for seg in segs:
        display_start_ns = seg.display_start_ns
        display_end_ns = seg.display_end_ns
        start_ns = seg.start_ns
        ratio = seg.ratio
        delta_ns = seg.delta_ns
        if ratio <= 0 or delta_ns < 0:
            continue
        mask_between = valid & (display >= display_start_ns) & (display < display_end_ns)
        if mask_between.any():
            res[mask_between] = start_ns + (display[mask_between] - display_start_ns) / ratio
        mask_after = valid & (display >= display_end_ns)
        if mask_after.any():
            res[mask_after] += delta_ns
    warped_int = res.astype(np.int64)
    warped_int[~valid] = arr_int[~valid]
    return _wrap_datetime_result(warped_int, proto)


def setup_warped_time_axis(
    ax,
    segments: Sequence[TimeWarpSegment],
    display_fmt: str = "%m-%d\n%H:%M",
    original_fmt: str = "%m-%d\n%H:%M",
    display_label: str = "原始时间",
    original_label: str = "压缩后时间",
) -> None:
    """Configure axis tick labels so compressed spans are obvious.

    Bottom axis displays the original timeline (with compression markers);
    the secondary top axis shows the warped/compressed time scale.
    """
    import matplotlib.dates as mdates
    from matplotlib.ticker import FuncFormatter

    segments = [seg for seg in segments if seg is not None]
    if not segments:
        ax.xaxis.set_major_formatter(mdates.DateFormatter(display_fmt))
        ax.set_xlabel(display_label)
        return

    def _to_naive(ts: pd.Timestamp) -> pd.Timestamp:
        if ts.tz is not None:
            return ts.tz_convert('UTC').tz_localize(None)
        return ts

    segments = [
        TimeWarpSegment(
            start=_to_naive(seg.start),
            end=_to_naive(seg.end),
            base_type=seg.base_type,
            original_duration=seg.original_duration,
            compressed_duration=seg.compressed_duration,
            ratio=seg.ratio,
            delta=seg.delta,
            start_ns=int(_to_naive(seg.start).value),
            end_ns=int(_to_naive(seg.end).value),
            compressed_duration_ns=seg.compressed_duration_ns,
            delta_ns=seg.delta_ns,
            shift_before_ns=seg.shift_before_ns,
            display_start_ns=int(_to_naive(seg.display_start).value),
            display_end_ns=int(_to_naive(seg.display_end).value),
        )
        for seg in segments
    ]

    def _format_display(x, pos):
        try:
            dt_disp = pd.Timestamp(mdates.num2date(x))
        except Exception:
            return ""
        dt_disp = _to_naive(dt_disp)
        orig_series = pd.Series([dt_disp])
        original = inverse_time_warp(orig_series, segments).iloc[0]
        for seg in segments:
            if seg.display_start <= dt_disp <= seg.display_end:
                return f"{original.strftime(display_fmt)}\n×{seg.compression_factor:.1f}"
        return original.strftime(display_fmt)

    def _series_to_naive_py(series: pd.Series) -> np.ndarray:
        ser = pd.to_datetime(series)
        if pd.api.types.is_datetime64tz_dtype(ser):
            ser = ser.dt.tz_convert('UTC').dt.tz_localize(None)
        return np.array(ser.dt.to_pydatetime(), dtype=object)

    def _prepare_input(num):
        arr = np.asarray(num)
        orig_shape = arr.shape
        arr_flat = np.atleast_1d(arr).astype(float).reshape(-1)
        ser = pd.Series(pd.to_datetime(mdates.num2date(arr_flat)))
        if pd.api.types.is_datetime64tz_dtype(ser):
            ser = ser.dt.tz_convert('UTC').dt.tz_localize(None)
        return ser, orig_shape

    ax.xaxis.set_major_formatter(FuncFormatter(_format_display))
    ax.set_xlabel(display_label)

    def _display_to_original(num):
        ser, orig_shape = _prepare_input(num)
        orig = inverse_time_warp(ser, segments)
        out = np.asarray(mdates.date2num(_series_to_naive_py(orig)), dtype=float)
        if orig_shape == ():
            return float(out[0])
        return out.reshape(orig_shape)

    def _original_to_display(num):
        ser, orig_shape = _prepare_input(num)
        disp = apply_time_warp(ser, segments)
        out = np.asarray(mdates.date2num(_series_to_naive_py(disp)), dtype=float)
        if orig_shape == ():
            return float(out[0])
        return out.reshape(orig_shape)

    # 用户需求：去掉上方的压缩后刻度显示，保留底部原始时间轴

def annotate_compressed_regions(ax, segments: Sequence[TimeWarpSegment], text_y: float = 0.96) -> None:
    """Shade compressed spans and label the compression factor on the given axis."""
    if not segments:
        return
    transform = ax.get_xaxis_transform()
    for seg in segments:
        start = seg.display_start
        end = seg.display_end
        if not (pd.notna(start) and pd.notna(end) and end > start):
            continue
        ax.axvspan(start, end, color="#f5f5f5", alpha=0.4, linewidth=0.0)
        factor = seg.compression_factor
        if not np.isfinite(factor) or factor <= 1.01:
            continue
        label = (
            f"搁置压缩×{factor:.1f}\n"
            f"{seg.start:%m-%d %H:%M}→{seg.end:%m-%d %H:%M}"
        )
        midpoint = start + (end - start) / 2
        ax.text(
            midpoint,
            text_y,
            label,
            ha="center",
            va="top",
            fontsize=8,
            color="#444444",
            transform=transform,
            bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="0.6", alpha=0.75),
            clip_on=False,
        )
