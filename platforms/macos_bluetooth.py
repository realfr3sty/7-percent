"""Read real battery levels of connected Bluetooth devices exposed by macOS.

Uses built-in macOS system APIs/tools only (zero extra dependencies):
1. `IOKit.IOPSCopyPowerSourcesByType(4)` (kIOPSSourceForAccessories) — the exact
   native macOS API that powers Apple's Batteries widget (shows BLB—720, AirPods,
   Beats, third-party HFP headsets, Magic Mouse/Keyboard/Trackpad, etc.)
2. `system_profiler SPBluetoothDataType -json` (+ plain-text fallback)
3. `ioreg -r -l -k BatteryPercent` & HID plist services
4. `pmset -g accps` (when available on the host macOS version)

Never fabricates percentages; fields omitted by macOS remain None.
"""

from __future__ import annotations

import atexit
import ctypes
import ctypes.util
import json
import logging
import os
import plistlib
import re
import select
import shutil
import subprocess
import sys
import threading
from typing import Any, Optional

from models.bluetooth import BluetoothBatteryDevice

logger = logging.getLogger("sevenpercent.platforms.macos_bluetooth")

_LOGGED_MISSING_DEVICES: set[str] = set()


def _find_cmd(name: str, fallback_path: str) -> str:
    resolved = shutil.which(name)
    if resolved:
        return resolved
    if os.path.exists(fallback_path):
        return fallback_path
    return name


def _parse_percent_value(raw: Any) -> Optional[int]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = int(round(float(raw)))
        return val if 0 <= val <= 100 else None
    text = str(raw).strip()
    if not text or text.lower() in ("unknown", "n/a", "none", "unavailable"):
        return None
    m = re.search(r"(\d{1,3})\s*%?", text)
    if not m:
        return None
    val = int(m.group(1))
    return val if 0 <= val <= 100 else None


def _first_present_percent(mapping: dict[str, Any], keys: tuple[str, ...]) -> Optional[int]:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            parsed = _parse_percent_value(mapping[key])
            if parsed is not None:
                return parsed
    return None


def _infer_category_from_name(name: str, fallback: str = "Bluetooth Device") -> str:
    lower = name.lower()
    if any(k in lower for k in ("airpod", "earbud", "buds", "wf-1000", "powerbeats", "in-ear")):
        return "Earbuds"
    if any(k in lower for k in ("headphone", "headset", "beats", "wh-1000", "bose", "sennheiser", "px7", "px8", "tune", "live", "qc")):
        return "Headphones"
    if any(k in lower for k in ("speaker", "homepod", "soundbar", "boom", "jbl", "sonos")):
        return "Speaker"
    if "trackpad" in lower:
        return "Trackpad"
    if "mouse" in lower:
        return "Mouse"
    if "keyboard" in lower:
        return "Keyboard"
    if any(k in lower for k in ("controller", "gamepad", "dualsense", "dualshock", "xbox", "joy-con")):
        return "Controller"
    if "watch" in lower:
        return "Watch"
    return fallback


def _extract_sp_battery_fields(meta: dict[str, Any]) -> tuple[Optional[int], Optional[int], Optional[int], Optional[int]]:
    """Extract main/left/right/case battery levels from a system_profiler device dict."""
    main_pct = _first_present_percent(
        meta,
        (
            "device_batteryLevelMain",
            "device_batteryLevel",
            "device_batteryLevelCombined",
            "device_batteryLevelSingle",
            "device_batteryLevelHeadset",
            "device_batteryPercent",
            "BatteryPercent",
            "BatteryPercentSingle",
            "BatteryPercentCombined",
            "BatteryLevel",
            "batteryLevel",
        ),
    )
    left_pct = _first_present_percent(
        meta,
        ("device_batteryLevelLeft", "LeftBatteryPercent", "BatteryPercentLeft"),
    )
    right_pct = _first_present_percent(
        meta,
        ("device_batteryLevelRight", "RightBatteryPercent", "BatteryPercentRight"),
    )
    case_pct = _first_present_percent(
        meta,
        ("device_batteryLevelCase", "CaseBatteryPercent", "BatteryPercentCase"),
    )

    # Catch any newer/unlisted macOS battery key names dynamically
    for k, v in meta.items():
        kl = str(k).lower()
        if "battery" not in kl:
            continue
        parsed = _parse_percent_value(v)
        if parsed is None:
            continue
        if "left" in kl and left_pct is None:
            left_pct = parsed
        elif "right" in kl and right_pct is None:
            right_pct = parsed
        elif "case" in kl and case_pct is None:
            case_pct = parsed
        elif main_pct is None and not any(part in kl for part in ("left", "right", "case")):
            main_pct = parsed

    return main_pct, left_pct, right_pct, case_pct


