"""Data model for real Bluetooth peripheral battery levels exposed by macOS."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


def infer_bluetooth_icon_kind(category: Optional[str], name: str = "") -> str:
    """Map OS category/name strings to a crisp 7 percent vector device icon key."""
    haystack = f"{category or ''} {name or ''}".lower()
    if any(k in haystack for k in ("airpod", "earbud", "buds", "in-ear", "powerbeats", "galaxy buds")):
        return "earbuds"
    if any(k in haystack for k in ("headphone", "headset", "wh-1000", "wf-1000", "beats", "bose", "sennheiser", "audio")):
        return "headphones"
    if any(k in haystack for k in ("speaker", "homepod", "soundbar", "boom", "jbl", "sonos")):
        return "speaker"
    if any(k in haystack for k in ("trackpad",)):
        return "trackpad"
    if any(k in haystack for k in ("mouse",)):
        return "mouse"
    if any(k in haystack for k in ("keyboard",)):
        return "keyboard"
    if any(k in haystack for k in ("controller", "gamepad", "dualsense", "dualshock", "xbox", "joy-con")):
        return "gamepad"
    if any(k in haystack for k in ("watch",)):
        return "watch"
    if any(k in haystack for k in ("iphone", "android", "phone")):
        return "phone"
    if any(k in haystack for k in ("macbook", "laptop", "computer", "imac", "mac mini", "desktop", "pc")):
        return "computer"
    return "bluetooth"


@dataclass(frozen=True)
class BluetoothBatteryDevice:
    """Battery info reported by the operating system for a Bluetooth device.

    Unavailable fields remain None and are never fabricated.
    """

    name: str
    address: Optional[str] = None
    category: Optional[str] = None
    battery_percent: Optional[int] = None
    left_percent: Optional[int] = None
    right_percent: Optional[int] = None
    case_percent: Optional[int] = None
    source: str = "macos"
    connected: bool = True
    last_seen: Optional[float] = None

    @property
    def device_key(self) -> str:
        return (self.address or self.name).strip().lower()

    @property
    def primary_percent(self) -> Optional[int]:
        for value in (self.battery_percent, self.left_percent, self.right_percent, self.case_percent):
            if value is not None:
                return int(value)
        return None

    @property
    def has_any_battery_level(self) -> bool:
        return self.primary_percent is not None

    @property
    def icon_kind(self) -> str:
        return infer_bluetooth_icon_kind(self.category, self.name)
