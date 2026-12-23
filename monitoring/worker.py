"""Background Qt monitoring worker thread for continuous real-time battery & Bluetooth tracking."""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

from PySide6.QtCore import QThread, Signal

from config.settings import SettingsManager
from database.repository import BatteryRepository
from models.battery import BatteryReading, BatteryStatus
from models.bluetooth import BluetoothBatteryDevice
from monitoring.session_tracker import SessionTracker
from notifications.manager import NotificationEvaluator, NotificationEvent
from platforms.base import BatteryProvider

logger = logging.getLogger("sevenpercent.monitoring.worker")

_LIVE_POLL_SECONDS = 2.5
_BT_POLL_SECONDS = 5.0


def _bluetooth_snapshot(devices: list[BluetoothBatteryDevice]) -> tuple:
    """Create a comparable snapshot so the UI updates immediately on any change without flicker."""
    return tuple(
        (
            d.device_key,
            d.name,
            d.connected,
            d.battery_percent,
            d.left_percent,
            d.right_percent,
            d.case_percent,
            d.category,
        )
        for d in devices
    )


class BatteryMonitorWorker(QThread):
    """Continuously polls the OS battery provider and Bluetooth devices on a background thread.

    Updates the UI live every few seconds and persists immediately whenever battery percentage,
    charging state, power source, or connected Bluetooth devices change (as well as at the
    configured sampling interval). No manual refresh is ever required.
    """

    reading_ready = Signal(object)  # BatteryReading
    bluetooth_devices_ready = Signal(list)  # list[BluetoothBatteryDevice]
    notifications_ready = Signal(list)  # list[NotificationEvent]
    monitoring_error = Signal(str)
    sample_persisted = Signal()

    def __init__(
        self,
        provider: BatteryProvider,
        repository: BatteryRepository,
        settings: SettingsManager,
        parent: Optional[object] = None,
    ) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self._provider = provider
        self._repo = repository
        self._settings = settings
        interval = int(settings.get("sampling_interval_seconds", 30))
        self._tracker = SessionTracker(repository, sampling_interval_seconds=interval)
        self._notifier = NotificationEvaluator(settings.get, repository=repository)
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._last_persist_ts: float = 0.0
        self._last_prune_ts: float = 0.0
        self._last_bt_poll_ts: float = 0.0
        self._last_reading_state: Optional[tuple[Optional[int], BatteryStatus, Optional[bool]]] = None
        self._last_bt_snapshot: Optional[tuple] = None
        self._first_cycle = True
        self._consecutive_errors = 0

    def set_sampling_interval(self, seconds: int) -> None:
        self._tracker.set_sampling_interval(seconds)
        self._wake_event.set()

    def stop(self) -> None:
        """Signal graceful shutdown and finalize any open session."""
        self._stop_event.set()
        self._wake_event.set()
        self.wait(5000)

    def run(self) -> None:
        logger.info("BatteryMonitorWorker started (continuous live mode)")
        try:
            while not self._stop_event.is_set():
                interval = max(5, int(self._settings.get("sampling_interval_seconds", 30)))
                self._tracker.set_sampling_interval(interval)

                force_meta = self._first_cycle
                self._first_cycle = False

                try:
                    try:
                        reading = self._provider.read(force_refresh=force_meta)  # type: ignore[call-arg]
                    except TypeError:
                        reading = self._provider.read()
                    self._consecutive_errors = 0
                except Exception as exc:
                    self._consecutive_errors += 1
                    logger.warning("Battery read failed (attempt %d): %s", self._consecutive_errors, exc)
                    self.monitoring_error.emit(f"Temporary battery monitoring error: {exc}")
                    backoff = min(30.0, float(2 ** min(self._consecutive_errors, 4)))
                    self._wake_event.wait(timeout=backoff)
                    self._wake_event.clear()
                    continue

                self.reading_ready.emit(reading)

                # Continuously monitor Bluetooth devices in the background so connections,
                # disconnections, and battery percentage changes appear automatically.
                now = time.monotonic()
                bt_due = force_meta or (now - self._last_bt_poll_ts) >= _BT_POLL_SECONDS
                if bt_due:
                    self._last_bt_poll_ts = now
                    bt_inserted = 0
                    if hasattr(self._provider, "read_bluetooth_devices"):
                        try:
                            bt_devices = self._provider.read_bluetooth_devices()  # type: ignore[attr-defined]
                            bt_inserted = self._repo.upsert_bluetooth_devices(
                                bt_devices,
                                deduplicate_window_seconds=float(interval),
                            )
                        except Exception as exc:
                            logger.debug("Connected Bluetooth battery query failed: %s", exc)
                    try:
                        saved_bt = self._repo.get_saved_bluetooth_devices()
                        snap = _bluetooth_snapshot(saved_bt)
                        if snap != self._last_bt_snapshot or bt_inserted > 0:
                            self._last_bt_snapshot = snap
                            self.bluetooth_devices_ready.emit(saved_bt)
                        if bt_inserted > 0:
                            self.sample_persisted.emit()
                    except Exception as exc:
                        logger.debug("Loading saved Bluetooth devices failed: %s", exc)

                if reading.has_battery:
                    events: list[NotificationEvent] = self._notifier.evaluate(reading)
                    if events:
                        self.notifications_ready.emit(events)

                    # Persist immediately when state/plug/% changes OR at the configured interval
                    pct_int = int(round(float(reading.percentage))) if reading.percentage is not None else None
                    cur_state = (pct_int, reading.status, reading.plugged_in)
                    state_changed = self._last_reading_state is None or cur_state != self._last_reading_state
                    interval_due = self._last_persist_ts == 0.0 or (now - self._last_persist_ts) >= max(1, interval - 0.5)

                    if state_changed or interval_due:
                        try:
                            dedup = 0.0 if state_changed else None
                            if dedup is not None:
                                inserted_id = self._repo.insert_reading(reading, deduplicate_window_seconds=dedup)
                            else:
                                inserted_id = self._repo.insert_reading(reading)
                            self._tracker.process_reading(reading)
                            self._last_persist_ts = now
                            self._last_reading_state = cur_state
                            if inserted_id is not None or state_changed:
                                self.sample_persisted.emit()
                        except Exception as exc:
                            logger.exception("Failed persisting battery reading: %s", exc)
                            self.monitoring_error.emit(f"Database write error: {exc}")

                    # Enforce data retention policy once per hour
                    if (now - self._last_prune_ts) >= 3600.0:
                        self._last_prune_ts = now
                        retention = int(self._settings.get("retention_days", 0))
                        if retention > 0:
                            try:
                                removed = self._repo.prune_older_than(retention)
                                if removed > 0:
                                    logger.info("Retention pruned %d old battery readings", removed)
                            except Exception as exc:
                                logger.warning("Retention pruning failed: %s", exc)

                # Short sleep keeps UI live continuously without blocking or burning CPU
                self._wake_event.wait(timeout=_LIVE_POLL_SECONDS)
                self._wake_event.clear()
        finally:
            try:
                self._tracker.close_on_shutdown()
            except Exception as exc:
                logger.exception("Failed closing active session during shutdown: %s", exc)
            logger.info("BatteryMonitorWorker stopped cleanly")
