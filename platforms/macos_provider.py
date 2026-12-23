"""macOS battery monitoring backend.

Uses:
1. `ioreg -r -c AppleSmartBattery -a` parsed safely via stdlib `plistlib`.
2. `pmset -g batt` for AC power state and remaining time confirmation.
3. `system_profiler SPPowerDataType -json` (cached) for chemistry/metadata if needed.
4. `psutil.sensors_battery()` as a lightweight fast cross-check.

Never fabricates unsupported hardware values; unavailable fields remain None.
"""

from __future__ import annotations

import json
import logging
import platform
import plistlib
import re
import subprocess
import sys
import time
from typing import Any, Optional

from models.battery import BatteryReading, BatteryStatus, PlatformCapabilities
from models.bluetooth import BluetoothBatteryDevice
from platforms.macos_bluetooth import read_connected_bluetooth_batteries
from platforms.base import (
    BatteryProvider,
    clamp_percentage,
    compute_health_percent,
    derive_status,
    sanitize_power_watts,
    sanitize_remaining_seconds,
    sanitize_temperature_c,
)

logger = logging.getLogger("sevenpercent.platforms.macos")


def parse_pmset_batt(output: str) -> dict[str, Any]:
    """Parse `pmset -g batt` output into structured dict."""
    info: dict[str, Any] = {}
    if not output:
        return info
    if "AC Power" in output:
        info["plugged_in"] = True
    elif "Battery Power" in output:
        info["plugged_in"] = False

    if "InternalBattery" not in output:
        info["has_internal_battery"] = False
        return info
    info["has_internal_battery"] = True

    pct_match = re.search(r"(\d{1,3})%", output)
    if pct_match:
        info["percentage"] = clamp_percentage(float(pct_match.group(1)))

    lower = output.lower()
    if "discharging" in lower:
        info["is_discharging"] = True
    elif "finishing charge" in lower or "; charging;" in lower:
        info["is_charging"] = True
    elif "; charged;" in lower:
        info["is_full"] = True
    elif "not charging" in lower:
        info["is_not_charging"] = True

    time_match = re.search(r"(\d+):(\d+)\s+remaining", output)
    if time_match:
        hours, mins = int(time_match.group(1)), int(time_match.group(2))
        info["remaining_seconds"] = sanitize_remaining_seconds(hours * 3600 + mins * 60)

    return info


