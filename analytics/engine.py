"""Battery analytics engine computed strictly from real recorded SQLite history."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from models.battery import BatteryReading, BatterySession, BatteryStatus, QuickStats


@dataclass(frozen=True)
class DailyAnalyticsPoint:
    date_label: str  # YYYY-MM-DD
    average_percent: float
    min_percent: float
    max_percent: float
    reading_count: int
    charging_seconds: float
    discharging_seconds: float


@dataclass(frozen=True)
class PeriodComparison:
    label: str
    current_avg_percent: Optional[float]
    previous_avg_percent: Optional[float]
    current_charging_seconds: float
    previous_charging_seconds: float
    current_discharging_seconds: float
    previous_discharging_seconds: float
    current_reading_count: int
    previous_reading_count: int


@dataclass(frozen=True)
class AnalyticsSummary:
    has_data: bool
    daily_points: list[DailyAnalyticsPoint]
    avg_charging_rate_pct_per_hr: Optional[float]
    avg_discharging_rate_pct_per_hr: Optional[float]
    avg_charging_power_watts: Optional[float]
    avg_discharging_power_watts: Optional[float]
    weekly_comparison: PeriodComparison
    monthly_comparison: PeriodComparison


def format_duration(seconds: float) -> str:
    """Format seconds into compact human-readable duration (e.g. '2h 14m' or '45s')."""
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total}s"
    hours, rem = divmod(total, 3600)
    minutes = rem // 60
    if hours >= 24:
        days, rem_h = divmod(hours, 24)
        return f"{days}d {rem_h}h"
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def compute_quick_stats(
    readings: list[BatteryReading],
    charging_sessions: list[BatterySession],
    discharging_sessions: list[BatterySession],
) -> QuickStats:
    """Calculate dashboard summary metrics exclusively from actual recordings."""
    valid = [r for r in readings if r.percentage is not None]
    if not valid:
        return QuickStats(
            reading_count=0,
            current_percent=None,
            highest_percent=None,
            lowest_percent=None,
            average_percent=None,
            total_charging_seconds=sum(s.duration_seconds for s in charging_sessions),
            total_discharging_seconds=sum(s.duration_seconds for s in discharging_sessions),
            first_reading_time=None,
            last_reading_time=None,
        )

    pcts = [float(r.percentage) for r in valid if r.percentage is not None]
    return QuickStats(
        reading_count=len(valid),
        current_percent=round(pcts[-1], 1),
        highest_percent=round(max(pcts), 1),
        lowest_percent=round(min(pcts), 1),
        average_percent=round(sum(pcts) / len(pcts), 1),
        total_charging_seconds=sum(s.duration_seconds for s in charging_sessions),
        total_discharging_seconds=sum(s.duration_seconds for s in discharging_sessions),
        first_reading_time=valid[0].timestamp,
        last_reading_time=valid[-1].timestamp,
    )


def _avg_optional(values: list[Optional[float]]) -> Optional[float]:
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return None
    return round(sum(clean) / len(clean), 2)


def _build_period_comparison(
    label: str,
    readings: list[BatteryReading],
    charging_sessions: list[BatterySession],
    discharging_sessions: list[BatterySession],
    now_ts: float,
    days: int,
) -> PeriodComparison:
    window = days * 86400.0
    cur_start = now_ts - window
    prev_start = now_ts - (2 * window)

    cur_r = [float(r.percentage) for r in readings if r.percentage is not None and r.timestamp >= cur_start]
    prev_r = [float(r.percentage) for r in readings if r.percentage is not None and prev_start <= r.timestamp < cur_start]

    cur_chg = sum(s.duration_seconds for s in charging_sessions if s.start_time >= cur_start)
    prev_chg = sum(s.duration_seconds for s in charging_sessions if prev_start <= s.start_time < cur_start)

    cur_dis = sum(s.duration_seconds for s in discharging_sessions if s.start_time >= cur_start)
    prev_dis = sum(s.duration_seconds for s in discharging_sessions if prev_start <= s.start_time < cur_start)

    return PeriodComparison(
        label=label,
        current_avg_percent=round(sum(cur_r) / len(cur_r), 1) if cur_r else None,
        previous_avg_percent=round(sum(prev_r) / len(prev_r), 1) if prev_r else None,
        current_charging_seconds=cur_chg,
        previous_charging_seconds=prev_chg,
        current_discharging_seconds=cur_dis,
        previous_discharging_seconds=prev_dis,
        current_reading_count=len(cur_r),
        previous_reading_count=len(prev_r),
    )


def compute_analytics(
    readings: list[BatteryReading],
    charging_sessions: list[BatterySession],
    discharging_sessions: list[BatterySession],
    now_ts: Optional[float] = None,
) -> AnalyticsSummary:
    """Compute daily, session-rate, and period comparisons strictly from recorded data."""
    if now_ts is None:
        now_ts = datetime.now().timestamp()

    valid = [r for r in readings if r.percentage is not None]
    if not valid:
        empty_week = _build_period_comparison("Last 7 Days vs Prior 7 Days", [], [], [], now_ts, 7)
        empty_month = _build_period_comparison("Last 30 Days vs Prior 30 Days", [], [], [], now_ts, 30)
        return AnalyticsSummary(
            has_data=False,
            daily_points=[],
            avg_charging_rate_pct_per_hr=None,
            avg_discharging_rate_pct_per_hr=None,
            avg_charging_power_watts=None,
            avg_discharging_power_watts=None,
            weekly_comparison=empty_week,
            monthly_comparison=empty_month,
        )

    day_pcts: dict[str, list[float]] = defaultdict(list)
    day_charging: dict[str, float] = defaultdict(float)
    day_discharging: dict[str, float] = defaultdict(float)

    for r in valid:
        day_key = datetime.fromtimestamp(r.timestamp).strftime("%Y-%m-%d")
        day_pcts[day_key].append(float(r.percentage))

    for s in charging_sessions:
        day_key = datetime.fromtimestamp(s.start_time).strftime("%Y-%m-%d")
        day_charging[day_key] += s.duration_seconds
        day_pcts.setdefault(day_key, [])

    for s in discharging_sessions:
        day_key = datetime.fromtimestamp(s.start_time).strftime("%Y-%m-%d")
        day_discharging[day_key] += s.duration_seconds
        day_pcts.setdefault(day_key, [])

    daily_points: list[DailyAnalyticsPoint] = []
    for day_key in sorted(day_pcts.keys()):
        pcts = day_pcts[day_key]
        if not pcts:
            continue
        daily_points.append(
            DailyAnalyticsPoint(
                date_label=day_key,
                average_percent=round(sum(pcts) / len(pcts), 1),
                min_percent=round(min(pcts), 1),
                max_percent=round(max(pcts), 1),
                reading_count=len(pcts),
                charging_seconds=day_charging.get(day_key, 0.0),
                discharging_seconds=day_discharging.get(day_key, 0.0),
            )
        )

    # Filter meaningful positive rates for averages
    chg_rates = [s.rate_percent_per_hour for s in charging_sessions if s.rate_percent_per_hour is not None and s.rate_percent_per_hour > 0]
    dis_rates = [s.rate_percent_per_hour for s in discharging_sessions if s.rate_percent_per_hour is not None and s.rate_percent_per_hour > 0]

    chg_watts = [s.avg_power_watts for s in charging_sessions if s.avg_power_watts is not None]
    dis_watts = [s.avg_power_watts for s in discharging_sessions if s.avg_power_watts is not None]

    # Also incorporate instantaneous real readings with power_watts if sessions haven't closed yet
    if not chg_watts:
        chg_watts = [r.power_watts for r in valid if r.status == BatteryStatus.CHARGING and r.power_watts is not None]
    if not dis_watts:
        dis_watts = [r.power_watts for r in valid if r.status == BatteryStatus.DISCHARGING and r.power_watts is not None]

    return AnalyticsSummary(
        has_data=True,
        daily_points=daily_points,
        avg_charging_rate_pct_per_hr=_avg_optional(chg_rates),
        avg_discharging_rate_pct_per_hr=_avg_optional(dis_rates),
        avg_charging_power_watts=_avg_optional(chg_watts),
        avg_discharging_power_watts=_avg_optional(dis_watts),
        weekly_comparison=_build_period_comparison(
            "Last 7 Days vs Prior 7 Days", valid, charging_sessions, discharging_sessions, now_ts, 7
        ),
        monthly_comparison=_build_period_comparison(
            "Last 30 Days vs Prior 30 Days", valid, charging_sessions, discharging_sessions, now_ts, 30
        ),
    )


def range_key_to_bounds(range_key: str, now_ts: Optional[float] = None) -> tuple[Optional[float], Optional[float]]:
    """Convert filter preset key to (start_time, end_time) unix timestamps."""
    now = datetime.now().timestamp() if now_ts is None else now_ts
    mapping = {
        "1h": timedelta(hours=1),
        "6h": timedelta(hours=6),
        "12h": timedelta(hours=12),
        "24h": timedelta(hours=24),
        "7d": timedelta(days=7),
        "30d": timedelta(days=30),
    }
    if range_key in mapping:
        return now - mapping[range_key].total_seconds(), now
    return None, None