def parse_spbluetooth_json(raw_json: bytes | str) -> list[BluetoothBatteryDevice]:
    """Parse `system_profiler SPBluetoothDataType -json` into connected Bluetooth devices."""
    if not raw_json:
        return []
    text = raw_json.decode("utf-8", errors="replace") if isinstance(raw_json, bytes) else raw_json
    try:
        doc = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return []

    devices: list[BluetoothBatteryDevice] = []
    entries = doc.get("SPBluetoothDataType", [])
    if not isinstance(entries, list):
        return []

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        connected_groups = entry.get("device_connected", [])
        if not isinstance(connected_groups, list):
            continue
        for group in connected_groups:
            if not isinstance(group, dict):
                continue
            for dev_name, meta in group.items():
                if not isinstance(meta, dict):
                    continue
                main_pct, left_pct, right_pct, case_pct = _extract_sp_battery_fields(meta)
                addr = meta.get("device_address")
                raw_cat = meta.get("device_minorType")
                clean_name = str(dev_name).strip()
                cat = (
                    str(raw_cat).strip()
                    if isinstance(raw_cat, str) and raw_cat.strip()
                    else _infer_category_from_name(clean_name)
                )
                devices.append(
                    BluetoothBatteryDevice(
                        name=clean_name,
                        address=str(addr).strip() if isinstance(addr, str) and addr.strip() else None,
                        category=cat,
                        battery_percent=main_pct,
                        left_percent=left_pct,
                        right_percent=right_pct,
                        case_percent=case_pct,
                        source="system_profiler",
                        connected=True,
                    )
                )
    return devices


def parse_spbluetooth_text(output: str) -> list[BluetoothBatteryDevice]:
    """Fallback parser for plain-text `system_profiler SPBluetoothDataType` output."""
    if not output:
        return []
    devices: list[BluetoothBatteryDevice] = []
    in_connected = False
    section_indent = 0
    current_name: Optional[str] = None
    current_indent = 0
    current_fields: dict[str, str] = {}

    def _flush() -> None:
        nonlocal current_name, current_fields
        if not current_name:
            return
        main_pct = _parse_percent_value(
            current_fields.get("battery level")
            or current_fields.get("main battery level")
            or current_fields.get("headset battery level")
            or current_fields.get("single battery level")
        )
        left_pct = _parse_percent_value(current_fields.get("left battery level"))
        right_pct = _parse_percent_value(current_fields.get("right battery level"))
        case_pct = _parse_percent_value(current_fields.get("case battery level"))
        addr = current_fields.get("address")
        cat = current_fields.get("minor type") or _infer_category_from_name(current_name)
        devices.append(
            BluetoothBatteryDevice(
                name=current_name,
                address=addr.strip() if addr else None,
                category=cat.strip() if cat else None,
                battery_percent=main_pct,
                left_percent=left_pct,
                right_percent=right_pct,
                case_percent=case_pct,
                source="system_profiler-text",
                connected=True,
            )
        )
        current_name = None
        current_fields = {}

    for line in output.splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()
        if stripped == "Connected:":
            in_connected = True
            section_indent = indent
            continue
        if in_connected and indent <= section_indent and stripped.endswith(":"):
            _flush()
            in_connected = False
            continue
        if not in_connected:
            continue

        if stripped.endswith(":") and ":" not in stripped[:-1]:
            if current_name is None or indent <= current_indent:
                _flush()
                current_name = stripped[:-1].strip()
                current_indent = indent
            continue

        if current_name is not None and ":" in stripped:
            k, v = stripped.split(":", 1)
            current_fields[k.strip().lower()] = v.strip()

    _flush()
    return devices


def parse_ioreg_battery_text(output: str) -> list[BluetoothBatteryDevice]:
    """Parse `ioreg -r -l -k BatteryPercent` output for third-party headphones & HID devices."""
    if not output:
        return []

    devices: list[BluetoothBatteryDevice] = []
    # Split on top-level node markers `+-o `
    blocks = re.split(r"(?m)^\+-o\s+", output)
    for block in blocks[1:]:
        if "AppleSmartBattery" in block[:120]:
            continue
        header_line = block.splitlines()[0] if block.splitlines() else ""
        if "InternalBattery" in header_line:
            continue

        def _find_int(pattern: str) -> Optional[int]:
            m = re.search(pattern, block)
            if not m:
                return None
            return _parse_percent_value(m.group(1))

        def _find_str(pattern: str) -> Optional[str]:
            m = re.search(pattern, block)
            if not m:
                return None
            val = m.group(1).strip()
            return val if val else None

        main_pct = _find_int(r'"BatteryPercent"\s*=\s*(\d{1,3})')
        if main_pct is None:
            main_pct = _find_int(r'"BatteryPercentSingle"\s*=\s*(\d{1,3})')
        if main_pct is None:
            main_pct = _find_int(r'"BatteryPercentCombined"\s*=\s*(\d{1,3})')
        left_pct = _find_int(r'"(?:BatteryPercentLeft|LeftBatteryPercent)"\s*=\s*(\d{1,3})')
        right_pct = _find_int(r'"(?:BatteryPercentRight|RightBatteryPercent)"\s*=\s*(\d{1,3})')
        case_pct = _find_int(r'"(?:BatteryPercentCase|CaseBatteryPercent)"\s*=\s*(\d{1,3})')

        if all(v is None for v in (main_pct, left_pct, right_pct, case_pct)):
            continue

        name = (
            _find_str(r'"Product"\s*=\s*"([^"]+)"')
            or _find_str(r'"DeviceName"\s*=\s*"([^"]+)"')
            or _find_str(r'"BluetoothDeviceName"\s*=\s*"([^"]+)"')
            or _find_str(r'"BTName"\s*=\s*"([^"]+)"')
        )
        if not name:
            # Skip unnamed internal nodes
            continue
        addr = (
            _find_str(r'"DeviceAddress"\s*=\s*"([^"]+)"')
            or _find_str(r'"BD_ADDR"\s*=\s*"([^"]+)"')
        )
        devices.append(
            BluetoothBatteryDevice(
                name=name,
                address=addr,
                category=_infer_category_from_name(name, fallback="Peripheral"),
                battery_percent=main_pct,
                left_percent=left_pct,
                right_percent=right_pct,
                case_percent=case_pct,
                source="ioreg",
                connected=True,
            )
        )
    return devices


