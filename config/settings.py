"""Settings manager backed by the SQLite preferences & notification tables."""

from __future__ import annotations

import logging
from typing import Any, Callable

from config.constants import (
    DEFAULT_SETTINGS,
    MAX_SAMPLING_INTERVAL_SECONDS,
    MIN_SAMPLING_INTERVAL_SECONDS,
)

logger = logging.getLogger("sevenpercent.settings")


class SettingsManager:
    """Manages persistent application preferences with validation and change callbacks."""

    NOTIFICATION_KEYS = {
        "notifications_enabled",
        "notify_low_20",
        "notify_low_20_threshold",
        "notify_critical_10",
        "notify_critical_10_threshold",
        "notify_high_80",
        "notify_high_80_threshold",
        "notify_full_100",
        "notify_full_100_threshold",
        "notify_charger_connected",
        "notify_charger_disconnected",
    }

    def __init__(self, repository: Any) -> None:
        self._repo = repository
        self._cache: dict[str, Any] = dict(DEFAULT_SETTINGS)
        self._listeners: list[Callable[[str, Any], None]] = []
        self.reload()

    def reload(self) -> None:
        """Load persisted preferences and notification settings into memory."""
        merged = dict(DEFAULT_SETTINGS)
        try:
            merged.update(self._repo.get_all_preferences())
            merged.update(self._repo.get_notification_settings())
        except Exception as exc:
            logger.exception("Failed loading settings; using defaults: %s", exc)
        self._cache = {k: self._coerce(k, v) for k, v in merged.items()}

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._cache:
            return self._cache[key]
        return DEFAULT_SETTINGS.get(key, default)

    def get_all(self) -> dict[str, Any]:
        return dict(self._cache)

    def set(self, key: str, value: Any) -> None:
        if key not in DEFAULT_SETTINGS:
            logger.warning("Ignoring unknown setting key: %s", key)
            return
        coerced = self._coerce(key, value)
        self._cache[key] = coerced
        if key in self.NOTIFICATION_KEYS:
            self._repo.set_notification_setting(key, coerced)
        else:
            self._repo.set_preference(key, coerced)
        self._notify(key, coerced)

    def update(self, values: dict[str, Any]) -> None:
        pref_updates: dict[str, Any] = {}
        notif_updates: dict[str, Any] = {}
        changed: list[tuple[str, Any]] = []
        for key, raw_value in values.items():
            if key not in DEFAULT_SETTINGS:
                continue
            coerced = self._coerce(key, raw_value)
            self._cache[key] = coerced
            if key in self.NOTIFICATION_KEYS:
                notif_updates[key] = coerced
            else:
                pref_updates[key] = coerced
            changed.append((key, coerced))

        if pref_updates:
            self._repo.set_preferences_bulk(pref_updates)
        if notif_updates:
            self._repo.set_notification_settings_bulk(notif_updates)
        for key, val in changed:
            self._notify(key, val)

    def reset_to_defaults(self) -> None:
        self._cache = dict(DEFAULT_SETTINGS)
        prefs = {k: v for k, v in DEFAULT_SETTINGS.items() if k not in self.NOTIFICATION_KEYS}
        notifs = {k: v for k, v in DEFAULT_SETTINGS.items() if k in self.NOTIFICATION_KEYS}
        self._repo.set_preferences_bulk(prefs)
        self._repo.set_notification_settings_bulk(notifs)
        for key, val in DEFAULT_SETTINGS.items():
            self._notify(key, val)

    def add_listener(self, callback: Callable[[str, Any], None]) -> None:
        if callback not in self._listeners:
            self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[str, Any], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _notify(self, key: str, value: Any) -> None:
        for listener in list(self._listeners):
            try:
                listener(key, value)
            except Exception as exc:
                logger.exception("Settings listener failed for %s: %s", key, exc)

    @staticmethod
    def _coerce(key: str, value: Any) -> Any:
        default = DEFAULT_SETTINGS.get(key)
        if isinstance(default, bool):
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        if isinstance(default, int):
            try:
                num = int(value)
            except (TypeError, ValueError):
                return default
            if key == "sampling_interval_seconds":
                return max(MIN_SAMPLING_INTERVAL_SECONDS, min(MAX_SAMPLING_INTERVAL_SECONDS, num))
            if key.endswith("_threshold"):
                return max(1, min(100, num))
            if key == "retention_days":
                return max(0, min(3650, num))
            return num
        if isinstance(default, str):
            text = str(value)
            if key == "theme" and text not in ("dark", "light", "auto"):
                return "dark"
            if key == "export_default_format" and text not in ("csv", "json"):
                return "csv"
            if key == "graph_default_range" and text not in ("1h", "6h", "12h", "24h", "7d", "30d", "all"):
                return "24h"
            return text
        return value