def parse_ioreg_smart_battery(raw_plist_bytes: bytes) -> dict[str, Any]:
    """Parse `ioreg -r -c AppleSmartBattery -a` XML plist output.

    Handles both Intel Macs and Apple Silicon Macs carefully:
    - Apple Silicon often reports `CurrentCapacity` as 0-100 (%) and raw mAh in
      `AppleRawCurrentCapacity` / `AppleRawMaxCapacity` / `NominalChargeCapacity`.
    - `Voltage` is in mV, `InstantAmperage`/`Amperage` is in mA (signed 64-bit).
    - `Temperature` is in centi-Kelvin (e.g. 3015 => 28.35°C) on Intel/Apple Silicon.
    """
    if not raw_plist_bytes:
        return {}
    entries = plistlib.loads(raw_plist_bytes)
    if isinstance(entries, dict):
        data = entries
    elif isinstance(entries, list) and entries and isinstance(entries[0], dict):
        data = entries[0]
    else:
        return {}

    result: dict[str, Any] = {"has_internal_battery": True}

    raw_cur = data.get("AppleRawCurrentCapacity")
    raw_max = data.get("AppleRawMaxCapacity") or data.get("NominalChargeCapacity")
    cur_cap = data.get("CurrentCapacity")
    max_cap = data.get("MaxCapacity")
    design_cap = data.get("DesignCapacity")

    # Percentage calculation:
    # Keep macOS calibrated CurrentCapacity/MaxCapacity separate from raw hardware
    # cell ratio (AppleRawCurrentCapacity/AppleRawMaxCapacity), which routinely
    # reads 2-6% lower than the macOS menu bar even when charged to 100%.
    if isinstance(cur_cap, (int, float)) and isinstance(max_cap, (int, float)) and max_cap > 0:
        result["calibrated_percentage"] = clamp_percentage((cur_cap / max_cap) * 100.0)
        result["percentage"] = result["calibrated_percentage"]
    if isinstance(raw_cur, (int, float)) and isinstance(raw_max, (int, float)) and raw_max > 0:
        result["raw_percentage"] = clamp_percentage((raw_cur / raw_max) * 100.0)
        if "percentage" not in result:
            result["percentage"] = result["raw_percentage"]

    if isinstance(data.get("ExternalConnected"), bool):
        result["plugged_in"] = data["ExternalConnected"]
    if isinstance(data.get("IsCharging"), bool):
        result["is_charging"] = data["IsCharging"]
    if isinstance(data.get("FullyCharged"), bool):
        result["is_full"] = data["FullyCharged"]

    # Remaining time (minutes, 65535 means calculating/unknown)
    time_rem = data.get("TimeRemaining")
    if isinstance(time_rem, int) and 0 < time_rem < 65535:
        result["remaining_seconds"] = sanitize_remaining_seconds(time_rem * 60)

    # Voltage (mV) and Amperage (mA, may wrap unsigned 64-bit on some macOS builds)
    voltage_mv = data.get("Voltage")
    amperage_ma = data.get("InstantAmperage")
    if amperage_ma is None:
        amperage_ma = data.get("Amperage")

    voltage_v: Optional[float] = None
    if isinstance(voltage_mv, (int, float)) and 2000 <= voltage_mv <= 30000:
        voltage_v = round(float(voltage_mv) / 1000.0, 3)
        result["voltage_volts"] = voltage_v

    if isinstance(amperage_ma, int) and voltage_v is not None:
        # Convert unsigned 64-bit negative representation to signed int
        if amperage_ma >= (1 << 63):
            amperage_ma -= 1 << 64
        watts = (abs(amperage_ma) / 1000.0) * voltage_v
        result["power_watts"] = sanitize_power_watts(watts)

    # Capacity in mWh (mAh * nominal voltage). If nominal voltage missing, leave None.
    full_mah = raw_max if isinstance(raw_max, (int, float)) and raw_max > 500 else None
    if full_mah is None and isinstance(max_cap, (int, float)) and max_cap > 500:
        full_mah = max_cap
    design_mah = design_cap if isinstance(design_cap, (int, float)) and design_cap > 500 else None

    if design_mah and full_mah:
        health = compute_health_percent(int(full_mah), int(design_mah))
        if health is not None:
            result["health_percent"] = health

    # Nominal voltage factor to convert mAh -> mWh if DesignCapacity/MaxCapacity present
    nominal_v = voltage_v if voltage_v is not None else (
        float(data["DesignVoltage"]) / 1000.0
        if isinstance(data.get("DesignVoltage"), (int, float)) and 2000 <= data["DesignVoltage"] <= 30000
        else None
    )
    if nominal_v:
        if design_mah:
            result["design_capacity_mwh"] = int(round(design_mah * nominal_v))
        if full_mah:
            result["full_charge_capacity_mwh"] = int(round(full_mah * nominal_v))

    # Cycle count
    cycles = data.get("CycleCount")
    if isinstance(cycles, int) and 0 <= cycles <= 10000:
        result["cycle_count"] = cycles

    # Temperature: AppleSmartBattery reports deci-Kelvin (e.g. 3015 = 301.5 K = 28.35 °C)
    # Only accept values that yield plausible battery operating temperatures.
    temp_raw = data.get("Temperature")
    if isinstance(temp_raw, (int, float)) and 2500 <= temp_raw <= 3700:
        result["temperature_c"] = sanitize_temperature_c((float(temp_raw) / 10.0) - 273.15)

    return result