def parse_pmset_accps(output: str) -> list[BluetoothBatteryDevice]:
    """Parse `pmset -g accps` accessory power entries (AirPods, Magic accessories, headsets)."""
    if not output:
        return []
    devices: list[BluetoothBatteryDevice] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped.startswith("-") or "InternalBattery" in stripped:
            continue

        # Standard line: `-AirPods Pro (id=12345)\t91%; discharging; present: true`
        match = re.match(r"^-(.+?)\s*(?:\(id=[^)]+\))?\s+(\d{1,3})%", stripped)
        if match:
            raw_name = match.group(1).strip()
            pct = _parse_percent_value(match.group(2))
            if raw_name and pct is not None:
                devices.append(
                    BluetoothBatteryDevice(
                        name=raw_name,
                        category=_infer_category_from_name(raw_name),
                        battery_percent=pct,
                        source="pmset-accps",
                        connected=True,
                    )
                )
            continue

        # Split Left/Right/Case format if present
        lr_match = re.match(r"^-(.+?)\s*(?:\(id=[^)]+\))?\s+(.+)$", stripped)
        if lr_match:
            raw_name = lr_match.group(1).strip()
            rest = lr_match.group(2)
            l_m = re.search(r"left[:\s]+(\d{1,3})%", rest, re.IGNORECASE)
            r_m = re.search(r"right[:\s]+(\d{1,3})%", rest, re.IGNORECASE)
            c_m = re.search(r"case[:\s]+(\d{1,3})%", rest, re.IGNORECASE)
            if l_m or r_m or c_m:
                devices.append(
                    BluetoothBatteryDevice(
                        name=raw_name,
                        category=_infer_category_from_name(raw_name),
                        left_percent=_parse_percent_value(l_m.group(1)) if l_m else None,
                        right_percent=_parse_percent_value(r_m.group(1)) if r_m else None,
                        case_percent=_parse_percent_value(c_m.group(1)) if c_m else None,
                        source="pmset-accps",
                        connected=True,
                    )
                )
    return devices


def _walk_plist_for_batteries(node: Any, out: list[BluetoothBatteryDevice]) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_plist_for_batteries(item, out)
        return
    if not isinstance(node, dict):
        return

    name_raw = (
        node.get("Product")
        or node.get("DeviceName")
        or node.get("BluetoothDeviceName")
        or node.get("BTName")
    )
    main_pct = _first_present_percent(
        node,
        ("BatteryPercent", "BatteryLevel", "BatteryPercentSingle", "BatteryPercentCombined"),
    )
    left_pct = _first_present_percent(node, ("BatteryPercentLeft", "LeftBatteryPercent"))
    right_pct = _first_present_percent(node, ("BatteryPercentRight", "RightBatteryPercent"))
    case_pct = _first_present_percent(node, ("BatteryPercentCase", "CaseBatteryPercent"))

    if isinstance(name_raw, str) and name_raw.strip() and any(
        v is not None for v in (main_pct, left_pct, right_pct, case_pct)
    ):
        clean_name = name_raw.strip()
        addr = node.get("DeviceAddress") or node.get("BD_ADDR")
        out.append(
            BluetoothBatteryDevice(
                name=clean_name,
                address=str(addr).strip() if isinstance(addr, str) and addr.strip() else None,
                category=_infer_category_from_name(clean_name, fallback="Peripheral"),
                battery_percent=main_pct,
                left_percent=left_pct,
                right_percent=right_pct,
                case_percent=case_pct,
                source="ioreg-hid",
                connected=True,
            )
        )

    for v in node.values():
        if isinstance(v, (dict, list)):
            _walk_plist_for_batteries(v, out)


