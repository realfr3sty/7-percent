"""Charging and discharging session state machine with sleep/wake gap handling."""

from __future__ import annotations

import logging
from typing import Optional

from config.constants import (
    MIN_RATE_DURATION_SECONDS,
    SLEEP_GAP_MIN_SECONDS,
    SLEEP_GAP_MULTIPLIER,
)
from database.repository import BatteryRepository
from models.battery import BatteryReading, BatteryStatus

logger = logging.getLogger("sevenpercent.monitoring.sessions")


def compute_rate_percent_per_hour(percent_delta: float, duration_seconds: float) -> Optional[float]:
    """Compute real percentage change per hour only for meaningful durations."""
    if duration_seconds < MIN_RATE_DURATION_SECONDS:
        return None
    hours = duration_seconds / 3600.0
    if hours <= 0:
        return None
    return round(percent_delta / hours, 2)


class SessionTracker:
    """Tracks real charging and discharging sessions across samples and restarts."""

    def __init__(self, repository: BatteryRepository, sampling_interval_seconds: int = 30) -> None:
        self._repo = repository
        self._sampling_interval = sampling_interval_seconds
        self._active_type: Optional[str] = None
        self._active_id: Optional[int] = None
        self._start_time: float = 0.0
        self._start_percent: float = 0.0
        self._last_time: float = 0.0
        self._last_percent: float = 0.0
        self._recover_active_session()

    def set_sampling_interval(self, seconds: int) -> None:
        self._sampling_interval = max(5, int(seconds))

    @property
    def sleep_gap_threshold(self) -> float:
        return float(max(SLEEP_GAP_MIN_SECONDS, self._sampling_interval * SLEEP_GAP_MULTIPLIER))

    def _recover_active_session(self) -> None:
        for stype in ("charging", "discharging"):
            session = self._repo.get_active_session(stype)
            if session is not None and session.id is not None:
                self._active_type = stype
                self._active_id = session.id
                self._start_time = session.start_time
                self._start_percent = session.start_percent
                self._last_time = session.end_time if session.end_time is not None else session.start_time
                self._last_percent = session.end_percent if session.end_percent is not None else session.start_percent
                logger.info("Recovered active %s session #%d", stype, session.id)
                break

    def process_reading(self, reading: BatteryReading) -> None:
        """Advance session tracking using one real battery reading."""
        if not reading.has_battery or reading.percentage is None:
            return

        target_type: Optional[str] = None
        if reading.status == BatteryStatus.CHARGING:
            target_type = "charging"
        elif reading.status == BatteryStatus.DISCHARGING:
            target_type = "discharging"

        # Detect sleep/wake or prolonged downtime gap while a session is open.
        if self._active_id is not None and self._active_type is not None:
            gap = reading.timestamp - self._last_time
            if gap > self.sleep_gap_threshold:
                logger.info(
                    "Detected %.0fs sleep/downtime gap; closing %s session #%d",
                    gap,
                    self._active_type,
                    self._active_id,
                )
                self._finalize_active(reason="sleep_gap")
            elif target_type != self._active_type:
                # Close existing session cleanly at the transition reading.
                self._update_active(reading, is_active=False, ended_reason="state_change")
                self._clear_active()

        if target_type is None:
            return

        if self._active_id is None:
            self._active_type = target_type
            self._start_time = reading.timestamp
            self._start_percent = reading.percentage
            self._last_time = reading.timestamp
            self._last_percent = reading.percentage
            self._active_id = self._repo.create_session(
                session_type=target_type,
                start_time=reading.timestamp,
                start_percent=reading.percentage,
                power_watts=reading.power_watts,
            )
            logger.info("Started %s session #%d at %.1f%%", target_type, self._active_id, reading.percentage)
        else:
            self._update_active(reading, is_active=True, ended_reason="active")

    def _delta_for(self, session_type: str, start_pct: float, end_pct: float) -> float:
        if session_type == "charging":
            return round(max(0.0, end_pct - start_pct), 2)
        return round(max(0.0, start_pct - end_pct), 2)

    def _update_active(self, reading: BatteryReading, is_active: bool, ended_reason: str) -> None:
        if self._active_id is None or self._active_type is None or reading.percentage is None:
            return
        duration = max(0.0, reading.timestamp - self._start_time)
        delta = self._delta_for(self._active_type, self._start_percent, reading.percentage)
        rate = compute_rate_percent_per_hour(delta, duration)
        self._repo.update_session(
            session_type=self._active_type,
            session_id=self._active_id,
            end_time=reading.timestamp,
            end_percent=reading.percentage,
            duration_seconds=duration,
            percent_delta=delta,
            rate_percent_per_hour=rate,
            power_watts=reading.power_watts,
            is_active=is_active,
            ended_reason=ended_reason,
        )
        self._last_time = reading.timestamp
        self._last_percent = reading.percentage

    def _finalize_active(self, reason: str) -> None:
        if self._active_id is None or self._active_type is None:
            return
        duration = max(0.0, self._last_time - self._start_time)
        delta = self._delta_for(self._active_type, self._start_percent, self._last_percent)
        rate = compute_rate_percent_per_hour(delta, duration)
        self._repo.update_session(
            session_type=self._active_type,
            session_id=self._active_id,
            end_time=self._last_time,
            end_percent=self._last_percent,
            duration_seconds=duration,
            percent_delta=delta,
            rate_percent_per_hour=rate,
            power_watts=None,
            is_active=False,
            ended_reason=reason,
        )
        self._clear_active()

    def close_on_shutdown(self) -> None:
        if self._active_id is not None:
            self._finalize_active(reason="shutdown")

    def _clear_active(self) -> None:
        self._active_type = None
        self._active_id = None
        self._start_time = 0.0
        self._start_percent = 0.0
        self._last_time = 0.0
        self._last_percent = 0.0
