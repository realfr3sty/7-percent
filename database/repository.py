"""Data repository for battery readings, sessions, preferences, and exports."""

from __future__ import annotations

import csv
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from config.constants import DUPLICATE_READING_WINDOW_SECONDS
from database.connection import DatabaseManager
from models.battery import BatteryReading, BatterySession, BatteryStatus
from models.bluetooth import BluetoothBatteryDevice

logger = logging.getLogger("sevenpercent.database.repository")


class BatteryRepository:
    """Encapsulates all parameterized SQLite queries for 7 percent."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Battery readings
    # ------------------------------------------------------------------
    def insert_reading(
        self,
        reading: BatteryReading,
        deduplicate_window_seconds: float = DUPLICATE_READING_WINDOW_SECONDS,
    ) -> Optional[int]:
        """Insert a real battery reading, suppressing duplicate restart samples."""
        if not reading.has_battery or reading.percentage is None:
            return None

        with self.db.transaction() as conn:
            if deduplicate_window_seconds > 0:
                latest = conn.execute(
                    """
                    SELECT id, timestamp, percentage, status, plugged_in
                    FROM battery_readings
                    ORDER BY timestamp DESC
                    LIMIT 1;
                    """
                ).fetchone()
                if latest is not None:
                    dt = abs(reading.timestamp - float(latest["timestamp"]))
                    same_state = (
                        latest["status"] == reading.status.value
                        and latest["plugged_in"] == (None if reading.plugged_in is None else int(reading.plugged_in))
                        and abs(float(latest["percentage"]) - float(reading.percentage)) < 0.01
                    )
                    if dt < deduplicate_window_seconds and same_state:
                        logger.debug("Skipped duplicate battery reading within %.1fs window", dt)
                        return None

            cur = conn.execute(
                """
                INSERT INTO battery_readings (
                    timestamp, percentage, status, plugged_in, remaining_seconds,
                    power_watts, voltage_volts, temperature_c, health_percent,
                    design_capacity_mwh, full_charge_capacity_mwh, cycle_count,
                    chemistry, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    float(reading.timestamp),
                    float(reading.percentage),
                    reading.status.value,
                    None if reading.plugged_in is None else int(reading.plugged_in),
                    reading.remaining_seconds,
                    reading.power_watts,
                    reading.voltage_volts,
                    reading.temperature_c,
                    reading.health_percent,
                    reading.design_capacity_mwh,
                    reading.full_charge_capacity_mwh,
                    reading.cycle_count,
                    reading.chemistry,
                    reading.source,
                ),
            )
            return int(cur.lastrowid) if cur.lastrowid is not None else None

    def get_readings(
        self,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
        limit: Optional[int] = None,
    ) -> list[BatteryReading]:
        """Query battery readings ordered chronologically (oldest first)."""
        clauses: list[str] = []
        params: list[Any] = []
        if start_time is not None:
            clauses.append("timestamp >= ?")
            params.append(float(start_time))
        if end_time is not None:
            clauses.append("timestamp <= ?")
            params.append(float(end_time))

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM battery_readings {where} ORDER BY timestamp ASC"
        if limit is not None and limit > 0:
            sql += " LIMIT ?"
            params.append(int(limit))

        with self.db.read() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_reading(r) for r in rows]

    def get_latest_reading(self) -> Optional[BatteryReading]:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM battery_readings ORDER BY timestamp DESC LIMIT 1;"
            ).fetchone()
        return self._row_to_reading(row) if row else None

    def get_reading_count(self) -> int:
        with self.db.read() as conn:
            row = conn.execute("SELECT COUNT(*) FROM battery_readings;").fetchone()
        return int(row[0]) if row else 0

    def prune_older_than(self, retention_days: int) -> int:
        """Delete readings and closed sessions older than retention_days."""
        if retention_days <= 0:
            return 0
        cutoff = time.time() - (retention_days * 86400.0)
        with self.db.transaction() as conn:
            c1 = conn.execute("DELETE FROM battery_readings WHERE timestamp < ?;", (cutoff,))
            conn.execute(
                "DELETE FROM charging_sessions WHERE is_active = 0 AND end_time IS NOT NULL AND end_time < ?;",
                (cutoff,),
            )
            conn.execute(
                "DELETE FROM discharging_sessions WHERE is_active = 0 AND end_time IS NOT NULL AND end_time < ?;",
                (cutoff,),
            )
            conn.execute("DELETE FROM bluetooth_readings WHERE timestamp < ?;", (cutoff,))
            conn.execute("DELETE FROM notification_history WHERE triggered_at < ?;", (cutoff,))
            return int(c1.rowcount or 0)

    def clear_history(self) -> None:
        """Remove all recorded battery readings, sessions, Bluetooth history, and notification logs."""
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM battery_readings;")
            conn.execute("DELETE FROM bluetooth_readings;")
            conn.execute("DELETE FROM bluetooth_devices;")
            conn.execute("DELETE FROM charging_sessions;")
            conn.execute("DELETE FROM discharging_sessions;")
            conn.execute("DELETE FROM notification_history;")
        try:
            self.db.vacuum()
        except Exception as exc:
            logger.debug("VACUUM skipped after clear_history: %s", exc)

    @staticmethod
    def _row_to_reading(row: Any) -> BatteryReading:
        try:
            status = BatteryStatus(row["status"])
        except ValueError:
            status = BatteryStatus.UNKNOWN
        plugged = None if row["plugged_in"] is None else bool(row["plugged_in"])
        return BatteryReading(
            id=int(row["id"]),
            timestamp=float(row["timestamp"]),
            percentage=float(row["percentage"]),
            status=status,
            plugged_in=plugged,
            remaining_seconds=row["remaining_seconds"],
            power_watts=row["power_watts"],
            voltage_volts=row["voltage_volts"],
            temperature_c=row["temperature_c"],
            health_percent=row["health_percent"],
            design_capacity_mwh=row["design_capacity_mwh"],
            full_charge_capacity_mwh=row["full_charge_capacity_mwh"],
            cycle_count=row["cycle_count"],
            chemistry=row["chemistry"],
            source=str(row["source"]),
        )

    # ------------------------------------------------------------------
    # Bluetooth devices & historical battery readings
    # ------------------------------------------------------------------
    def upsert_bluetooth_devices(
        self,
        devices: list[BluetoothBatteryDevice],
        timestamp: Optional[float] = None,
        deduplicate_window_seconds: float = DUPLICATE_READING_WINDOW_SECONDS,
    ) -> int:
        """Persist currently connected Bluetooth devices and append real battery readings.

        Previously known devices absent from `devices` are marked disconnected
        while keeping their last known percentage and full reading history intact.
        """
        now = time.time() if timestamp is None else float(timestamp)
        inserted = 0
        seen_keys: list[str] = []

        with self.db.transaction() as conn:
            for dev in devices:
                key = dev.device_key
                if not key:
                    continue
                seen_keys.append(key)
                existing = conn.execute(
                    """
                    SELECT last_battery_percent, last_left_percent, last_right_percent, last_case_percent, last_source, category
                    FROM bluetooth_devices
                    WHERE device_key = ?;
                    """,
                    (key,),
                ).fetchone()

                # Preserve the last real OS-reported percentage if this poll omitted it
                bat_pct = dev.battery_percent if dev.battery_percent is not None else (
                    existing["last_battery_percent"] if existing is not None else None
                )
                left_pct = dev.left_percent if dev.left_percent is not None else (
                    existing["last_left_percent"] if existing is not None else None
                )
                right_pct = dev.right_percent if dev.right_percent is not None else (
                    existing["last_right_percent"] if existing is not None else None
                )
                case_pct = dev.case_percent if dev.case_percent is not None else (
                    existing["last_case_percent"] if existing is not None else None
                )
                category = dev.category or (existing["category"] if existing is not None else None)
                source = dev.source if dev.has_any_battery_level else (
                    str(existing["last_source"]) if existing is not None else dev.source
                )

                conn.execute(
                    """
                    INSERT INTO bluetooth_devices (
                        device_key, name, address, category,
                        last_battery_percent, last_left_percent, last_right_percent, last_case_percent,
                        last_source, last_connected, last_seen
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    ON CONFLICT(device_key) DO UPDATE SET
                        name = excluded.name,
                        address = COALESCE(excluded.address, bluetooth_devices.address),
                        category = COALESCE(excluded.category, bluetooth_devices.category),
                        last_battery_percent = excluded.last_battery_percent,
                        last_left_percent = excluded.last_left_percent,
                        last_right_percent = excluded.last_right_percent,
                        last_case_percent = excluded.last_case_percent,
                        last_source = excluded.last_source,
                        last_connected = 1,
                        last_seen = excluded.last_seen;
                    """,
                    (
                        key,
                        dev.name,
                        dev.address,
                        category,
                        bat_pct,
                        left_pct,
                        right_pct,
                        case_pct,
                        source,
                        now,
                    ),
                )

                # Only append a real historical reading when the OS reported a numeric level in this poll
                live_pct = dev.primary_percent
                if live_pct is not None:
                    should_insert = True
                    if deduplicate_window_seconds > 0:
                        latest = conn.execute(
                            """
                            SELECT timestamp, percentage
                            FROM bluetooth_readings
                            WHERE device_key = ?
                            ORDER BY timestamp DESC
                            LIMIT 1;
                            """,
                            (key,),
                        ).fetchone()
                        if latest is not None:
                            dt = abs(now - float(latest["timestamp"]))
                            if dt < deduplicate_window_seconds and abs(float(latest["percentage"]) - float(live_pct)) < 0.01:
                                should_insert = False
                    if should_insert:
                        conn.execute(
                            """
                            INSERT INTO bluetooth_readings (
                                device_key, timestamp, percentage, left_percent, right_percent, case_percent, source
                            ) VALUES (?, ?, ?, ?, ?, ?, ?);
                            """,
                            (
                                key,
                                now,
                                float(live_pct),
                                dev.left_percent,
                                dev.right_percent,
                                dev.case_percent,
                                dev.source,
                            ),
                        )
                        inserted += 1

            if seen_keys:
                placeholders = ",".join("?" for _ in seen_keys)
                conn.execute(
                    f"UPDATE bluetooth_devices SET last_connected = 0 WHERE device_key NOT IN ({placeholders});",
                    seen_keys,
                )
            else:
                conn.execute("UPDATE bluetooth_devices SET last_connected = 0;")

        return inserted

    def get_saved_bluetooth_devices(self) -> list[BluetoothBatteryDevice]:
        """Return all saved Bluetooth devices (connected first, then disconnected with history)."""
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM bluetooth_devices
                ORDER BY last_connected DESC, last_seen DESC;
                """
            ).fetchall()
        return [
            BluetoothBatteryDevice(
                name=str(r["name"]),
                address=str(r["address"]) if r["address"] is not None else None,
                category=str(r["category"]) if r["category"] is not None else None,
                battery_percent=int(r["last_battery_percent"]) if r["last_battery_percent"] is not None else None,
                left_percent=int(r["last_left_percent"]) if r["last_left_percent"] is not None else None,
                right_percent=int(r["last_right_percent"]) if r["last_right_percent"] is not None else None,
                case_percent=int(r["last_case_percent"]) if r["last_case_percent"] is not None else None,
                source=str(r["last_source"]),
                connected=bool(r["last_connected"]),
                last_seen=float(r["last_seen"]) if r["last_seen"] is not None else None,
            )
            for r in rows
        ]

    def get_bluetooth_readings(
        self,
        device_key: str,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
        limit: Optional[int] = None,
    ) -> list[BatteryReading]:
        """Query historical battery readings for a specific Bluetooth device."""
        clauses = ["device_key = ?"]
        params: list[Any] = [device_key.strip().lower()]
        if start_time is not None:
            clauses.append("timestamp >= ?")
            params.append(float(start_time))
        if end_time is not None:
            clauses.append("timestamp <= ?")
            params.append(float(end_time))

        sql = f"SELECT * FROM bluetooth_readings WHERE {' AND '.join(clauses)} ORDER BY timestamp ASC"
        if limit is not None and limit > 0:
            sql += " LIMIT ?"
            params.append(int(limit))

        with self.db.read() as conn:
            rows = conn.execute(sql, params).fetchall()

        readings: list[BatteryReading] = []
        for r in rows:
            pct = float(r["percentage"])
            status = BatteryStatus.FULL if pct >= 99.5 else BatteryStatus.DISCHARGING
            readings.append(
                BatteryReading(
                    id=int(r["id"]),
                    timestamp=float(r["timestamp"]),
                    percentage=pct,
                    status=status,
                    plugged_in=None,
                    source=f"bt:{r['source']}",
                )
            )
        return readings

    def get_bluetooth_reading_count(self, device_key: Optional[str] = None) -> int:
        with self.db.read() as conn:
            if device_key is not None:
                row = conn.execute(
                    "SELECT COUNT(*) FROM bluetooth_readings WHERE device_key = ?;",
                    (device_key.strip().lower(),),
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) FROM bluetooth_readings;").fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------------
    # Charging / Discharging sessions
    # ------------------------------------------------------------------
    @staticmethod
    def _session_table(session_type: str) -> tuple[str, str]:
        if session_type == "charging":
            return "charging_sessions", "percent_gained"
        if session_type == "discharging":
            return "discharging_sessions", "percent_lost"
        raise ValueError(f"Unsupported session_type: {session_type}")

    def create_session(
        self,
        session_type: str,
        start_time: float,
        start_percent: float,
        power_watts: Optional[float] = None,
    ) -> int:
        table, _ = self._session_table(session_type)
        sample_count = 1 if power_watts is not None else 0
        power_sum = float(power_watts) if power_watts is not None else 0.0
        avg_power = float(power_watts) if power_watts is not None else None
        with self.db.transaction() as conn:
            cur = conn.execute(
                f"""
                INSERT INTO {table} (
                    start_time, end_time, start_percent, end_percent,
                    duration_seconds, avg_power_watts, power_sample_count,
                    power_sum_watts, is_active, ended_reason
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, 'active');
                """,
                (
                    float(start_time),
                    float(start_time),
                    float(start_percent),
                    float(start_percent),
                    avg_power,
                    sample_count,
                    power_sum,
                ),
            )
            return int(cur.lastrowid)

    def update_session(
        self,
        session_type: str,
        session_id: int,
        end_time: float,
        end_percent: float,
        duration_seconds: float,
        percent_delta: float,
        rate_percent_per_hour: Optional[float],
        power_watts: Optional[float] = None,
        is_active: bool = True,
        ended_reason: str = "active",
    ) -> None:
        table, delta_col = self._session_table(session_type)
        with self.db.transaction() as conn:
            if power_watts is not None:
                row = conn.execute(
                    f"SELECT power_sample_count, power_sum_watts FROM {table} WHERE id = ?;",
                    (session_id,),
                ).fetchone()
                count = int(row["power_sample_count"]) + 1 if row else 1
                psum = float(row["power_sum_watts"]) + float(power_watts) if row else float(power_watts)
                avg_power: Optional[float] = round(psum / count, 2)
                conn.execute(
                    f"""
                    UPDATE {table}
                    SET end_time = ?, end_percent = ?, duration_seconds = ?,
                        {delta_col} = ?, rate_percent_per_hour = ?,
                        avg_power_watts = ?, power_sample_count = ?, power_sum_watts = ?,
                        is_active = ?, ended_reason = ?
                    WHERE id = ?;
                    """,
                    (
                        float(end_time),
                        float(end_percent),
                        max(0.0, float(duration_seconds)),
                        float(percent_delta),
                        rate_percent_per_hour,
                        avg_power,
                        count,
                        psum,
                        1 if is_active else 0,
                        ended_reason,
                        int(session_id),
                    ),
                )
            else:
                conn.execute(
                    f"""
                    UPDATE {table}
                    SET end_time = ?, end_percent = ?, duration_seconds = ?,
                        {delta_col} = ?, rate_percent_per_hour = ?,
                        is_active = ?, ended_reason = ?
                    WHERE id = ?;
                    """,
                    (
                        float(end_time),
                        float(end_percent),
                        max(0.0, float(duration_seconds)),
                        float(percent_delta),
                        rate_percent_per_hour,
                        1 if is_active else 0,
                        ended_reason,
                        int(session_id),
                    ),
                )

    def get_active_session(self, session_type: str) -> Optional[BatterySession]:
        table, delta_col = self._session_table(session_type)
        with self.db.read() as conn:
            row = conn.execute(
                f"SELECT * FROM {table} WHERE is_active = 1 ORDER BY start_time DESC LIMIT 1;"
            ).fetchone()
        return self._row_to_session(row, session_type, delta_col) if row else None

    def close_all_active_sessions(self, reason: str = "shutdown") -> None:
        for stype in ("charging", "discharging"):
            table, _ = self._session_table(stype)
            with self.db.transaction() as conn:
                conn.execute(
                    f"UPDATE {table} SET is_active = 0, ended_reason = ? WHERE is_active = 1;",
                    (reason,),
                )

    def get_sessions(
        self,
        session_type: str,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
        limit: int = 500,
    ) -> list[BatterySession]:
        table, delta_col = self._session_table(session_type)
        clauses: list[str] = []
        params: list[Any] = []
        if start_time is not None:
            clauses.append("start_time >= ?")
            params.append(float(start_time))
        if end_time is not None:
            clauses.append("start_time <= ?")
            params.append(float(end_time))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM {table} {where} ORDER BY start_time DESC LIMIT ?"
        params.append(int(limit))
        with self.db.read() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_session(r, session_type, delta_col) for r in rows]

    @staticmethod
    def _row_to_session(row: Any, session_type: str, delta_col: str) -> BatterySession:
        return BatterySession(
            id=int(row["id"]),
            session_type=session_type,
            start_time=float(row["start_time"]),
            end_time=float(row["end_time"]) if row["end_time"] is not None else None,
            start_percent=float(row["start_percent"]),
            end_percent=float(row["end_percent"]) if row["end_percent"] is not None else None,
            duration_seconds=float(row["duration_seconds"]),
            percent_delta=float(row[delta_col]),
            rate_percent_per_hour=float(row["rate_percent_per_hour"]) if row["rate_percent_per_hour"] is not None else None,
            is_active=bool(row["is_active"]),
            avg_power_watts=float(row["avg_power_watts"]) if row["avg_power_watts"] is not None else None,
            ended_reason=str(row["ended_reason"]),
        )

    # ------------------------------------------------------------------
    # Preferences & Notification settings
    # ------------------------------------------------------------------
    def get_all_preferences(self) -> dict[str, Any]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT key, value FROM user_preferences;").fetchall()
        return {str(r["key"]): json.loads(r["value"]) for r in rows}

    def set_preference(self, key: str, value: Any) -> None:
        self.set_preferences_bulk({key: value})

    def set_preferences_bulk(self, items: dict[str, Any]) -> None:
        now = time.time()
        with self.db.transaction() as conn:
            for key, value in items.items():
                conn.execute(
                    """
                    INSERT INTO user_preferences (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at;
                    """,
                    (str(key), json.dumps(value), now),
                )

    def get_notification_settings(self) -> dict[str, Any]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT key, value FROM notification_settings;").fetchall()
        return {str(r["key"]): json.loads(r["value"]) for r in rows}

    def set_notification_setting(self, key: str, value: Any) -> None:
        self.set_notification_settings_bulk({key: value})

    def set_notification_settings_bulk(self, items: dict[str, Any]) -> None:
        now = time.time()
        with self.db.transaction() as conn:
            for key, value in items.items():
                conn.execute(
                    """
                    INSERT INTO notification_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at;
                    """,
                    (str(key), json.dumps(value), now),
                )

    def log_notification(
        self,
        event_key: str,
        title: str,
        message: str,
        battery_percent: Optional[float],
        timestamp: Optional[float] = None,
    ) -> None:
        ts = time.time() if timestamp is None else float(timestamp)
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO notification_history (event_key, title, message, triggered_at, battery_percent)
                VALUES (?, ?, ?, ?, ?);
                """,
                (event_key, title, message, ts, battery_percent),
            )

    def get_recent_notifications(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM notification_history ORDER BY triggered_at DESC LIMIT ?;",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Export CSV / JSON
    # ------------------------------------------------------------------
    def export_csv(
        self,
        target_path: Path | str,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
    ) -> int:
        readings = self.get_readings(start_time=start_time, end_time=end_time)
        dest = Path(target_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "timestamp_unix",
            "timestamp_iso_utc",
            "percentage",
            "status",
            "plugged_in",
            "remaining_seconds",
            "power_watts",
            "voltage_volts",
            "temperature_c",
            "health_percent",
            "design_capacity_mwh",
            "full_charge_capacity_mwh",
            "cycle_count",
            "chemistry",
            "source",
        ]
        with dest.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for r in readings:
                writer.writerow(
                    {
                        "timestamp_unix": r.timestamp,
                        "timestamp_iso_utc": datetime.fromtimestamp(r.timestamp, tz=timezone.utc).isoformat(),
                        "percentage": r.percentage,
                        "status": r.status.value,
                        "plugged_in": "" if r.plugged_in is None else r.plugged_in,
                        "remaining_seconds": "" if r.remaining_seconds is None else r.remaining_seconds,
                        "power_watts": "" if r.power_watts is None else r.power_watts,
                        "voltage_volts": "" if r.voltage_volts is None else r.voltage_volts,
                        "temperature_c": "" if r.temperature_c is None else r.temperature_c,
                        "health_percent": "" if r.health_percent is None else r.health_percent,
                        "design_capacity_mwh": "" if r.design_capacity_mwh is None else r.design_capacity_mwh,
                        "full_charge_capacity_mwh": "" if r.full_charge_capacity_mwh is None else r.full_charge_capacity_mwh,
                        "cycle_count": "" if r.cycle_count is None else r.cycle_count,
                        "chemistry": "" if r.chemistry is None else r.chemistry,
                        "source": r.source,
                    }
                )
        return len(readings)

    def export_json(
        self,
        target_path: Path | str,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
    ) -> int:
        readings = self.get_readings(start_time=start_time, end_time=end_time)
        charging = self.get_sessions("charging", start_time=start_time, end_time=end_time, limit=5000)
        discharging = self.get_sessions("discharging", start_time=start_time, end_time=end_time, limit=5000)
        dest = Path(target_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "exported_at_utc": datetime.now(tz=timezone.utc).isoformat(),
            "reading_count": len(readings),
            "readings": [
                {
                    "timestamp": r.timestamp,
                    "timestamp_iso_utc": datetime.fromtimestamp(r.timestamp, tz=timezone.utc).isoformat(),
                    "percentage": r.percentage,
                    "status": r.status.value,
                    "plugged_in": r.plugged_in,
                    "remaining_seconds": r.remaining_seconds,
                    "power_watts": r.power_watts,
                    "voltage_volts": r.voltage_volts,
                    "temperature_c": r.temperature_c,
                    "health_percent": r.health_percent,
                    "design_capacity_mwh": r.design_capacity_mwh,
                    "full_charge_capacity_mwh": r.full_charge_capacity_mwh,
                    "cycle_count": r.cycle_count,
                    "chemistry": r.chemistry,
                    "source": r.source,
                }
                for r in readings
            ],
            "charging_sessions": [
                {
                    "id": s.id,
                    "start_time": s.start_time,
                    "end_time": s.end_time,
                    "start_percent": s.start_percent,
                    "end_percent": s.end_percent,
                    "duration_seconds": s.duration_seconds,
                    "percent_gained": s.percent_delta,
                    "rate_percent_per_hour": s.rate_percent_per_hour,
                    "avg_power_watts": s.avg_power_watts,
                    "is_active": s.is_active,
                    "ended_reason": s.ended_reason,
                }
                for s in charging
            ],
            "discharging_sessions": [
                {
                    "id": s.id,
                    "start_time": s.start_time,
                    "end_time": s.end_time,
                    "start_percent": s.start_percent,
                    "end_percent": s.end_percent,
                    "duration_seconds": s.duration_seconds,
                    "percent_lost": s.percent_delta,
                    "rate_percent_per_hour": s.rate_percent_per_hour,
                    "avg_power_watts": s.avg_power_watts,
                    "is_active": s.is_active,
                    "ended_reason": s.ended_reason,
                }
                for s in discharging
            ],
        }
        dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return len(readings)
