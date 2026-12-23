"""Application constants, defaults, and theme accent definitions."""

from __future__ import annotations

APP_NAME = "7 percent"
APP_VERSION = "1.0.0"
APP_IDENTIFIER = "com.sevenpercent.desktop"
APP_AUTHOR = "7 percent"
APP_DESCRIPTION = "Precision desktop battery monitoring and historical analytics for Windows and macOS."

SCHEMA_VERSION = 1

DEFAULT_SAMPLING_INTERVAL_SECONDS = 30
MIN_SAMPLING_INTERVAL_SECONDS = 5
MAX_SAMPLING_INTERVAL_SECONDS = 3600

# Gap threshold to detect system sleep/hibernation or long app downtime.
# If two consecutive samples are separated by more than max(300s, interval * 4),
# the tracker treats it as a sleep/wake or restart gap instead of continuous runtime.
SLEEP_GAP_MIN_SECONDS = 300
SLEEP_GAP_MULTIPLIER = 4

# Readings within this window of an existing reading at the same percentage and state
# are deduplicated on startup/restart so restarts do not pollute history.
DUPLICATE_READING_WINDOW_SECONDS = 10

# Minimum duration (seconds) required to calculate a meaningful %/hr rate.
MIN_RATE_DURATION_SECONDS = 60

# Hysteresis margin (%) before a threshold notification can re-arm.
NOTIFICATION_HYSTERESIS_PERCENT = 3.0

DEFAULT_RETENTION_DAYS = 0  # 0 means keep all history indefinitely

ACCENT_COLORS: dict[str, dict[str, str]] = {
    "emerald": {
        "name": "Battery Green (iOS)",
        "primary": "#30D158",
        "hover": "#54DA74",
        "muted": "rgba(48, 209, 88, 0.16)",
        "light_primary": "#34C759",
    },
    "blue": {
        "name": "System Blue",
        "primary": "#0A84FF",
        "hover": "#409CFF",
        "muted": "rgba(10, 132, 255, 0.16)",
        "light_primary": "#007AFF",
    },
    "indigo": {
        "name": "Indigo",
        "primary": "#5E5CE6",
        "hover": "#7D7AFF",
        "muted": "rgba(94, 92, 230, 0.16)",
        "light_primary": "#4B49C8",
    },
    "amber": {
        "name": "Amber",
        "primary": "#FF9F0A",
        "hover": "#FFB340",
        "muted": "rgba(255, 159, 10, 0.16)",
        "light_primary": "#C96A00",
    },
    "graphite": {
        "name": "Graphite",
        "primary": "#8E8E93",
        "hover": "#AEAEB2",
        "muted": "rgba(142, 142, 147, 0.18)",
        "light_primary": "#55555A",
    },
    "rose": {
        "name": "Rose",
        "primary": "#FF375F",
        "hover": "#FF6482",
        "muted": "rgba(255, 55, 95, 0.16)",
        "light_primary": "#D70040",
    },
}

DEFAULT_SETTINGS: dict[str, object] = {
    "theme": "dark",  # "dark" | "light" | "auto"
    "accent_color": "emerald",
    "sampling_interval_seconds": DEFAULT_SAMPLING_INTERVAL_SECONDS,
    "start_with_os": False,
    "minimize_to_tray": True,
    "show_tray_percentage": True,
    "retention_days": DEFAULT_RETENTION_DAYS,
    "export_default_format": "csv",  # "csv" | "json"
    "graph_default_range": "24h",  # "1h" | "6h" | "12h" | "24h" | "7d" | "30d" | "all"
    "graph_show_session_shading": True,
    "graph_smooth_line": False,
    "graph_show_grid": True,
    "graph_show_points": False,
    "notifications_enabled": True,
    "notify_low_20": True,
    "notify_low_20_threshold": 20,
    "notify_critical_10": True,
    "notify_critical_10_threshold": 10,
    "notify_high_80": True,
    "notify_high_80_threshold": 80,
    "notify_full_100": True,
    "notify_full_100_threshold": 100,
    "notify_charger_connected": True,
    "notify_charger_disconnected": True,
}
