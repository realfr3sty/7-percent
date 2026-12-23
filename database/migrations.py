"""Versioned SQLite schema migrations for 7 percent."""

from __future__ import annotations

import logging
import sqlite3
from typing import Callable

from database.connection import DatabaseManager

logger = logging.getLogger("sevenpercent.database.migrations")


def _migration_001_initial_schema(conn: sqlite3.Connection) -> None:
    """Create core tables for readings, sessions, preferences, and notification settings."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS battery_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            percentage REAL NOT NULL CHECK (percentage >= 0 AND percentage <= 100),
            status TEXT NOT NULL,
            plugged_in INTEGER,
            remaining_seconds INTEGER,
            power_watts REAL,
            voltage_volts REAL,
            temperature_c REAL,
            health_percent REAL,
            design_capacity_mwh INTEGER,
            full_charge_capacity_mwh INTEGER,
            cycle_count INTEGER,
            chemistry TEXT,
            source TEXT NOT NULL DEFAULT 'unknown'
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_readings_timestamp ON battery_readings(timestamp);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_readings_status_ts ON battery_readings(status, timestamp);"
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS charging_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            start_time REAL NOT NULL,
            end_time REAL,
            start_percent REAL NOT NULL,
            end_percent REAL,
            duration_seconds REAL NOT NULL DEFAULT 0,
            percent_gained REAL NOT NULL DEFAULT 0,
            rate_percent_per_hour REAL,
            avg_power_watts REAL,
            power_sample_count INTEGER NOT NULL DEFAULT 0,
            power_sum_watts REAL NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            ended_reason TEXT NOT NULL DEFAULT 'active'
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_charging_start ON charging_sessions(start_time);"
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS discharging_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            start_time REAL NOT NULL,
            end_time REAL,
            start_percent REAL NOT NULL,
            end_percent REAL,
            duration_seconds REAL NOT NULL DEFAULT 0,
            percent_lost REAL NOT NULL DEFAULT 0,
            rate_percent_per_hour REAL,
            avg_power_watts REAL,
            power_sample_count INTEGER NOT NULL DEFAULT 0,
            power_sum_watts REAL NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            ended_reason TEXT NOT NULL DEFAULT 'active'
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_discharging_start ON discharging_sessions(start_time);"
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_preferences (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at REAL NOT NULL
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notification_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at REAL NOT NULL
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notification_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_key TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            triggered_at REAL NOT NULL,
            battery_percent REAL
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_notif_history_ts ON notification_history(triggered_at);"
    )


def _migration_002_bluetooth_history(conn: sqlite3.Connection) -> None:
    """Create tables to persist known Bluetooth devices and their battery history."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bluetooth_devices (
            device_key TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            address TEXT,
            category TEXT,
            last_battery_percent INTEGER,
            last_left_percent INTEGER,
            last_right_percent INTEGER,
            last_case_percent INTEGER,
            last_source TEXT NOT NULL DEFAULT 'macos',
            last_connected INTEGER NOT NULL DEFAULT 1,
            last_seen REAL NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bluetooth_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_key TEXT NOT NULL,
            timestamp REAL NOT NULL,
            percentage REAL NOT NULL CHECK (percentage >= 0 AND percentage <= 100),
            left_percent INTEGER,
            right_percent INTEGER,
            case_percent INTEGER,
            source TEXT NOT NULL DEFAULT 'macos',
            FOREIGN KEY (device_key) REFERENCES bluetooth_devices(device_key) ON DELETE CASCADE
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_bt_readings_device_ts ON bluetooth_readings(device_key, timestamp);"
    )


def _migration_003_default_ios_green(conn: sqlite3.Connection) -> None:
    """Switch legacy default 'blue' accent preference to iOS Battery Green ('emerald')."""
    conn.execute(
        """
        UPDATE user_preferences
        SET value = '"emerald"'
        WHERE key = 'accent_color' AND value = '"blue"';
        """
    )


MIGRATIONS: list[tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "initial_schema", _migration_001_initial_schema),
    (2, "bluetooth_history", _migration_002_bluetooth_history),
    (3, "default_ios_battery_green", _migration_003_default_ios_green),
]


def get_schema_version(db: DatabaseManager) -> int:
    with db.transaction() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at REAL NOT NULL DEFAULT (strftime('%s', 'now'))
            );
            """
        )
        row = conn.execute("SELECT MAX(version) FROM schema_migrations;").fetchone()
        return int(row[0]) if row and row[0] is not None else 0


def run_migrations(db: DatabaseManager) -> int:
    """Apply all pending migrations atomically and return current schema version."""
    current = get_schema_version(db)
    for version, name, migrate_fn in MIGRATIONS:
        if version <= current:
            continue
        logger.info("Applying SQLite migration v%d: %s", version, name)
        with db.transaction() as conn:
            migrate_fn(conn)
            conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (?, ?);",
                (version, name),
            )
        current = version
    return current