class MacOSBatteryProvider(BatteryProvider):
    """Real macOS battery monitoring provider."""

    _STATIC_CACHE_TTL_SECONDS = 600.0

    def __init__(self) -> None:
        self._static_cache: dict[str, Any] = {}
        self._static_cache_ts: float = 0.0
        self._last_caps: dict[str, bool] = {}
        self._last_has_battery: Optional[bool] = None

    def _run_bytes(self, args: list[str], timeout: float = 4.0) -> bytes:
        try:
            proc = subprocess.run(args, capture_output=True, timeout=timeout, check=False)
            if proc.returncode == 0:
                return proc.stdout
        except Exception as exc:
            logger.debug("Command %s failed: %s", args[0], exc)
        return b""

    def _refresh_static_profiler(self, force: bool = False) -> None:
        now = time.time()
        if not force and (now - self._static_cache_ts) < self._STATIC_CACHE_TTL_SECONDS:
            return
        self._static_cache_ts = now
        out = self._run_bytes(["system_profiler", "SPPowerDataType", "-json"], timeout=8.0)
        if not out:
            return
        try:
            doc = json.loads(out.decode("utf-8", errors="replace"))
            items = doc.get("SPPowerDataType", [])
            for entry in items:
                if entry.get("_name") == "spbattery_information":
                    health_info = entry.get("sppower_battery_health_info", {})
                    max_cap_str = str(health_info.get("sppower_battery_health_maximum_capacity", ""))
                    m = re.search(r"(\d+(?:\.\d+)?)\s*%", max_cap_str)
                    if m:
                        self._static_cache["profiler_health_percent"] = float(m.group(1))
                    if entry.get("sppower_battery_charge_info"):
                        charge_info = entry["sppower_battery_charge_info"]
                        if charge_info.get("sppower_battery_model_info"):
                            pass
                    # Check chemistry if exposed
                    chem = entry.get("sppower_battery_chemistry")
                    if isinstance(chem, str) and chem.strip():
                        self._static_cache["chemistry"] = chem.strip()
        except Exception as exc:
            logger.debug("Failed parsing system_profiler SPPowerDataType: %s", exc)

    def read_bluetooth_devices(self) -> list[BluetoothBatteryDevice]:
        """Read real battery levels of connected Bluetooth devices exposed by macOS."""
        return read_connected_bluetooth_batteries()

    def read(self, force_refresh: bool = False) -> BatteryReading:
        now = time.time()
        if sys.platform != "darwin":
            return BatteryReading(
                timestamp=now,
                percentage=None,
                status=BatteryStatus.UNKNOWN,
                plugged_in=None,
                source="macos-unavailable",
            )

        ioreg_data: dict[str, Any] = {}
        raw_plist = self._run_bytes(["ioreg", "-r", "-c", "AppleSmartBattery", "-a"])
        if raw_plist:
            try:
                ioreg_data = parse_ioreg_smart_battery(raw_plist)
            except Exception as exc:
                logger.debug("Failed parsing AppleSmartBattery plist: %s", exc)

        pmset_out = self._run_bytes(["pmset", "-g", "batt"]).decode("utf-8", errors="replace")
        pmset_data = parse_pmset_batt(pmset_out)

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
        except Exception as exc:
            logger.debug("psutil.sensors_battery failed on macOS: %s", exc)

        has_battery = bool(
            ioreg_data.get("has_internal_battery")
            or pmset_data.get("has_internal_battery")
            or psutil_pct is not None
        )
        # Prefer macOS user-facing calibrated percentage so it matches the menu bar:
        # 1) pmset -g batt  2) ioreg CurrentCapacity/MaxCapacity  3) psutil  4) raw cell fallback
        percentage = pmset_data.get("percentage")
        if percentage is None:
            percentage = ioreg_data.get("calibrated_percentage")
        if percentage is None:
            percentage = psutil_pct
        if percentage is None:
            percentage = ioreg_data.get("raw_percentage")

        if not has_battery or percentage is None:
            self._last_has_battery = False
            return BatteryReading(
                timestamp=now,
                percentage=None,
                status=BatteryStatus.NO_BATTERY,
                plugged_in=pmset_data.get("plugged_in", psutil_plugged),
                source="macos-ioreg+pmset",
            )

        self._last_has_battery = True
        self._refresh_static_profiler(force=force_refresh)

        plugged_in = pmset_data.get("plugged_in")
        if plugged_in is None:
            plugged_in = ioreg_data.get("plugged_in", psutil_plugged)

        is_charging = ioreg_data.get("is_charging")
        if pmset_data.get("is_charging") is True:
            is_charging = True
        elif pmset_data.get("is_charging") is False or pmset_data.get("is_discharging") or pmset_data.get("is_not_charging"):
            is_charging = False
        if is_charging is None:
            is_charging = pmset_data.get("is_charging")

        is_full = bool(pmset_data.get("is_full") or ioreg_data.get("is_full"))
        if plugged_in is True and percentage >= 99.5 and not is_charging:
            is_full = True

        is_discharging = pmset_data.get("is_discharging")
        if is_discharging is None and plugged_in is False:
            is_discharging = True

        status = derive_status(
            percentage=percentage,
            plugged_in=plugged_in,
            is_charging_hint=is_charging,
            is_discharging_hint=is_discharging,
            is_full_hint=is_full and not bool(is_charging),
        )

        remaining = pmset_data.get("remaining_seconds")
        if remaining is None:
            remaining = ioreg_data.get("remaining_seconds", psutil_secs)
        if status not in (BatteryStatus.CHARGING, BatteryStatus.DISCHARGING):
            remaining = None

        # Prefer Apple's official System Information health figure when available
        health = self._static_cache.get("profiler_health_percent")
        if health is None:
            health = ioreg_data.get("health_percent")

        reading = BatteryReading(
            timestamp=now,
            percentage=percentage,
            status=status,
            plugged_in=plugged_in,
            remaining_seconds=remaining,
            power_watts=ioreg_data.get("power_watts"),
            voltage_volts=ioreg_data.get("voltage_volts"),
            temperature_c=ioreg_data.get("temperature_c"),
            health_percent=health,
            design_capacity_mwh=ioreg_data.get("design_capacity_mwh"),
            full_charge_capacity_mwh=ioreg_data.get("full_charge_capacity_mwh"),
            cycle_count=ioreg_data.get("cycle_count"),
            chemistry=self._static_cache.get("chemistry"),
            source="macos-ioreg+pmset",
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
            os_name="macOS",
            os_version=platform.mac_ver()[0] or platform.release(),
            machine=platform.machine(),
            provider_name="AppleSmartBattery (ioreg) + pmset + psutil",
            has_battery=bool(self._last_has_battery),
            supports_power_watts=self._last_caps.get("power", False),
            supports_temperature=self._last_caps.get("temperature", False),
            supports_health=self._last_caps.get("health", False),
            supports_design_capacity=self._last_caps.get("capacity", False),
            supports_cycle_count=self._last_caps.get("cycles", False),
            supports_chemistry=self._last_caps.get("chemistry", False),
            notes=[
                "Reads live hardware metrics from AppleSmartBattery via ioreg and pmset.",
                "Fields omitted by the host Mac's firmware remain unavailable rather than estimated.",
            ],
        )