def parse_hid_battery_plist(raw_plist_bytes: bytes) -> list[BluetoothBatteryDevice]:
    """Parse `ioreg -r -c AppleDeviceManagementHIDEventService -a` plist output."""
    if not raw_plist_bytes:
        return []
    try:
        entries = plistlib.loads(raw_plist_bytes)
    except Exception:
        return []

    devices: list[BluetoothBatteryDevice] = []
    _walk_plist_for_batteries(entries, devices)
    return devices


_DASH_RE = re.compile(r"[\u2010\u2011\u2012\u2013\u2014\u2015\u2212]+")


def _normalize_addr(addr: Optional[str]) -> Optional[str]:
    if not addr:
        return None
    cleaned = re.sub(r"[^0-9a-f]", "", addr.strip().lower())
    return cleaned if len(cleaned) >= 6 else None


def _normalize_name(name: str) -> str:
    """Fold Unicode dashes (e.g. em-dash 'BLB—720' vs 'BLB-720') and whitespace for reliable matching."""
    folded = _DASH_RE.sub("-", name.strip().lower())
    return re.sub(r"\s+", " ", folded)


def parse_iops_accessories(descriptions: list[dict[str, Any]]) -> list[BluetoothBatteryDevice]:
    """Parse `IOPSCopyPowerSourcesByType(kIOPSSourceForAccessories)` dicts into BluetoothBatteryDevice list.

    Handles single-battery headsets/headphones/mice/keyboards as well as split Left/Right/Case
    accessories (e.g., AirPods) grouped by `Group Identifier` or normalized name.
    """
    if not descriptions:
        return []

    grouped: dict[str, dict[str, Any]] = {}
    for desc in descriptions:
        if not isinstance(desc, dict):
            continue
        raw_name = desc.get("Name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        clean_name = raw_name.strip()

        # Skip internal laptop battery if ever returned
        ps_type = str(desc.get("Type") or "").lower()
        if "internalbattery" in ps_type or "internal battery" in clean_name.lower():
            continue

        cur_cap = desc.get("Current Capacity")
        max_cap = desc.get("Max Capacity")
        pct: Optional[int] = None
        if isinstance(cur_cap, (int, float)) and not isinstance(cur_cap, bool):
            if isinstance(max_cap, (int, float)) and not isinstance(max_cap, bool) and max_cap > 0:
                val = int(round((float(cur_cap) / float(max_cap)) * 100.0))
                pct = max(0, min(100, val))
            else:
                pct = _parse_percent_value(cur_cap)

        raw_cat = desc.get("Accessory Category")
        category = (
            str(raw_cat).strip()
            if isinstance(raw_cat, str) and raw_cat.strip()
            else _infer_category_from_name(clean_name)
        )
        # Skip case-only category hint when inferring name icon cleanly
        addr_raw = desc.get("Accessory Identifier") or desc.get("Hardware Serial Number")
        addr = str(addr_raw).strip() if isinstance(addr_raw, str) and addr_raw.strip() else None

        group_id = desc.get("Group Identifier")
        part_id = str(desc.get("Part Identifier") or "").strip().lower()
        key = str(group_id).strip().lower() if isinstance(group_id, str) and group_id.strip() else _normalize_name(clean_name)

        entry = grouped.setdefault(
            key,
            {
                "name": clean_name,
                "address": addr,
                "category": category,
                "battery_percent": None,
                "left_percent": None,
                "right_percent": None,
                "case_percent": None,
            },
        )
        if not entry["address"] and addr:
            entry["address"] = addr

        # For AirPods split parts, strip trailing " - Left"/" - Right"/" - Case" from display name
        if part_id in ("left", "right", "case"):
            stripped_base = re.sub(r"\s*[-–—]\s*(left|right|case)\s*$", "", clean_name, flags=re.IGNORECASE).strip()
            if stripped_base:
                entry["name"] = stripped_base

        if pct is not None:
            if part_id == "left" or "left" in clean_name.lower().split()[-1:]:
                entry["left_percent"] = pct
            elif part_id == "right" or "right" in clean_name.lower().split()[-1:]:
                entry["right_percent"] = pct
            elif part_id == "case" or "case" in category.lower() or clean_name.lower().endswith("case"):
                entry["case_percent"] = pct
            else:
                entry["battery_percent"] = pct

    return [
        BluetoothBatteryDevice(
            name=e["name"],
            address=e["address"],
            category=e["category"],
            battery_percent=e["battery_percent"],
            left_percent=e["left_percent"],
            right_percent=e["right_percent"],
            case_percent=e["case_percent"],
            source="iokit-accessories",
            connected=True,
        )
        for e in grouped.values()
    ]


_IOPS_PROBE_FLAG = "--probe-iops-accessories"
_IOPS_SERVER_FLAG = "--probe-iops-server"
_IOPS_ACCESSORY_KEYS: tuple[str, ...] = (
    "Name",
    "Type",
    "Accessory Category",
    "Current Capacity",
    "Max Capacity",
    "Accessory Identifier",
    "Hardware Serial Number",
    "Group Identifier",
    "Part Identifier",
    "Transport Type",
)
_IOPS_PROBE_DISABLED = False
_IOPS_PROBE_FAILURES = 0
_IOPS_MAX_FAILURES = 2
_IOPS_SERVER_PROC: Optional[subprocess.Popen[bytes]] = None
_IOPS_SERVER_LOCK = threading.Lock()


def reset_iops_probe_state() -> None:
    """Stop any helper process and reset the IOPS probe circuit breaker (for tests/shutdown)."""
    global _IOPS_PROBE_DISABLED, _IOPS_PROBE_FAILURES
    stop_iops_probe_server()
    _IOPS_PROBE_DISABLED = False
    _IOPS_PROBE_FAILURES = 0


def _build_iops_probe_cmd(flag: str = _IOPS_SERVER_FLAG) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, flag]
    main_py = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main.py"))
    return [sys.executable, main_py, flag]


