"""Windows 10 / 11 battery monitoring backend.

Uses:
1. psutil.sensors_battery() for fast cross-check percentage & AC state.
2. Win32 kernel32.GetSystemPowerStatus (ctypes) for accurate BatteryFlag charging
   vs. not-charging distinction and ACLineStatus.
3. PowerShell CIM queries against root\\wmi (BatteryStaticData,
   BatteryFullChargedCapacity, BatteryStatus, BatteryCycleCount) and
   Win32_Battery when exposed by the laptop's ACPI battery driver.

Unavailable fields remain None and are never fabricated.
"""

from __future__ import annotations

import ctypes
import json
import logging
import platform
import subprocess
import sys
import time
from typing import Any, Optional

from models.battery import BatteryReading, BatteryStatus, PlatformCapabilities
from platforms.base import (
    BatteryProvider,
    clamp_percentage,
    compute_health_percent,
    derive_status,
    sanitize_power_watts,
    sanitize_remaining_seconds,
)

logger = logging.getLogger("sevenpercent.platforms.windows")

# Win32 BatteryFlag bitmasks
BATTERY_FLAG_CHARGING = 0x08
BATTERY_FLAG_NO_BATTERY = 0x80
BATTERY_FLAG_UNKNOWN = 0xFF

# Win32_Battery chemistry map (SMBIOS / CIM standard codes)
WIN32_CHEMISTRY_MAP = {
    1: "Other",
    2: "Unknown",
    3: "Lead Acid",
    4: "Nickel Cadmium",
    5: "Nickel Metal Hydride",
    6: "Lithium-Ion",
    7: "Zinc Air",
    8: "Lithium Polymer",
}


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def parse_windows_cim_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Parse structured CIM JSON payload from Windows PowerShell query.

    Extracted as a pure helper so it can be unit-tested on any OS.
    """
    result: dict[str, Any] = {}

    static = payload.get("static")
    if isinstance(static, list) and static:
        static = static[0]
    if isinstance(static, dict):
        dc = static.get("DesignedCapacity")
        if isinstance(dc, (int, float)) and 1000 <= dc <= 300000:
            result["design_capacity_mwh"] = int(dc)

    full = payload.get("full")
    if isinstance(full, list) and full:
        full = full[0]
    if isinstance(full, dict):
        fcc = full.get("FullChargedCapacity")
        if isinstance(fcc, (int, float)) and 1000 <= fcc <= 300000:
            result["full_charge_capacity_mwh"] = int(fcc)

    cycle = payload.get("cycle")
    if isinstance(cycle, list) and cycle:
        cycle = cycle[0]
    if isinstance(cycle, dict):
        cc = cycle.get("CycleCount")
        if isinstance(cc, (int, float)) and 0 <= cc <= 10000:
            result["cycle_count"] = int(cc)

    bstat = payload.get("status")
    if isinstance(bstat, list) and bstat:
        bstat = bstat[0]
    if isinstance(bstat, dict):
        charge_rate_mw = bstat.get("ChargeRate")
        discharge_rate_mw = bstat.get("DischargeRate")
        voltage_mv = bstat.get("Voltage")
        if isinstance(charge_rate_mw, (int, float)) and charge_rate_mw > 0:
            result["power_watts"] = sanitize_power_watts(charge_rate_mw / 1000.0)
            result["is_charging"] = True
        elif isinstance(discharge_rate_mw, (int, float)) and discharge_rate_mw > 0:
            result["power_watts"] = sanitize_power_watts(discharge_rate_mw / 1000.0)
            result["is_discharging"] = True
        if isinstance(voltage_mv, (int, float)) and 2000 <= voltage_mv <= 30000:
            result["voltage_volts"] = round(float(voltage_mv) / 1000.0, 3)

    w32 = payload.get("win32")
    if isinstance(w32, list) and w32:
        w32 = w32[0]
    if isinstance(w32, dict):
        chem_code = w32.get("Chemistry")
        if isinstance(chem_code, int) and chem_code in WIN32_CHEMISTRY_MAP:
            chem = WIN32_CHEMISTRY_MAP[chem_code]
            if chem not in ("Other", "Unknown"):
                result["chemistry"] = chem
        est_runtime = w32.get("EstimatedRunTime")
        # 71582788 is Windows CIM sentinel for "unlimited / on AC"
        if isinstance(est_runtime, (int, float)) and 0 < est_runtime < 4320:
            result["estimated_runtime_seconds"] = int(est_runtime * 60)

    if "design_capacity_mwh" in result and "full_charge_capacity_mwh" in result:
        health = compute_health_percent(
            result["full_charge_capacity_mwh"],
            result["design_capacity_mwh"],
        )
        if health is not None:
            result["health_percent"] = health

    return result


class WindowsBatteryProvider(BatteryProvider):
    """Real Windows 10/11 battery provider."""

    _STATIC_CACHE_TTL_SECONDS = 600.0
    _DYNAMIC_WMI_TTL_SECONDS = 20.0

    def __init__(self) -> None:
        self._static_cache: dict[str, Any] = {}
        self._static_cache_ts: float = 0.0
        self._dynamic_cache: dict[str, Any] = {}
        self._dynamic_cache_ts: float = 0.0
        self._last_has_battery: Optional[bool] = None

    def _read_win32_power_status(self) -> Optional[_SYSTEM_POWER_STATUS]:
        if sys.platform != "win32":
            return None
        try:
            sps = _SYSTEM_POWER_STATUS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
                return sps
        except Exception as exc:
            logger.debug("GetSystemPowerStatus failed: %s", exc)
        return None

    def _query_cim_json(self, include_static: bool) -> dict[str, Any]:
        if sys.platform != "win32":
            return {}
        script_parts = [
            "$out = @{};",
            "try { $out.status = Get-CimInstance -Namespace root\\wmi -ClassName BatteryStatus -ErrorAction Stop | Select-Object ChargeRate,DischargeRate,Voltage,Charging,Discharging } catch {};",
        ]
        if include_static:
            script_parts.extend([
                "try { $out.static = Get-CimInstance -Namespace root\\wmi -ClassName BatteryStaticData -ErrorAction Stop | Select-Object DesignedCapacity } catch {};",
                "try { $out.full = Get-CimInstance -Namespace root\\wmi -ClassName BatteryFullChargedCapacity -ErrorAction Stop | Select-Object FullChargedCapacity } catch {};",
                "try { $out.cycle = Get-CimInstance -Namespace root\\wmi -ClassName BatteryCycleCount -ErrorAction Stop | Select-Object CycleCount } catch {};",
                "try { $out.win32 = Get-CimInstance -ClassName Win32_Battery -ErrorAction Stop | Select-Object Chemistry,EstimatedRunTime } catch {};",
            ])
        script_parts.append("$out | ConvertTo-Json -Depth 4 -Compress")
        command = ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", " ".join(script_parts)]

        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=6,
                startupinfo=startupinfo,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = json.loads(proc.stdout.strip())
                if isinstance(raw, dict):
                    return parse_windows_cim_payload(raw)
        except Exception as exc:
            logger.debug("Windows CIM battery query unavailable: %s", exc)
        return {}

    def read(self) -> BatteryReading:
        now = time.time()
        percentage: Optional[float] = None
        plugged_in: Optional[bool] = None
        remaining: Optional[int] = None
        is_charging_hint: Optional[bool] = None
        is_discharging_hint: Optional[bool] = None
        no_battery = False

        # 1. Fast psutil read
        try:
            import psutil

            bat = psutil.sensors_battery()
            if bat is None:
                no_battery = True
            else:
                percentage = clamp_percentage(bat.percent)
                plugged_in = bool(bat.power_plugged) if bat.power_plugged is not None else None
                remaining = sanitize_remaining_seconds(bat.secsleft)
        except Exception as exc:
            logger.debug("psutil.sensors_battery failed on Windows: %s", exc)

        # 2. Win32 GetSystemPowerStatus for accurate charging flag & AC status
        sps = self._read_win32_power_status()
        if sps is not None:
            flag = int(sps.BatteryFlag) & 0xFF
            ac = int(sps.ACLineStatus) & 0xFF
            life_pct = int(sps.BatteryLifePercent) & 0xFF
            life_time = int(sps.BatteryLifeTime)

            if flag == BATTERY_FLAG_NO_BATTERY:
                no_battery = True
            else:
                if life_pct <= 100 and percentage is None:
                    percentage = clamp_percentage(life_pct)
                if ac in (0, 1):
                    plugged_in = ac == 1
                if flag != BATTERY_FLAG_UNKNOWN:
                    is_charging_hint = bool(flag & BATTERY_FLAG_CHARGING)
                    if ac == 0:
                        is_discharging_hint = True
                if remaining is None and life_time != 0xFFFFFFFF:
                    remaining = sanitize_remaining_seconds(life_time)
                no_battery = False if percentage is not None else no_battery

        if no_battery or percentage is None:
            self._last_has_battery = False
            return BatteryReading(
                timestamp=now,
                percentage=None,
                status=BatteryStatus.NO_BATTERY,
                plugged_in=plugged_in,
                source="windows-api",
            )

        self._last_has_battery = True

        # 3. Enrich with cached CIM/WMI details where supported by hardware
        include_static = (now - self._static_cache_ts) >= self._STATIC_CACHE_TTL_SECONDS
        if include_static or (now - self._dynamic_cache_ts) >= self._DYNAMIC_WMI_TTL_SECONDS:
            cim_data = self._query_cim_json(include_static=include_static)
            self._dynamic_cache = {
                k: v for k, v in cim_data.items()
                if k in ("power_watts", "voltage_volts", "is_charging", "is_discharging", "estimated_runtime_seconds")
            }
            self._dynamic_cache_ts = now
            if include_static:
                for key in ("design_capacity_mwh", "full_charge_capacity_mwh", "health_percent", "cycle_count", "chemistry"):
                    if key in cim_data:
                        self._static_cache[key] = cim_data[key]
                self._static_cache_ts = now

        if is_charging_hint is None and self._dynamic_cache.get("is_charging"):
            is_charging_hint = True
        if is_discharging_hint is None and self._dynamic_cache.get("is_discharging"):
            is_discharging_hint = True
        if remaining is None and self._dynamic_cache.get("estimated_runtime_seconds"):
            remaining = sanitize_remaining_seconds(self._dynamic_cache["estimated_runtime_seconds"])

        is_full_hint = (
            plugged_in is True
            and percentage >= 99.5
            and not is_charging_hint
        )
        status = derive_status(
            percentage=percentage,
            plugged_in=plugged_in,
            is_charging_hint=is_charging_hint,
            is_discharging_hint=is_discharging_hint,
            is_full_hint=is_full_hint,
        )

        # Windows ACPI rarely provides battery temperature safely/reliably; keep None.
        return BatteryReading(
            timestamp=now,
            percentage=percentage,
            status=status,
            plugged_in=plugged_in,
            remaining_seconds=remaining if status in (BatteryStatus.CHARGING, BatteryStatus.DISCHARGING) else None,
            power_watts=self._dynamic_cache.get("power_watts"),
            voltage_volts=self._dynamic_cache.get("voltage_volts"),
            temperature_c=None,
            health_percent=self._static_cache.get("health_percent"),
            design_capacity_mwh=self._static_cache.get("design_capacity_mwh"),
            full_charge_capacity_mwh=self._static_cache.get("full_charge_capacity_mwh"),
            cycle_count=self._static_cache.get("cycle_count"),
            chemistry=self._static_cache.get("chemistry"),
            source="windows-wmi+psutil",
        )

    def get_capabilities(self) -> PlatformCapabilities:
        if self._last_has_battery is None:
            self.read()
        return PlatformCapabilities(
            os_name="Windows",
            os_version=platform.version(),
            machine=platform.machine(),
            provider_name="Win32 API + CIM/WMI + psutil",
            has_battery=bool(self._last_has_battery),
            supports_power_watts=self._dynamic_cache.get("power_watts") is not None,
            supports_temperature=False,
            supports_health=self._static_cache.get("health_percent") is not None,
            supports_design_capacity=self._static_cache.get("design_capacity_mwh") is not None,
            supports_cycle_count=self._static_cache.get("cycle_count") is not None,
            supports_chemistry=self._static_cache.get("chemistry") is not None,
            notes=[
                "Windows battery temperature is intentionally left blank because standard ACPI drivers do not expose it reliably.",
                "Electrical power (W) and capacity health are shown only when reported by root\\wmi BatteryStatus and BatteryStaticData.",
            ],
        )
