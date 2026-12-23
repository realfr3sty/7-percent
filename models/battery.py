"""Strongly typed battery readings, statuses, hardware metadata, and session models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional


class BatteryStatus(str, Enum):
    """Normalized computer battery status."""

    CHARGING = "charging"
    DISCHARGING = "discharging"
    FULL = "full"
    NOT_CHARGING = "not_charging"
    NO_BATTERY = "no_battery"
    UNKNOWN = "unknown"

    @property
    def display_label(self) -> str:
        return {
            BatteryStatus.CHARGING: "Charging",
            BatteryStatus.DISCHARGING: "Discharging",
            BatteryStatus.FULL: "Fully Charged",
            BatteryStatus.NOT_CHARGING: "Not Charging",
            BatteryStatus.NO_BATTERY: "No Battery Detected",
            BatteryStatus.UNKNOWN: "Unknown",
        }[self]


@dataclass(frozen=True)
class BatteryReading:
    """Single point-in-time battery measurement from the operating system.

    Optional hardware fields MUST remain None when the operating system does not
    expose reliable measurements. Never populate unavailable fields with defaults
    or estimates.
    """

    timestamp: float  # Unix epoch seconds (UTC)
    percentage: Optional[float]  # 0.0 - 100.0
    status: BatteryStatus
    plugged_in: Optional[bool]
    remaining_seconds: Optional[int] = None  # Time to empty (discharging) or full (charging)
    power_watts: Optional[float] = None  # Signed or positive electrical power (W), OS-reported only
    voltage_volts: Optional[float] = None  # Terminal voltage (V), OS-reported only
    temperature_c: Optional[float] = None  # Battery temperature (°C), OS-reported only
    health_percent: Optional[float] = None  # FullCharge / Design capacity * 100, OS-reported only
    design_capacity_mwh: Optional[int] = None
    full_charge_capacity_mwh: Optional[int] = None
    cycle_count: Optional[int] = None
    chemistry: Optional[str] = None
    source: str = "unknown"
    id: Optional[int] = None

    @property
    def utc_datetime(self) -> datetime:
        return datetime.fromtimestamp(self.timestamp, tz=timezone.utc)

    @property
    def local_datetime(self) -> datetime:
        return datetime.fromtimestamp(self.timestamp).astimezone()

    @property
    def has_battery(self) -> bool:
        return self.status != BatteryStatus.NO_BATTERY and self.percentage is not None


@dataclass(frozen=True)
class PlatformCapabilities:
    """Describes the detected host OS and monitoring backend."""

    os_name: str
    os_version: str
    machine: str
    provider_name: str
    has_battery: bool
    supports_power_watts: bool = False
    supports_temperature: bool = False
    supports_health: bool = False
    supports_design_capacity: bool = False
    supports_cycle_count: bool = False
    supports_chemistry: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class BatterySession:
    """Recorded charging or discharging session derived from real readings."""

    id: Optional[int]
    session_type: str  # "charging" | "discharging"
    start_time: float
    end_time: Optional[float]
    start_percent: float
    end_percent: Optional[float]
    duration_seconds: float
    percent_delta: float  # Gained (>0) for charging, lost (>0) for discharging
    rate_percent_per_hour: Optional[float]  # Derived strictly from actual delta / duration
    is_active: bool
    avg_power_watts: Optional[float] = None  # Only populated when OS reported real power readings
    ended_reason: str = "state_change"  # "active" | "state_change" | "sleep_gap" | "shutdown"

    @property
    def start_local(self) -> datetime:
        return datetime.fromtimestamp(self.start_time).astimezone()

    @property
    def end_local(self) -> Optional[datetime]:
        if self.end_time is None:
            return None
        return datetime.fromtimestamp(self.end_time).astimezone()


@dataclass(frozen=True)
class QuickStats:
    """Summary statistics calculated strictly from recorded SQLite readings."""

    reading_count: int
    current_percent: Optional[float]
    highest_percent: Optional[float]
    lowest_percent: Optional[float]
    average_percent: Optional[float]
    total_charging_seconds: float
    total_discharging_seconds: float
    first_reading_time: Optional[float]
    last_reading_time: Optional[float]