def stop_iops_probe_server() -> None:
    """Gracefully shut down the persistent IOKit helper process."""
    global _IOPS_SERVER_PROC
    with _IOPS_SERVER_LOCK:
        proc = _IOPS_SERVER_PROC
        _IOPS_SERVER_PROC = None
    if proc is None:
        return
    try:
        if proc.stdin is not None:
            proc.stdin.close()
    except Exception:
        pass
    try:
        proc.wait(timeout=1.0)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def start_iops_probe_server() -> bool:
    """Launch the single headless IOKit helper once at app startup (before Full Screen).

    Keeping one long-lived pipe process avoids spawning Python.app every 5 seconds on
    macOS, which otherwise causes WindowServer to steal focus and swipe the user out
    of 7 percent's Full-Screen Space.
    """
    global _IOPS_SERVER_PROC, _IOPS_PROBE_DISABLED, _IOPS_PROBE_FAILURES
    if sys.platform != "darwin":
        return False
    if _IOPS_PROBE_DISABLED or os.environ.get("SEVENPERCENT_DISABLE_IOPS_PROBE") == "1":
        return False

    with _IOPS_SERVER_LOCK:
        if _IOPS_SERVER_PROC is not None and _IOPS_SERVER_PROC.poll() is None:
            return True
        try:
            env = os.environ.copy()
            env.setdefault("PYTHONUNBUFFERED", "1")
            env.setdefault("QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM", "1")
            proc = subprocess.Popen(
                _build_iops_probe_cmd(_IOPS_SERVER_FLAG),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=env,
            )
            _IOPS_SERVER_PROC = proc
            return True
        except Exception as exc:
            _IOPS_PROBE_FAILURES += 1
            if _IOPS_PROBE_FAILURES >= _IOPS_MAX_FAILURES:
                _IOPS_PROBE_DISABLED = True
                logger.warning("Disabling macOS IOKit accessory helper after launch failures: %s", exc)
            return False


def _extract_cf_value(cf: Any, val_ref: Any, type_ids: dict[str, int]) -> Any:
    """Safely convert a borrowed CFTypeRef value (string/bool/number) to a Python primitive."""
    if not val_ref:
        return None
    k_cf_utf8 = 0x08000100
    k_cf_number_double = 13

    tid = int(cf.CFGetTypeID(val_ref))
    if tid == type_ids["string"]:
        length = int(cf.CFStringGetLength(val_ref))
        if length < 0 or length > 4096:
            return None
        buf_size = int(cf.CFStringGetMaximumSizeForEncoding(length, k_cf_utf8)) + 1
        buf_size = max(16, min(buf_size, 16384))
        buf = ctypes.create_string_buffer(buf_size)
        if cf.CFStringGetCString(val_ref, buf, buf_size, k_cf_utf8):
            return buf.value.decode("utf-8", errors="replace")
        return None
    if tid == type_ids["boolean"]:
        return bool(cf.CFBooleanGetValue(val_ref))
    if tid == type_ids["number"]:
        num = ctypes.c_double(0.0)
        if cf.CFNumberGetValue(val_ref, k_cf_number_double, ctypes.byref(num)):
            value = float(num.value)
            if value.is_integer():
                return int(value)
            return value
        return None
    return None


