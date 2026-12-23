"""Operating system detection and provider factory."""

from __future__ import annotations

import sys

from platforms.base import BatteryProvider
from platforms.linux_provider import LinuxBatteryProvider
from platforms.macos_provider import MacOSBatteryProvider
from platforms.windows_provider import WindowsBatteryProvider


def create_battery_provider(platform_override: str | None = None) -> BatteryProvider:
    """Instantiate the appropriate real battery provider for the host OS."""
    target = (platform_override or sys.platform).lower()
    if target.startswith("win"):
        return WindowsBatteryProvider()
    if target == "darwin":
        return MacOSBatteryProvider()
    return LinuxBatteryProvider()
