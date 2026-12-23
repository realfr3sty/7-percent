"""Main desktop window coordinating sidebar navigation, system tray, theme switching, and worker lifecycle."""

from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QCloseEvent, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QStackedWidget,
    QSystemTrayIcon,
    QWidget,
)

from analytics.engine import compute_quick_stats
from config.constants import APP_NAME
from config.settings import SettingsManager
from database.connection import DatabaseManager
from database.repository import BatteryRepository
from models.battery import BatteryReading, PlatformCapabilities
from monitoring.worker import BatteryMonitorWorker
from notifications.manager import NotificationEvent
from platforms.base import BatteryProvider
from ui.pages.about_page import AboutPage
from ui.pages.analytics_page import AnalyticsPage
from ui.pages.charging_sessions_page import ChargingSessionsPage
from ui.pages.dashboard_page import DashboardPage
from ui.pages.discharging_sessions_page import DischargingSessionsPage
from ui.pages.history_page import HistoryPage
from ui.pages.settings_page import SettingsPage
from ui.styles.icons import make_app_logo_pixmap
from ui.styles.theme import build_stylesheet, resolve_palette
from ui.widgets.sidebar import SidebarWidget
from ui.widgets.toast import ToastBanner

logger = logging.getLogger("sevenpercent.ui.main_window")