def probe_iops_accessory_descriptions() -> list[dict[str, Any]]:
    """Read raw accessory dicts via macOS `IOPSCopyPowerSourcesByType(4)`.

    Uses strictly typed CoreFoundation getters guarded by `CFGetTypeID` checks
    instead of `CFPropertyListCreateData` to avoid serializing arbitrary CF types.
    Should only be invoked from the isolated helper process.
    """
    if sys.platform != "darwin":
        return []

    iokit_path = ctypes.util.find_library("IOKit") or "/System/Library/Frameworks/IOKit.framework/IOKit"
    cf_path = ctypes.util.find_library("CoreFoundation") or "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
    if not iokit_path or not cf_path:
        return []

    required_iokit = (
        "IOPSCopyPowerSourcesByType",
        "IOPSCopyPowerSourcesList",
        "IOPSGetPowerSourceDescription",
    )
    required_cf = (
        "CFGetTypeID",
        "CFArrayGetTypeID",
        "CFDictionaryGetTypeID",
        "CFStringGetTypeID",
        "CFNumberGetTypeID",
        "CFBooleanGetTypeID",
        "CFArrayGetCount",
        "CFArrayGetValueAtIndex",
        "CFDictionaryGetValue",
        "CFStringCreateWithCString",
        "CFStringGetLength",
        "CFStringGetMaximumSizeForEncoding",
        "CFStringGetCString",
        "CFNumberGetValue",
        "CFBooleanGetValue",
        "CFRelease",
    )

    try:
        iokit = ctypes.cdll.LoadLibrary(iokit_path)
        cf = ctypes.cdll.LoadLibrary(cf_path)

        if any(not hasattr(iokit, sym) for sym in required_iokit):
            return []
        if any(not hasattr(cf, sym) for sym in required_cf):
            return []

        iokit.IOPSCopyPowerSourcesByType.argtypes = [ctypes.c_int]
        iokit.IOPSCopyPowerSourcesByType.restype = ctypes.c_void_p
        iokit.IOPSCopyPowerSourcesList.argtypes = [ctypes.c_void_p]
        iokit.IOPSCopyPowerSourcesList.restype = ctypes.c_void_p
        iokit.IOPSGetPowerSourceDescription.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOPSGetPowerSourceDescription.restype = ctypes.c_void_p

        cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
        cf.CFGetTypeID.restype = ctypes.c_ulong
        for tid_fn in (
            "CFArrayGetTypeID",
            "CFDictionaryGetTypeID",
            "CFStringGetTypeID",
            "CFNumberGetTypeID",
            "CFBooleanGetTypeID",
        ):
            fn = getattr(cf, tid_fn)
            fn.argtypes = []
            fn.restype = ctypes.c_ulong

        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cf.CFDictionaryGetValue.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
        cf.CFStringGetLength.restype = ctypes.c_long
        cf.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_ubyte
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFNumberGetValue.restype = ctypes.c_ubyte
        cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
        cf.CFBooleanGetValue.restype = ctypes.c_ubyte
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None

        type_ids = {
            "array": int(cf.CFArrayGetTypeID()),
            "dict": int(cf.CFDictionaryGetTypeID()),
            "string": int(cf.CFStringGetTypeID()),
            "number": int(cf.CFNumberGetTypeID()),
            "boolean": int(cf.CFBooleanGetTypeID()),
        }

        k_iops_source_accessories = 4
        k_cf_utf8 = 0x08000100

        blob = iokit.IOPSCopyPowerSourcesByType(k_iops_source_accessories)
        if not blob:
            return []

        key_refs: dict[str, int] = {}
        descriptions: list[dict[str, Any]] = []
        try:
            for key_name in _IOPS_ACCESSORY_KEYS:
                kref = cf.CFStringCreateWithCString(ctypes.c_void_p(None), key_name.encode("utf-8"), k_cf_utf8)
                if kref:
                    key_refs[key_name] = kref

            ps_list = iokit.IOPSCopyPowerSourcesList(blob)
            if not ps_list:
                return []
            try:
                if int(cf.CFGetTypeID(ps_list)) != type_ids["array"]:
                    return []
                count = int(cf.CFArrayGetCount(ps_list))
                if count <= 0 or count > 128:
                    return []
                for idx in range(count):
                    item = cf.CFArrayGetValueAtIndex(ps_list, idx)
                    if not item:
                        continue
                    desc_ref = iokit.IOPSGetPowerSourceDescription(blob, item)
                    if not desc_ref or int(cf.CFGetTypeID(desc_ref)) != type_ids["dict"]:
                        continue
                    entry: dict[str, Any] = {}
                    for key_name, kref in key_refs.items():
                        val_ref = cf.CFDictionaryGetValue(desc_ref, kref)
                        val = _extract_cf_value(cf, val_ref, type_ids)
                        if val is not None:
                            entry[key_name] = val
                    if entry:
                        descriptions.append(entry)
            finally:
                cf.CFRelease(ps_list)
        finally:
            for kref in key_refs.values():
                cf.CFRelease(kref)
            cf.CFRelease(blob)

        return descriptions
    except Exception as exc:
        logger.debug("probe_iops_accessory_descriptions unavailable: %s", exc)
        return []


def parse_iops_probe_json(raw_output: bytes | str) -> list[BluetoothBatteryDevice]:
    """Parse JSON emitted by the isolated IOKit accessory helper process."""
    if not raw_output:
        return []
    text = raw_output.decode("utf-8", errors="replace") if isinstance(raw_output, bytes) else raw_output
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    return parse_iops_accessories([item for item in payload if isinstance(item, dict)])


