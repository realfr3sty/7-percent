"""Settings page covering theme, accent, sampling, notifications, startup, tray, retention, export, backup, restore, and reset."""

from __future__ import annotations

from datetime import datetime
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from config.constants import ACCENT_COLORS, MAX_SAMPLING_INTERVAL_SECONDS, MIN_SAMPLING_INTERVAL_SECONDS
from config.logging_config import get_backup_dir
from config.settings import SettingsManager
from database.connection import DatabaseManager
from database.repository import BatteryRepository
from platforms.autostart import set_autostart_enabled


class SettingsPage(QWidget):
    """Comprehensive preferences and local SQLite data management view."""

    def __init__(
        self,
        settings: SettingsManager,
        db: DatabaseManager,
        repository: BatteryRepository,
        on_theme_changed: Callable[[], None],
        on_interval_changed: Callable[[int], None],
        on_graph_prefs_changed: Callable[[], None],
        on_data_changed: Callable[[], None],
        on_toast: Callable[[str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._db = db
        self._repo = repository
        self._on_theme_changed = on_theme_changed
        self._on_interval_changed = on_interval_changed
        self._on_graph_prefs_changed = on_graph_prefs_changed
        self._on_data_changed = on_data_changed
        self._on_toast = on_toast
        self._loading = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 24, 28, 28)
        layout.setSpacing(18)

        title = QLabel("Settings")
        title.setObjectName("PageTitle")
        sub = QLabel("Customize appearance, sampling frequency, desktop notifications, and local SQLite storage.")
        sub.setObjectName("PageSubtitle")
        layout.addWidget(title)
        layout.addWidget(sub)

        # 1. Appearance
        app_card, app_form = self._make_section("Appearance")
        self._theme_combo = QComboBox()
        self._theme_combo.addItem("Dark (Default)", "dark")
        self._theme_combo.addItem("Light", "light")
        self._theme_combo.addItem("Automatic (Match System)", "auto")
        self._theme_combo.currentIndexChanged.connect(self._save_appearance)
        app_form.addRow("Theme", self._theme_combo)

        self._accent_combo = QComboBox()
        for key, meta in ACCENT_COLORS.items():
            self._accent_combo.addItem(meta["name"], key)
        self._accent_combo.currentIndexChanged.connect(self._save_appearance)
        app_form.addRow("Accent Color", self._accent_combo)
        layout.addWidget(app_card)

        # 2. Monitoring & System
        mon_card, mon_form = self._make_section("Monitoring & System")
        self._interval_spin = QSpinBox()
        self._interval_spin.setRange(MIN_SAMPLING_INTERVAL_SECONDS, MAX_SAMPLING_INTERVAL_SECONDS)
        self._interval_spin.setSuffix(" seconds")
        self._interval_spin.valueChanged.connect(self._save_interval)
        mon_form.addRow("Sampling Interval", self._interval_spin)

        self._autostart_chk = QCheckBox("Start 7 percent automatically when I sign in")
        self._autostart_chk.toggled.connect(self._save_autostart)
        mon_form.addRow("Startup", self._autostart_chk)

        self._tray_chk = QCheckBox("Minimize to system tray when closing the window")
        self._tray_chk.toggled.connect(lambda v: self._set("minimize_to_tray", v))
        mon_form.addRow("System Tray", self._tray_chk)

        self._tray_pct_chk = QCheckBox("Display battery percentage in system tray tooltip")
        self._tray_pct_chk.toggled.connect(lambda v: self._set("show_tray_percentage", v))
        mon_form.addRow("", self._tray_pct_chk)
        layout.addWidget(mon_card)

        # 3. Graph Preferences
        g_card, g_form = self._make_section("Graph Preferences")
        self._range_combo = QComboBox()
        for key, label in [
            ("1h", "Last Hour"),
            ("6h", "Last 6 Hours"),
            ("12h", "Last 12 Hours"),
            ("24h", "Last 24 Hours"),
            ("7d", "Last 7 Days"),
            ("30d", "Last 30 Days"),
            ("all", "All History"),
        ]:
            self._range_combo.addItem(label, key)
        self._range_combo.currentIndexChanged.connect(
            lambda: self._set("graph_default_range", self._range_combo.currentData())
        )
        g_form.addRow("Default Time Range", self._range_combo)

        self._shading_chk = QCheckBox("Highlight charging and discharging session bands")
        self._shading_chk.toggled.connect(lambda v: self._save_graph_pref("graph_show_session_shading", v))
        g_form.addRow("Session Bands", self._shading_chk)

        self._smooth_chk = QCheckBox("Smooth line interpolation between closely spaced readings")
        self._smooth_chk.toggled.connect(lambda v: self._save_graph_pref("graph_smooth_line", v))
        g_form.addRow("Curve Style", self._smooth_chk)

        self._grid_chk = QCheckBox("Show horizontal and vertical grid lines")
        self._grid_chk.toggled.connect(lambda v: self._save_graph_pref("graph_show_grid", v))
        g_form.addRow("Grid", self._grid_chk)

        self._points_chk = QCheckBox("Show individual reading marker points")
        self._points_chk.toggled.connect(lambda v: self._save_graph_pref("graph_show_points", v))
        g_form.addRow("Markers", self._points_chk)
        layout.addWidget(g_card)

        # 4. Desktop Notifications
        n_card, n_form = self._make_section("Desktop Notifications")
        self._notif_enabled = QCheckBox("Enable desktop battery notifications")
        self._notif_enabled.toggled.connect(lambda v: self._set("notifications_enabled", v))
        n_form.addRow("Notifications", self._notif_enabled)

        self._low_20_row = self._make_threshold_row("Low battery alert", "notify_low_20", "notify_low_20_threshold", n_form)
        self._crit_10_row = self._make_threshold_row("Critical battery alert", "notify_critical_10", "notify_critical_10_threshold", n_form)
        self._high_80_row = self._make_threshold_row("High charge alert", "notify_high_80", "notify_high_80_threshold", n_form)
        self._full_100_row = self._make_threshold_row("Full battery alert", "notify_full_100", "notify_full_100_threshold", n_form)

        self._plug_in_chk = QCheckBox("Notify when charger is connected")
        self._plug_in_chk.toggled.connect(lambda v: self._set("notify_charger_connected", v))
        n_form.addRow("Power Events", self._plug_in_chk)

        self._plug_out_chk = QCheckBox("Notify when charger is disconnected")
        self._plug_out_chk.toggled.connect(lambda v: self._set("notify_charger_disconnected", v))
        n_form.addRow("", self._plug_out_chk)
        layout.addWidget(n_card)

        # 5. Data Management & Backup
        d_card, d_form = self._make_section("Local Data Management (SQLite)")
        self._retention_spin = QSpinBox()
        self._retention_spin.setRange(0, 3650)
        self._retention_spin.setSuffix(" days (0 = keep all)")
        self._retention_spin.valueChanged.connect(lambda v: self._set("retention_days", int(v)))
        d_form.addRow("Data Retention", self._retention_spin)

        self._export_fmt_combo = QComboBox()
        self._export_fmt_combo.addItem("CSV Spreadsheet (.csv)", "csv")
        self._export_fmt_combo.addItem("JSON Archive (.json)", "json")
        self._export_fmt_combo.currentIndexChanged.connect(
            lambda: self._set("export_default_format", self._export_fmt_combo.currentData())
        )
        d_form.addRow("Default Export Format", self._export_fmt_combo)

        self._db_info_label = QLabel("")
        self._db_info_label.setObjectName("MutedLabel")
        d_form.addRow("Database Status", self._db_info_label)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        csv_btn = QPushButton("Export CSV")
        csv_btn.setObjectName("SecondaryButton")
        csv_btn.clicked.connect(self._export_csv)
        json_btn = QPushButton("Export JSON")
        json_btn.setObjectName("SecondaryButton")
        json_btn.clicked.connect(self._export_json)
        backup_btn = QPushButton("Backup Database")
        backup_btn.setObjectName("SecondaryButton")
        backup_btn.clicked.connect(self._backup_db)
        restore_btn = QPushButton("Restore Backup")
        restore_btn.setObjectName("SecondaryButton")
        restore_btn.clicked.connect(self._restore_db)
        clear_btn = QPushButton("Clear History")
        clear_btn.setObjectName("DangerButton")
        clear_btn.clicked.connect(self._clear_history)

        for btn in (csv_btn, json_btn, backup_btn, restore_btn, clear_btn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            actions.addWidget(btn)
        actions.addStretch()
        d_form.addRow("Actions", actions)

        integrity_btn = QPushButton("Run Integrity Check")
        integrity_btn.setObjectName("SecondaryButton")
        integrity_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        integrity_btn.clicked.connect(self._check_integrity)
        reset_btn = QPushButton("Reset Application Settings")
        reset_btn.setObjectName("DangerButton")
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(self._reset_settings)

        util_row = QHBoxLayout()
        util_row.setSpacing(10)
        util_row.addWidget(integrity_btn)
        util_row.addWidget(reset_btn)
        util_row.addStretch()
        d_form.addRow("Maintenance", util_row)
        layout.addWidget(d_card)

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        self.load_from_settings()
        self.refresh_db_info()

    def _make_section(self, heading: str) -> tuple[QFrame, QFormLayout]:
        card = QFrame()
        card.setObjectName("Card")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(12)
        title = QLabel(heading)
        title.setObjectName("SectionTitle")
        outer.addWidget(title)
        form = QFormLayout()
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(form)
        return card, form

    def _make_threshold_row(
        self,
        label: str,
        enabled_key: str,
        threshold_key: str,
        form: QFormLayout,
    ) -> tuple[QCheckBox, QSpinBox]:
        row = QHBoxLayout()
        row.setSpacing(12)
        chk = QCheckBox("Enabled")
        spin = QSpinBox()
        spin.setRange(1, 100)
        spin.setSuffix(" %")
        spin.setFixedWidth(92)
        chk.toggled.connect(lambda v, k=enabled_key: self._set(k, v))
        spin.valueChanged.connect(lambda v, k=threshold_key: self._set(k, int(v)))
        row.addWidget(chk)
        row.addWidget(spin)
        row.addStretch()
        form.addRow(label, row)
        return chk, spin

    def load_from_settings(self) -> None:
        self._loading = True
        try:
            self._set_combo_data(self._theme_combo, self._settings.get("theme", "dark"))
            self._set_combo_data(self._accent_combo, self._settings.get("accent_color", "emerald"))
            self._interval_spin.setValue(int(self._settings.get("sampling_interval_seconds", 30)))
            self._autostart_chk.setChecked(bool(self._settings.get("start_with_os", False)))
            self._tray_chk.setChecked(bool(self._settings.get("minimize_to_tray", True)))
            self._tray_pct_chk.setChecked(bool(self._settings.get("show_tray_percentage", True)))
            self._set_combo_data(self._range_combo, self._settings.get("graph_default_range", "24h"))
            self._shading_chk.setChecked(bool(self._settings.get("graph_show_session_shading", True)))
            self._smooth_chk.setChecked(bool(self._settings.get("graph_smooth_line", False)))
            self._grid_chk.setChecked(bool(self._settings.get("graph_show_grid", True)))
            self._points_chk.setChecked(bool(self._settings.get("graph_show_points", False)))

            self._notif_enabled.setChecked(bool(self._settings.get("notifications_enabled", True)))
            self._low_20_row[0].setChecked(bool(self._settings.get("notify_low_20", True)))
            self._low_20_row[1].setValue(int(self._settings.get("notify_low_20_threshold", 20)))
            self._crit_10_row[0].setChecked(bool(self._settings.get("notify_critical_10", True)))
            self._crit_10_row[1].setValue(int(self._settings.get("notify_critical_10_threshold", 10)))
            self._high_80_row[0].setChecked(bool(self._settings.get("notify_high_80", True)))
            self._high_80_row[1].setValue(int(self._settings.get("notify_high_80_threshold", 80)))
            self._full_100_row[0].setChecked(bool(self._settings.get("notify_full_100", True)))
            self._full_100_row[1].setValue(int(self._settings.get("notify_full_100_threshold", 100)))
            self._plug_in_chk.setChecked(bool(self._settings.get("notify_charger_connected", True)))
            self._plug_out_chk.setChecked(bool(self._settings.get("notify_charger_disconnected", True)))

            self._retention_spin.setValue(int(self._settings.get("retention_days", 0)))
            self._set_combo_data(self._export_fmt_combo, self._settings.get("export_default_format", "csv"))
        finally:
            self._loading = False

    def refresh_db_info(self) -> None:
        count = self._repo.get_reading_count()
        size_kb = self._db.get_file_size_bytes() / 1024.0
        self._db_info_label.setText(f"{count:,} readings · {size_kb:.1f} KB · {self._db.db_path}")

    @staticmethod
    def _set_combo_data(combo: QComboBox, value: object) -> None:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _set(self, key: str, value: object) -> None:
        if self._loading:
            return
        self._settings.set(key, value)

    def _save_appearance(self) -> None:
        if self._loading:
            return
        self._settings.set("theme", self._theme_combo.currentData())
        self._settings.set("accent_color", self._accent_combo.currentData())
        self._on_theme_changed()

    def _save_interval(self, value: int) -> None:
        if self._loading:
            return
        self._settings.set("sampling_interval_seconds", int(value))
        self._on_interval_changed(int(value))
        self._on_toast(f"Sampling interval updated to {int(value)}s")

    def _save_autostart(self, enabled: bool) -> None:
        if self._loading:
            return
        ok, message = set_autostart_enabled(enabled)
        if ok:
            self._settings.set("start_with_os", enabled)
            self._on_toast(message)
        else:
            self._loading = True
            self._autostart_chk.setChecked(not enabled)
            self._loading = False
            self._on_toast(message)

    def _save_graph_pref(self, key: str, value: bool) -> None:
        if self._loading:
            return
        self._settings.set(key, value)
        self._on_graph_prefs_changed()

    def _export_csv(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Battery History (CSV)", f"7_percent_history_{stamp}.csv", "CSV Files (*.csv)"
        )
        if not path:
            return
        try:
            count = self._repo.export_csv(path)
            self._on_toast(f"Exported {count:,} readings to CSV.")
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", f"Could not export CSV:\n{exc}")

    def _export_json(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Battery History (JSON)", f"7_percent_history_{stamp}.json", "JSON Files (*.json)"
        )
        if not path:
            return
        try:
            count = self._repo.export_json(path)
            self._on_toast(f"Exported {count:,} readings and sessions to JSON.")
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", f"Could not export JSON:\n{exc}")

    def _backup_db(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_dir = get_backup_dir()
        default_dir.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Backup 7 percent Database",
            str(default_dir / f"7_percent_backup_{stamp}.db"),
            "SQLite Database (*.db)",
        )
        if not path:
            return
        try:
            self._db.backup_to(path)
            self._on_toast("Database backup created successfully.")
        except Exception as exc:
            QMessageBox.critical(self, "Backup Failed", f"Could not create backup:\n{exc}")

    def _restore_db(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Restore 7 percent Database Backup", str(get_backup_dir()), "SQLite Database (*.db)"
        )
        if not path:
            return
        reply = QMessageBox.question(
            self,
            "Restore Database Backup",
            "Restoring a backup replaces your current local history and settings. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            self._db.restore_from(path)
            self._settings.reload()
            self.load_from_settings()
            self._on_theme_changed()
            self._on_data_changed()
            self.refresh_db_info()
            self._on_toast("Database restored and verified.")
        except Exception as exc:
            QMessageBox.critical(self, "Restore Failed", f"Could not restore backup:\n{exc}")

    def _clear_history(self) -> None:
        reply = QMessageBox.warning(
            self,
            "Clear All Battery History",
            "This permanently deletes all recorded battery readings, charging/discharging sessions, and notification logs from your local SQLite database. Your settings are preserved.\n\nDo you want to continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            self._repo.clear_history()
            self._on_data_changed()
            self.refresh_db_info()
            self._on_toast("Battery history cleared.")
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"Could not clear history:\n{exc}")

    def _check_integrity(self) -> None:
        ok, msg = self._db.check_integrity()
        if ok:
            QMessageBox.information(self, "Database Integrity", f"SQLite integrity check passed: {msg}")
        else:
            QMessageBox.warning(self, "Database Integrity Issue", f"SQLite reported: {msg}")

    def _reset_settings(self) -> None:
        reply = QMessageBox.question(
            self,
            "Reset Application Settings",
            "Reset theme, sampling interval, notification thresholds, and graph preferences to default values? Recorded battery history will not be deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._settings.reset_to_defaults()
        self.load_from_settings()
        self._on_theme_changed()
        self._on_graph_prefs_changed()
        self._on_interval_changed(int(self._settings.get("sampling_interval_seconds", 30)))
        self._on_toast("Application settings reset to defaults.")
