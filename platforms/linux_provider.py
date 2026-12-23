"""Linux sysfs + psutil battery monitoring backend.

Allows running and testing 7 percent honestly on Linux laptops or headless
desktop/container environments where no battery exists.
"""

from __future__ import annotations

import logging
import platform
import time
from pathlib import Path
from typing import Optional

from models.battery import BatteryReading, BatteryStatus, PlatformCapabilities
from platforms.base import (
    BatteryProvider,
    clamp_percentage,
    compute_health_percent,
    derive_status,
    sanitize_power_watts,
    sanitize_remaining_seconds,
    sanitize_temperature_c,
)

logger = logging.getLogger("sevenpercent.platforms.linux")

POWER_SUPPLY_ROOT = Path("/sys/class/power_supply")


def _read_text(path: Path) -> Optional[str]:
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None
    return None


def _read_int(path: Path) -> Optional[int]:
    txt = _read_text(path)
    if txt is None:
        return None
    try:
        return int(txt)
    except ValueError:
        return None


def parse_linux_power_supply(bat_dir: Path, ac_dirs: list[Path] | None = None) -> dict[str, object]:
    """Parse standard Linux sysfs battery attributes from a directory."""
    info: dict[str, object] = {}
    cap = _read_int(bat_dir / "capacity")
    if cap is not None:
        info["percentage"] = clamp_percentage(float(cap))

    status_raw = (_read_text(bat_dir / "status") or "").lower()
    if status_raw == "charging":
        info["is_charging"] = True
    elif status_raw == "discharging":
        info["is_discharging"] = True
    elif status_raw == "full":
        info["is_full"] = True
    elif status_raw == "not charging":
        info["is_not_charging"] = True

    if ac_dirs:
        for ac in ac_dirs:
            online = _read_int(ac / "online")
            if online is not None:
                info["plugged_in"] = online == 1
                break

    energy_full = _read_int(bat_dir / "energy_full")
    energy_design = _read_int(bat_dir / "energy_full_design")
    voltage_now = _read_int(bat_dir / "voltage_now")  # uV
    charge_full = _read_int(bat_dir / "charge_full")  # uAh
    charge_design = _read_int(bat_dir / "charge_full_design")  # uAh

    voltage_v: Optional[float] = None
    if voltage_now and 2_000_000 <= voltage_now <= 30_000_000:
        voltage_v = round(voltage_now / 1_000_000.0, 3)
        info["voltage_volts"] = voltage_v

    if energy_full and energy_design:
        full_mwh = int(round(energy_full / 1000.0))
        design_mwh = int(round(energy_design / 1000.0))
        info["full_charge_capacity_mwh"] = full_mwh
        info["design_capacity_mwh"] = design_mwh
        health = compute_health_percent(full_mwh, design_mwh)
        if health is not None:
            info["health_percent"] = health
    elif charge_full and charge_design and voltage_v:
        full_mwh = int(round((charge_full / 1000.0) * voltage_v))
        design_mwh = int(round((charge_design / 1000.0) * voltage_v))
        info["full_charge_capacity_mwh"] = full_mwh
        info["design_capacity_mwh"] = design_mwh
        health = compute_health_percent(full_mwh, design_mwh)
        if health is not None:
            info["health_percent"] = health

    power_now = _read_int(bat_dir / "power_now")  # uW
    current_now = _read_int(bat_dir / "current_now")  # uA
    if power_now is not None and power_now > 0:
        info["power_watts"] = sanitize_power_watts(power_now / 1_000_000.0)
    elif current_now is not None and current_now > 0 and voltage_v is not None:
        info["power_watts"] = sanitize_power_watts((current_now / 1_000_000.0) * voltage_v)

    cycles = _read_int(bat_dir / "cycle_count")
    if cycles is not None and 0 <= cycles <= 10000:
        info["cycle_count"] = cycles

    tech = _read_text(bat_dir / "technology")
    if tech and tech.lower() != "unknown":
        info["chemistry"] = tech

    temp_raw = _read_int(bat_dir / "temp")  # tenths of degree Celsius
    if temp_raw is not None:
        info["temperature_c"] = sanitize_temperature_c(temp_raw / 10.0)

    return info