def _read_line_with_timeout(stream: Any, timeout: float = 3.0) -> bytes:
    """Read one newline-terminated line from a POSIX pipe without blocking forever."""
    if hasattr(stream, "fileno"):
        try:
            ready, _, _ = select.select([stream.fileno()], [], [], timeout)
            if not ready:
                return b""
        except (OSError, ValueError):
            pass
    return stream.readline()


def read_iops_accessory_batteries() -> list[BluetoothBatteryDevice]:
    """Query macOS `IOPSCopyPowerSourcesByType(4)` via the single persistent pipe helper.

    Avoids spawning a new `Python.app` process on every poll (which steals focus and
    exits Full-Screen Spaces on macOS), while still isolating native IOKit calls away
    from the PySide6 GUI process with a crash circuit breaker.
    """
    global _IOPS_PROBE_DISABLED, _IOPS_PROBE_FAILURES, _IOPS_SERVER_PROC

    if sys.platform != "darwin":
        return []
    if _IOPS_PROBE_DISABLED or os.environ.get("SEVENPERCENT_DISABLE_IOPS_PROBE") == "1":
        return []

    if _IOPS_SERVER_PROC is None or _IOPS_SERVER_PROC.poll() is not None:
        if _IOPS_SERVER_PROC is not None:
            rc = _IOPS_SERVER_PROC.returncode
            stop_iops_probe_server()
            if rc is not None and rc < 0:
                _IOPS_PROBE_DISABLED = True
                logger.warning(
                    "Disabled macOS IOKit accessory helper after exit signal %d "
                    "(continuing safely with system_profiler, ioreg, and pmset).",
                    rc,
                )
                return []
        if not start_iops_probe_server():
            return []

    with _IOPS_SERVER_LOCK:
        proc = _IOPS_SERVER_PROC
        if proc is None or proc.stdin is None or proc.stdout is None:
            return []
        try:
            proc.stdin.write(b"poll\n")
            proc.stdin.flush()
            line = _read_line_with_timeout(proc.stdout, timeout=3.0)
        except Exception as exc:
            _IOPS_PROBE_FAILURES += 1
            if _IOPS_PROBE_FAILURES >= _IOPS_MAX_FAILURES:
                _IOPS_PROBE_DISABLED = True
                logger.warning("Disabled macOS IOKit accessory helper after pipe error: %s", exc)
            line = b""
            proc_failed = True
        else:
            proc_failed = not line

    if proc_failed:
        rc = proc.poll()
        stop_iops_probe_server()
        if rc is not None and rc < 0:
            _IOPS_PROBE_DISABLED = True
            logger.warning(
                "Disabled macOS IOKit accessory helper after exit signal %d "
                "(continuing safely with system_profiler, ioreg, and pmset).",
                rc,
            )
            return []
        _IOPS_PROBE_FAILURES += 1
        if _IOPS_PROBE_FAILURES >= _IOPS_MAX_FAILURES:
            _IOPS_PROBE_DISABLED = True
            logger.warning("Disabled macOS IOKit accessory helper after repeated unresponsive polls.")
        return []

    _IOPS_PROBE_FAILURES = 0
    return parse_iops_probe_json(line)


atexit.register(stop_iops_probe_server)



def _merge_bluetooth_devices(
    primary: list[BluetoothBatteryDevice],
    secondary: list[BluetoothBatteryDevice],
) -> list[BluetoothBatteryDevice]:
    """Deduplicate devices by normalized MAC address, normalized name (folding dashes), or unique substring."""
    merged: list[BluetoothBatteryDevice] = []
    by_addr: dict[str, int] = {}
    by_name: dict[str, int] = {}

    for dev in (*primary, *secondary):
        norm_addr = _normalize_addr(dev.address)
        norm_name = _normalize_name(dev.name)

        idx: Optional[int] = None
        if norm_addr and norm_addr in by_addr:
            idx = by_addr[norm_addr]
        elif norm_name and norm_name in by_name:
            idx = by_name[norm_name]
        elif len(norm_name) >= 5:
            # Unique substring match (e.g. "WH-1000XM5" <-> "Sony WH-1000XM5")
            matches = [
                i for i, existing in enumerate(merged)
                if len(_normalize_name(existing.name)) >= 5
                and (norm_name in _normalize_name(existing.name) or _normalize_name(existing.name) in norm_name)
            ]
            if len(matches) == 1:
                idx = matches[0]

        if idx is None:
            idx = len(merged)
            merged.append(dev)
            if norm_addr:
                by_addr[norm_addr] = idx
            if norm_name:
                by_name[norm_name] = idx
            continue

        existing = merged[idx]
        updated = BluetoothBatteryDevice(
            name=existing.name or dev.name,
            address=existing.address or dev.address,
            category=(
                existing.category
                if existing.category and existing.category != "Bluetooth Device"
                else (dev.category or existing.category)
            ),
            battery_percent=existing.battery_percent if existing.battery_percent is not None else dev.battery_percent,
            left_percent=existing.left_percent if existing.left_percent is not None else dev.left_percent,
            right_percent=existing.right_percent if existing.right_percent is not None else dev.right_percent,
            case_percent=existing.case_percent if existing.case_percent is not None else dev.case_percent,
            source=existing.source if existing.has_any_battery_level else dev.source,
            connected=existing.connected or dev.connected,
            last_seen=existing.last_seen or dev.last_seen,
        )
        merged[idx] = updated
        updated_addr = _normalize_addr(updated.address)
        if updated_addr:
            by_addr[updated_addr] = idx
        if updated.name:
            by_name[_normalize_name(updated.name)] = idx

    return merged


