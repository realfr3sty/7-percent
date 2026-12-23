"""Notification rules engine with threshold hysteresis and duplicate suppression."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional

from config.constants import NOTIFICATION_HYSTERESIS_PERCENT
from models.battery import BatteryReading, BatteryStatus

logger = logging.getLogger("sevenpercent.notifications")


@dataclass(frozen=True)
class NotificationEvent:
    event_key: str
    title: str
    message: str
    severity: str  # "info" | "warning" | "critical" | "success"
    battery_percent: Optional[float]


class NotificationEvaluator:
    """Pure-Python notification evaluator with hysteresis to prevent repeat spam."""

    def __init__(
        self,
        settings_getter: Callable[[str], object],
        repository: object | None = None,
    ) -> None:
        self._get = settings_getter
        self._repo = repository
        self._last_plugged: Optional[bool] = None
        self._armed_low: dict[str, bool] = {"low_20": True, "critical_10": True}
        self._armed_high: dict[str, bool] = {"high_80": True, "full_100": True}

    def reset_state(self) -> None:
        self._last_plugged = None
        self._armed_low = {"low_20": True, "critical_10": True}
        self._armed_high = {"high_80": True, "full_100": True}

    def evaluate(self, reading: BatteryReading) -> list[NotificationEvent]:
        """Evaluate a real battery reading and return newly triggered notifications."""
        if not reading.has_battery or reading.percentage is None:
            return []

        if not bool(self._get("notifications_enabled")):
            self._last_plugged = reading.plugged_in
            return []

        events: list[NotificationEvent] = []
        pct = float(reading.percentage)
        plugged = reading.plugged_in

        # 1. Charger connected / disconnected transitions
        if self._last_plugged is not None and plugged is not None and plugged != self._last_plugged:
            if plugged and bool(self._get("notify_charger_connected")):
                events.append(
                    NotificationEvent(
                        event_key="charger_connected",
                        title="Charger Connected",
                        message=f"Power adapter connected at {pct:.0f}% battery.",
                        severity="info",
                        battery_percent=pct,
                    )
                )
            elif not plugged and bool(self._get("notify_charger_disconnected")):
                events.append(
                    NotificationEvent(
                        event_key="charger_disconnected",
                        title="Charger Disconnected",
                        message=f"Running on battery power ({pct:.0f}% remaining).",
                        severity="info",
                        battery_percent=pct,
                    )
                )
        self._last_plugged = plugged

        is_discharging = reading.status == BatteryStatus.DISCHARGING or plugged is False
        is_charging_or_ac = reading.status in (BatteryStatus.CHARGING, BatteryStatus.FULL) or plugged is True

        # 2. Low battery thresholds (with hysteresis re-arming)
        low_rules = [
            ("critical_10", "notify_critical_10", "notify_critical_10_threshold", "Critical Battery", "critical"),
            ("low_20", "notify_low_20", "notify_low_20_threshold", "Low Battery", "warning"),
        ]
        for key, enabled_key, threshold_key, title, severity in low_rules:
            threshold = float(self._get(threshold_key))
            if pct > threshold + NOTIFICATION_HYSTERESIS_PERCENT:
                self._armed_low[key] = True
            elif is_discharging and pct <= threshold and self._armed_low.get(key, True):
                if bool(self._get(enabled_key)):
                    events.append(
                        NotificationEvent(
                            event_key=key,
                            title=f"{title} ({pct:.0f}%)",
                            message=f"Battery level dropped to {pct:.0f}% (threshold: {threshold:.0f}%). Connect your charger soon.",
                            severity=severity,
                            battery_percent=pct,
                        )
                    )
                self._armed_low[key] = False
                # Suppress the higher "low" notification when critical fires simultaneously.
                if key == "critical_10":
                    self._armed_low["low_20"] = False

        # 3. High / full battery thresholds (with hysteresis re-arming)
        high_rules = [
            ("full_100", "notify_full_100", "notify_full_100_threshold", "Battery Fully Charged", "success"),
            ("high_80", "notify_high_80", "notify_high_80_threshold", "Charge Limit Reached", "info"),
        ]
        for key, enabled_key, threshold_key, title, severity in high_rules:
            threshold = float(self._get(threshold_key))
            if pct < threshold - NOTIFICATION_HYSTERESIS_PERCENT:
                self._armed_high[key] = True
            elif is_charging_or_ac and pct >= threshold and self._armed_high.get(key, True):
                if bool(self._get(enabled_key)):
                    events.append(
                        NotificationEvent(
                            event_key=key,
                            title=f"{title} ({pct:.0f}%)",
                            message=f"Battery reached {pct:.0f}% (threshold: {threshold:.0f}%).",
                            severity=severity,
                            battery_percent=pct,
                        )
                    )
                self._armed_high[key] = False
                if key == "full_100":
                    self._armed_high["high_80"] = False

        # Record triggered events in SQLite audit log if repository attached
        if self._repo is not None:
            for ev in events:
                try:
                    self._repo.log_notification(
                        event_key=ev.event_key,
                        title=ev.title,
                        message=ev.message,
                        battery_percent=ev.battery_percent,
                        timestamp=reading.timestamp,
                    )
                except Exception as exc:
                    logger.debug("Could not persist notification history: %s", exc)

        return events