class LinuxBatteryProvider(BatteryProvider):
    """Real Linux battery monitoring provider using sysfs and psutil."""

    def __init__(self, power_supply_root: Path = POWER_SUPPLY_ROOT) -> None:
        self._root = power_supply_root
        self._last_has_battery: Optional[bool] = None
        self._last_caps: dict[str, bool] = {}

    def read(self) -> BatteryReading:
        now = time.time()
        bat_dirs: list[Path] = []
        ac_dirs: list[Path] = []
        if self._root.is_dir():
            for entry in sorted(self._root.iterdir()):
                ptype = (_read_text(entry / "type") or "").lower()
                if ptype == "battery":
                    bat_dirs.append(entry)
                elif ptype == "mains":
                    ac_dirs.append(entry)

        sysfs_data: dict[str, object] = {}
        if bat_dirs:
            sysfs_data = parse_linux_power_supply(bat_dirs[0], ac_dirs)

        psutil_pct: Optional[float] = None
        psutil_plugged: Optional[bool] = None
        psutil_secs: Optional[int] = None
        try:
            import psutil

            bat = psutil.sensors_battery()
            if bat is not None:
                psutil_pct = clamp_percentage(bat.percent)
                psutil_plugged = bool(bat.power_plugged) if bat.power_plugged is not None else None
                psutil_secs = sanitize_remaining_seconds(bat.secsleft)
        except Exception:
            pass

        percentage = sysfs_data.get("percentage")
        if percentage is None:
            percentage = psutil_pct

        if percentage is None:
            self._last_has_battery = False
            return BatteryReading(
                timestamp=now,
                percentage=None,
                status=BatteryStatus.NO_BATTERY,
                plugged_in=sysfs_data.get("plugged_in") if isinstance(sysfs_data.get("plugged_in"), bool) else psutil_plugged,
                source="linux-sysfs",
            )

        self._last_has_battery = True
        plugged_in = sysfs_data.get("plugged_in") if isinstance(sysfs_data.get("plugged_in"), bool) else psutil_plugged
        status = derive_status(
            percentage=float(percentage),
            plugged_in=plugged_in,
            is_charging_hint=bool(sysfs_data.get("is_charging")),
            is_discharging_hint=bool(sysfs_data.get("is_discharging")),
            is_full_hint=bool(sysfs_data.get("is_full")),
        )

        reading = BatteryReading(
            timestamp=now,
            percentage=float(percentage),
            status=status,
            plugged_in=plugged_in,
            remaining_seconds=psutil_secs if status in (BatteryStatus.CHARGING, BatteryStatus.DISCHARGING) else None,
            power_watts=sysfs_data.get("power_watts") if isinstance(sysfs_data.get("power_watts"), float) else None,
            voltage_volts=sysfs_data.get("voltage_volts") if isinstance(sysfs_data.get("voltage_volts"), float) else None,
            temperature_c=sysfs_data.get("temperature_c") if isinstance(sysfs_data.get("temperature_c"), float) else None,
            health_percent=sysfs_data.get("health_percent") if isinstance(sysfs_data.get("health_percent"), float) else None,
            design_capacity_mwh=sysfs_data.get("design_capacity_mwh") if isinstance(sysfs_data.get("design_capacity_mwh"), int) else None,
            full_charge_capacity_mwh=sysfs_data.get("full_charge_capacity_mwh") if isinstance(sysfs_data.get("full_charge_capacity_mwh"), int) else None,
            cycle_count=sysfs_data.get("cycle_count") if isinstance(sysfs_data.get("cycle_count"), int) else None,
            chemistry=sysfs_data.get("chemistry") if isinstance(sysfs_data.get("chemistry"), str) else None,
            source="linux-sysfs+psutil",
        )
        self._last_caps = {
            "power": reading.power_watts is not None,
            "temperature": reading.temperature_c is not None,
            "health": reading.health_percent is not None,
            "capacity": reading.design_capacity_mwh is not None,
            "cycles": reading.cycle_count is not None,
            "chemistry": reading.chemistry is not None,
        }
        return reading

    def get_capabilities(self) -> PlatformCapabilities:
        if self._last_has_battery is None:
            self.read()
        return PlatformCapabilities(
            os_name="Linux",
            os_version=platform.release(),
            machine=platform.machine(),
            provider_name="sysfs (/sys/class/power_supply) + psutil",
            has_battery=bool(self._last_has_battery),
            supports_power_watts=self._last_caps.get("power", False),
            supports_temperature=self._last_caps.get("temperature", False),
            supports_health=self._last_caps.get("health", False),
            supports_design_capacity=self._last_caps.get("capacity", False),
            supports_cycle_count=self._last_caps.get("cycles", False),
            supports_chemistry=self._last_caps.get("chemistry", False),
            notes=["Primary commercial packaging targets are Windows 10/11 and macOS; Linux sysfs is provided for development and testing."],
        )