def read_connected_bluetooth_batteries() -> list[BluetoothBatteryDevice]:
    """Query macOS for currently connected Bluetooth devices and their real battery levels."""
    if sys.platform != "darwin":
        return []

    sp_cmd = _find_cmd("system_profiler", "/usr/sbin/system_profiler")
    ioreg_cmd = _find_cmd("ioreg", "/usr/sbin/ioreg")
    pmset_cmd = _find_cmd("pmset", "/usr/bin/pmset")

    iops_devices: list[BluetoothBatteryDevice] = []
    sp_devices: list[BluetoothBatteryDevice] = []
    ioreg_devices: list[BluetoothBatteryDevice] = []
    accps_devices: list[BluetoothBatteryDevice] = []

    # 0. Native macOS IOKit Accessories API (exact source of Apple's Batteries widget!)
    try:
        iops_devices = read_iops_accessory_batteries()
    except Exception as exc:
        logger.debug("read_iops_accessory_batteries failed: %s", exc)

    # 1. system_profiler SPBluetoothDataType -json (best for AirPods, Beats, connected list & MAC addresses)
    try:
        proc = subprocess.run(
            [sp_cmd, "SPBluetoothDataType", "-json"],
            capture_output=True,
            timeout=6.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            sp_devices = parse_spbluetooth_json(proc.stdout)
    except Exception as exc:
        logger.debug("system_profiler SPBluetoothDataType -json unavailable: %s", exc)

    # 1b. Plain-text fallback if JSON returned no battery levels
    if not any(d.has_any_battery_level for d in sp_devices) and not iops_devices:
        try:
            proc = subprocess.run(
                [sp_cmd, "SPBluetoothDataType"],
                capture_output=True,
                timeout=6.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                text_devs = parse_spbluetooth_text(proc.stdout.decode("utf-8", errors="replace"))
                if text_devs:
                    sp_devices = _merge_bluetooth_devices(sp_devices, text_devs)
        except Exception as exc:
            logger.debug("system_profiler SPBluetoothDataType text unavailable: %s", exc)

    # 2. ioreg -r -l -k BatteryPercent (best for third-party headphones & HID)
    try:
        proc = subprocess.run(
            [ioreg_cmd, "-r", "-l", "-k", "BatteryPercent"],
            capture_output=True,
            timeout=4.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            ioreg_devices.extend(parse_ioreg_battery_text(proc.stdout.decode("utf-8", errors="replace")))
    except Exception as exc:
        logger.debug("ioreg -r -l -k BatteryPercent unavailable: %s", exc)

    # 2b. Specific HID plist services as additional coverage
    for ioreg_class in ("AppleDeviceManagementHIDEventService", "AppleBluetoothHIDDevice", "IOHIDDevice"):
        try:
            proc = subprocess.run(
                [ioreg_cmd, "-r", "-c", ioreg_class, "-a"],
                capture_output=True,
                timeout=4.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                ioreg_devices.extend(parse_hid_battery_plist(proc.stdout))
        except Exception as exc:
            logger.debug("ioreg %s unavailable: %s", ioreg_class, exc)

    # 3. pmset -g accps (when supported)
    try:
        proc = subprocess.run(
            [pmset_cmd, "-g", "accps"],
            capture_output=True,
            timeout=3.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            accps_devices = parse_pmset_accps(proc.stdout.decode("utf-8", errors="replace"))
    except Exception as exc:
        logger.debug("pmset -g accps unavailable: %s", exc)

    # Put system_profiler first so clean names/addresses/categories win, then fill live battery % from IOPS -> ioreg -> pmset
    merged = _merge_bluetooth_devices(sp_devices, iops_devices)
    merged = _merge_bluetooth_devices(merged, ioreg_devices)
    merged = _merge_bluetooth_devices(merged, accps_devices)

    for dev in merged:
        if not dev.has_any_battery_level and dev.device_key not in _LOGGED_MISSING_DEVICES:
            _LOGGED_MISSING_DEVICES.add(dev.device_key)
            logger.info(
                "Connected Bluetooth device '%s' (%s) did not expose a battery percentage via macOS "
                "(IOPSCopyPowerSourcesByType, system_profiler, ioreg BatteryPercent, pmset accps).",
                dev.name,
                dev.address or "no address",
            )

    return merged