class MainWindow(QMainWindow):
    """Top-level 7 percent application window."""

    def __init__(
        self,
        provider: BatteryProvider,
        db: DatabaseManager,
        repository: BatteryRepository,
        settings: SettingsManager,
        capabilities: PlatformCapabilities,
        start_minimized: bool = False,
    ) -> None:
        super().__init__()
        self._provider = provider
        self._db = db
        self._repo = repository
        self._settings = settings
        self._caps = capabilities
        self._force_quit = False
        self._last_reading: Optional[BatteryReading] = None

        self._palette = resolve_palette(
            str(settings.get("theme", "dark")),
            str(settings.get("accent_color", "emerald")),
        )

        self.setWindowTitle(APP_NAME)
        self.resize(1240, 820)
        self.setMinimumSize(960, 640)
        self.setWindowIcon(QIcon(make_app_logo_pixmap(64, self._palette.accent)))

        root = QWidget()
        root.setObjectName("AppRoot")
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._sidebar = SidebarWidget(self._palette)
        self._sidebar.page_selected.connect(self._switch_page)
        root_layout.addWidget(self._sidebar)

        self._stack = QStackedWidget()
        root_layout.addWidget(self._stack, stretch=1)
        self.setCentralWidget(root)

        # Build pages
        self._dashboard = DashboardPage(
            palette=self._palette,
            on_open_history=lambda: self._sidebar.select_page("history"),
            repository=self._repo,
        )
        self._history = HistoryPage(self._repo, self._settings, self._palette)
        self._charging = ChargingSessionsPage(self._repo, self._palette)
        self._discharging = DischargingSessionsPage(self._repo, self._palette)
        self._analytics = AnalyticsPage(self._repo, self._palette)
        self._settings_page = SettingsPage(
            settings=self._settings,
            db=self._db,
            repository=self._repo,
            on_theme_changed=self._apply_theme,
            on_interval_changed=self._on_interval_changed,
            on_graph_prefs_changed=self._history.apply_graph_preferences,
            on_data_changed=self._refresh_all_views,
            on_toast=self._show_toast,
        )
        self._about = AboutPage(self._caps, self._palette)

        self._pages: dict[str, QWidget] = {
            "dashboard": self._dashboard,
            "history": self._history,
            "charging": self._charging,
            "discharging": self._discharging,
            "analytics": self._analytics,
            "settings": self._settings_page,
            "about": self._about,
        }
        for page in self._pages.values():
            self._stack.addWidget(page)

        self._toast = ToastBanner(self._palette, self)
        self._tray: Optional[QSystemTrayIcon] = None
        self._setup_tray()
        self._apply_theme()
        self._refresh_all_views()

        # React to OS light/dark theme change when theme == "auto"
        hints = QGuiApplication.styleHints()
        if hints is not None and hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(lambda _s: self._on_os_scheme_changed())

        # Start non-blocking monitoring worker
        self._worker = BatteryMonitorWorker(self._provider, self._repo, self._settings, self)
        self._worker.reading_ready.connect(self._on_reading_ready)
        self._worker.bluetooth_devices_ready.connect(self._on_bluetooth_devices_ready)
        self._worker.notifications_ready.connect(self._on_notifications_ready)
        self._worker.monitoring_error.connect(self._on_monitoring_error)
        self._worker.sample_persisted.connect(self._refresh_all_views)
        self._worker.start()

        if start_minimized and self._tray is not None and self._tray.isVisible():
            self.hide()

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(QIcon(make_app_logo_pixmap(32, self._palette.accent)), self)
        tray.setToolTip(APP_NAME)
        menu = QMenu(self)

        open_action = QAction(f"Open {APP_NAME}", self)
        open_action.triggered.connect(self._restore_from_tray)
        menu.addAction(open_action)

        menu.addSeparator()
        quit_action = QAction(f"Quit {APP_NAME}", self)
        quit_action.triggered.connect(self._quit_application)
        menu.addAction(quit_action)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _switch_page(self, key: str) -> None:
        page = self._pages.get(key)
        if page is not None:
            self._stack.setCurrentWidget(page)
            if key == "history":
                self._history.refresh()
            elif key == "charging":
                self._charging.refresh()
            elif key == "discharging":
                self._discharging.refresh()
            elif key == "analytics":
                self._analytics.refresh()
            elif key == "settings":
                self._settings_page.refresh_db_info()

    def _apply_theme(self) -> None:
        self._palette = resolve_palette(
            str(self._settings.get("theme", "dark")),
            str(self._settings.get("accent_color", "emerald")),
        )
        self.setStyleSheet(build_stylesheet(self._palette))
        self.setWindowIcon(QIcon(make_app_logo_pixmap(64, self._palette.accent)))
        self._sidebar.apply_palette(self._palette)
        self._dashboard.apply_palette(self._palette)
        self._history.apply_palette(self._palette)
        self._charging.apply_palette(self._palette)
        self._discharging.apply_palette(self._palette)
        self._analytics.apply_palette(self._palette)
        self._about.apply_palette(self._palette)
        self._toast.apply_palette(self._palette)
        if self._tray is not None:
            self._tray.setIcon(QIcon(make_app_logo_pixmap(32, self._palette.accent)))

    def _on_os_scheme_changed(self) -> None:
        if str(self._settings.get("theme", "dark")) == "auto":
            self._apply_theme()

    def _on_interval_changed(self, seconds: int) -> None:
        self._worker.set_sampling_interval(seconds)

    def _on_reading_ready(self, reading: BatteryReading) -> None:
        self._last_reading = reading
        self._dashboard.update_reading(reading)
        if self._tray is not None and bool(self._settings.get("show_tray_percentage", True)):
            if reading.has_battery and reading.percentage is not None:
                self._tray.setToolTip(f"{APP_NAME} · {reading.percentage:.0f}% ({reading.status.display_label})")
            else:
                self._tray.setToolTip(f"{APP_NAME} · No battery detected")

    def _on_notifications_ready(self, events: list[NotificationEvent]) -> None:
        for ev in events:
            if self._tray is not None and self._tray.supportsMessages():
                icon_type = QSystemTrayIcon.MessageIcon.Information
                if ev.severity == "warning":
                    icon_type = QSystemTrayIcon.MessageIcon.Warning
                elif ev.severity == "critical":
                    icon_type = QSystemTrayIcon.MessageIcon.Critical
                self._tray.showMessage(ev.title, ev.message, icon_type, 6000)
            else:
                self._show_toast(f"{ev.title}: {ev.message}", duration_ms=5000)

    def _on_bluetooth_devices_ready(self, devices: list) -> None:
        self._dashboard.update_bluetooth_devices(devices)
        self._history.update_bluetooth_devices(devices)

    def _on_monitoring_error(self, message: str) -> None:
        self._dashboard.show_error(message)

    def _refresh_all_views(self) -> None:
        readings = self._repo.get_readings()
        charging = self._repo.get_sessions("charging", limit=2000)
        discharging = self._repo.get_sessions("discharging", limit=2000)
        stats = compute_quick_stats(readings, charging, discharging)
        self._dashboard.update_quick_stats(stats)
        self._dashboard.refresh_inline_history()
        saved_bt = self._repo.get_saved_bluetooth_devices()
        self._dashboard.update_bluetooth_devices(saved_bt)
        self._settings_page.refresh_db_info()

        current = self._stack.currentWidget()
        if current is self._history:
            self._history.refresh()
        elif current is self._charging:
            self._charging.refresh()
        elif current is self._discharging:
            self._discharging.refresh()
        elif current is self._analytics:
            self._analytics.refresh()

    def _show_toast(self, message: str, duration_ms: int = 3400) -> None:
        self._toast.show_message(message, duration_ms=duration_ms)

    def _quit_application(self) -> None:
        self._force_quit = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        minimize_to_tray = bool(self._settings.get("minimize_to_tray", True))
        if (
            not self._force_quit
            and minimize_to_tray
            and self._tray is not None
            and self._tray.isVisible()
        ):
            event.ignore()
            self.hide()
            self._tray.showMessage(
                APP_NAME,
                "7 percent continues monitoring your battery in the background.",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )
            return

        logger.info("Shutting down 7 percent safely...")
        self._worker.stop()
        if self._tray is not None:
            self._tray.hide()
        self._db.close()
        event.accept()
