"""Hardware abstraction layer for OS-specific computer battery monitoring."""

from __future__ import annotations

import abc
import math
from typing import Optional

from models.battery import BatteryReading, BatteryStatus, PlatformCapabilities


def clamp_percentage(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    return round(max(0.0, min(100.0, num)), 2)


def compute_health_percent(
    full_charge_capacity_mwh: Optional[int],
    design_capacity_mwh: Optional[int],
) -> Optional[float]:
    """Calculate battery health only from positive, plausible OS capacity readings."""
    if not full_charge_capacity_mwh or not design_capacity_mwh:
        return None
    if design_capacity_mwh <= 0 or full_charge_capacity_mwh <= 0:
        return None
    ratio = (float(full_charge_capacity_mwh) / float(design_capacity_mwh)) * 100.0
    # Guard against corrupt firmware values (e.g. >130% or <1%).
    if ratio < 1.0 or ratio > 130.0:
        return None
    return round(min(100.0, ratio), 1)


def sanitize_remaining_seconds(secs: Optional[int]) -> Optional[int]:
    """Return remaining seconds only when finite and physically reasonable."""
    if secs is None:
        return None
    try:
        val = int(secs)
    except (TypeError, ValueError):
        return None
    # Reject psutil sentinel values (-1 unknown, -2 unlimited) and > 72h bogus estimates.
    if val <= 0 or val > 72 * 3600:
        return None
    return val


def sanitize_power_watts(watts: Optional[float]) -> Optional[float]:
    if watts is None:
        return None
    try:
        val = float(watts)
    except (TypeError, ValueError):
        return None
    if math.isnan(val) or math.isinf(val) or abs(val) > 500.0:
        return None
    return round(abs(val), 2)


def sanitize_temperature_c(temp_c: Optional[float]) -> Optional[float]:
    if temp_c is None:
        return None
    try:
        val = float(temp_c)
    except (TypeError, ValueError):
        return None
    if math.isnan(val) or math.isinf(val) or val < -10.0 or val > 95.0:
        return None
    return round(val, 1)


def derive_status(
    percentage: Optional[float],
    plugged_in: Optional[bool],
    is_charging_hint: Optional[bool] = None,
    is_discharging_hint: Optional[bool] = None,
    is_full_hint: Optional[bool] = None,
) -> BatteryStatus:
    """Resolve normalized BatteryStatus from OS flags without guessing."""
    if percentage is None:
        return BatteryStatus.NO_BATTERY
    if is_full_hint:
        return BatteryStatus.FULL
    if is_charging_hint:
        return BatteryStatus.CHARGING
    if is_discharging_hint:
        return BatteryStatus.DISCHARGING
    if plugged_in is True:
        if percentage >= 99.5:
            return BatteryStatus.FULL
        return BatteryStatus.NOT_CHARGING
    if plugged_in is False:
        return BatteryStatus.DISCHARGING
    return BatteryStatus.UNKNOWN


class BatteryProvider(abc.ABC):
    """Abstract interface implemented per operating system."""

    @abc.abstractmethod
    def read(self) -> BatteryReading:
        """Read current real-time battery state from the operating system."""

    @abc.abstractmethod
    def get_capabilities(self) -> PlatformCapabilities:
        """Return OS metadata and reliable hardware field capabilities."""
