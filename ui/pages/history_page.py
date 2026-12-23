"""Battery History page with device switcher, circular indicator, interactive chart, and filters."""

from __future__ import annotations

from datetime import datetime, time as dt_time
from typing import Optional

from PySide6.QtCore import QDate, QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QDateEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from analytics.engine import range_key_to_bounds
from config.settings import SettingsManager
from database.repository import BatteryRepository
from models.battery import BatteryStatus
from models.bluetooth import BluetoothBatteryDevice
from ui.styles.icons import make_icon
from ui.styles.theme import ThemePalette
from ui.widgets.battery_chart import BatteryChartWidget
from ui.widgets.battery_gauge import CircularBatteryIndicator
from ui.widgets.stat_card import StatCard

RANGE_PRESETS: list[tuple[str, str]] = [
    ("1h", "1H"),
    ("6h", "6H"),
    ("12h", "12H"),
    ("24h", "24H"),
    ("7d", "7D"),
    ("30d", "30D"),
    ("all", "All"),
    ("custom", "Custom"),
]


class HistoryPage(QWidget):
    """Interactive historical battery line graph for This MacBook and any connected/saved Bluetooth device."""

    def __init__(
        self,
        repository: BatteryRepository,
        settings: SettingsManager,
        palette: ThemePalette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repo = repository
        self._settings = settings
        self._palette = palette
        self._active_range = str(settings.get("graph_default_range", "24h"))
        self._bt_devices: list[BluetoothBatteryDevice] = []
        self._selected_device_key: str = "__mac__"
        self._device_buttons: list[QPushButton] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Battery History")
        title.setObjectName("PageTitle")
        self._subtitle = QLabel("Interactive timeline recorded from your computer and Bluetooth devices")
        self._subtitle.setObjectName("PageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(self._subtitle)
        header.addLayout(title_col)
        header.addStretch()
        layout.addLayout(header)

        # Device switcher bar (This MacBook + connected & saved disconnected Bluetooth devices)
        self._switcher_bar = QFrame()
        self._switcher_bar.setObjectName("SegmentedBar")
        self._switcher_layout = QHBoxLayout(self._switcher_bar)
        self._switcher_layout.setContentsMargins(4, 4, 4, 4)
        self._switcher_layout.setSpacing(4)
        layout.addWidget(self._switcher_bar)

        # Circular progress indicator strip under device buttons and directly above the line graph
        indicator_card = QFrame()
        indicator_card.setObjectName("Card")
        indicator_row = QHBoxLayout(indicator_card)
        indicator_row.setContentsMargins(18, 12, 18, 12)
        indicator_row.setSpacing(16)

        self._circular_gauge = CircularBatteryIndicator(palette, diameter=74)
        indicator_row.addWidget(self._circular_gauge, alignment=Qt.AlignmentFlag.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        self._device_title = QLabel("This MacBook")
        self._device_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        self._inline_pct_label = QLabel("—")
        self._inline_pct_label.setStyleSheet("font-size: 28px; font-weight: 700;")
        self._device_meta = QLabel("Reading latest level…")
        self._device_meta.setObjectName("MutedLabel")
        info_col.addWidget(self._device_title)
        info_col.addWidget(self._inline_pct_label)
        info_col.addWidget(self._device_meta)
        indicator_row.addLayout(info_col)

        indicator_row.addStretch()

        # Range segmented controls placed cleanly inline with the indicator summary
        range_col = QVBoxLayout()
        range_col.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        range_col.setSpacing(8)
        seg_frame = QFrame()
        seg_frame.setObjectName("SegmentedBar")
        seg_layout = QHBoxLayout(seg_frame)
        seg_layout.setContentsMargins(4, 4, 4, 4)
        seg_layout.setSpacing(2)

        self._range_group = QButtonGroup(self)
        self._range_group.setExclusive(True)
        self._range_buttons: dict[str, QPushButton] = {}
        for key, label in RANGE_PRESETS:
            btn = QPushButton(label)
            btn.setObjectName("SegmentButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self._select_range(k))
            self._range_group.addButton(btn)
            self._range_buttons[key] = btn
            seg_layout.addWidget(btn)
        range_col.addWidget(seg_frame, alignment=Qt.AlignmentFlag.AlignRight)

        # Custom date pickers
        self._custom_container = QWidget()
        custom_layout = QHBoxLayout(self._custom_container)
        custom_layout.setContentsMargins(0, 0, 0, 0)
        custom_layout.setSpacing(8)
        custom_layout.addWidget(QLabel("From"))
        self._from_date = QDateEdit(QDate.currentDate().addDays(-7))
        self._from_date.setCalendarPopup(True)
        custom_layout.addWidget(self._from_date)
        custom_layout.addWidget(QLabel("To"))
        self._to_date = QDateEdit(QDate.currentDate())
        self._to_date.setCalendarPopup(True)
        custom_layout.addWidget(self._to_date)
        apply_btn = QPushButton("Apply")
        apply_btn.setObjectName("PrimaryButton")
        apply_btn.clicked.connect(self.refresh)
        custom_layout.addWidget(apply_btn)
        self._custom_container.setVisible(False)
        range_col.addWidget(self._custom_container, alignment=Qt.AlignmentFlag.AlignRight)

        indicator_row.addLayout(range_col)
        layout.addWidget(indicator_card)

        # Range summary strip
        summary_grid = QGridLayout()
        summary_grid.setSpacing(12)
        self._stat_count = StatCard("Readings in Range", "0")
        self._stat_min = StatCard("Minimum", "—")
        self._stat_max = StatCard("Maximum", "—")
        self._stat_avg = StatCard("Average", "—")
        summary_grid.addWidget(self._stat_count, 0, 0)
        summary_grid.addWidget(self._stat_min, 0, 1)
        summary_grid.addWidget(self._stat_max, 0, 2)
        summary_grid.addWidget(self._stat_avg, 0, 3)
        layout.addLayout(summary_grid)

        # Main interactive chart container
        chart_card = QFrame()
        chart_card.setObjectName("Card")
        chart_layout = QVBoxLayout(chart_card)
        chart_layout.setContentsMargins(16, 14, 16, 14)
        self._chart = BatteryChartWidget(
            palette,
            empty_title="No Battery History in This Range",
            empty_description=(
                "Historical readings are collected automatically every "
                f"{int(settings.get('sampling_interval_seconds', 30))} seconds and stored locally in SQLite. "
                "Keep 7 percent running to build your battery timeline."
            ),
            min_height=360,
        )
        chart_layout.addWidget(self._chart)
        layout.addWidget(chart_card, stretch=1)

        default_btn = self._range_buttons.get(self._active_range, self._range_buttons["24h"])
        default_btn.setChecked(True)
        self._bt_devices = self._repo.get_saved_bluetooth_devices()
        self._rebuild_device_switcher()
        self.apply_graph_preferences()
        self.refresh()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._circular_gauge.set_palette(palette)
        self._chart.apply_palette(palette)
        self._rebuild_device_switcher()

    def update_bluetooth_devices(self, devices: list[BluetoothBatteryDevice]) -> None:
        self._bt_devices = list(devices)
        self._rebuild_device_switcher()
        self.refresh()

    def _rebuild_device_switcher(self) -> None:
        for btn in self._device_buttons:
            self._switcher_layout.removeWidget(btn)
            btn.deleteLater()
        self._device_buttons.clear()
        while self._switcher_layout.count() > 0:
            item = self._switcher_layout.takeAt(0)
            if item is not None and item.widget() is not None:
                item.widget().deleteLater()

        entries: list[tuple[str, str, str]] = [("__mac__", "This MacBook", "computer")]
        for dev in self._bt_devices:
            pct = dev.primary_percent
            if dev.connected:
                label = f"{dev.name} ({pct}%)" if pct is not None else dev.name
            else:
                label = f"{dev.name} · Offline ({pct}%)" if pct is not None else f"{dev.name} · Offline"
            entries.append((dev.device_key, label, dev.icon_kind))

        valid_keys = {k for k, _, _ in entries}
        if self._selected_device_key not in valid_keys:
            self._selected_device_key = "__mac__"

        for key, label, icon_kind in entries:
            is_selected = key == self._selected_device_key
            btn = QPushButton(label)
            btn.setObjectName("SegmentButton")
            btn.setCheckable(True)
            btn.setChecked(is_selected)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            icon_color = "#FFFFFF" if is_selected else self._palette.text_secondary
            btn.setIcon(make_icon(icon_kind, color=icon_color, size=14))
            btn.setIconSize(QSize(14, 14))
            btn.clicked.connect(lambda _c=False, k=key: self._select_device(k))
            self._switcher_layout.addWidget(btn)
            self._device_buttons.append(btn)
        self._switcher_layout.addStretch(1)

    def _select_device(self, key: str) -> None:
        self._selected_device_key = key
        self._rebuild_device_switcher()
        self.refresh()

    def apply_graph_preferences(self) -> None:
        self._chart.set_preferences(
            show_shading=bool(self._settings.get("graph_show_session_shading", True)),
            smooth=bool(self._settings.get("graph_smooth_line", False)),
            show_grid=bool(self._settings.get("graph_show_grid", True)),
            show_points=bool(self._settings.get("graph_show_points", False)),
        )

    def _select_range(self, key: str) -> None:
        self._active_range = key
        self._custom_container.setVisible(key == "custom")
        if key != "custom":
            self.refresh()

    def refresh(self) -> None:
        # Always pull latest saved Bluetooth device list so offline devices & last % stay current
        self._bt_devices = self._repo.get_saved_bluetooth_devices()
        self._rebuild_device_switcher()

        if self._active_range == "custom":
            start_qd = self._from_date.date()
            end_qd = self._to_date.date()
            start_dt = datetime.combine(start_qd.toPython(), dt_time.min)
            end_dt = datetime.combine(end_qd.toPython(), dt_time.max)
            start_ts, end_ts = start_dt.timestamp(), end_dt.timestamp()
        else:
            start_ts, end_ts = range_key_to_bounds(self._active_range)

        window_bounds = (
            (start_ts, end_ts)
            if (start_ts is not None and end_ts is not None and self._active_range != "all")
            else None
        )

        if self._selected_device_key != "__mac__":
            dev = next((d for d in self._bt_devices if d.device_key == self._selected_device_key), None)
            readings = self._repo.get_bluetooth_readings(
                self._selected_device_key,
                start_time=start_ts,
                end_time=end_ts,
            )
            total_count = self._repo.get_bluetooth_reading_count(self._selected_device_key)
            self._update_bt_indicator(dev, total_count)
            self._update_summary_cards(readings)

            dev_name = dev.name if dev is not None else "Bluetooth Device"
            if total_count == 0:
                self._chart.set_empty_content(
                    f"No Battery History Yet for {dev_name}",
                    "7 percent automatically saves real battery readings reported by macOS whenever this device is connected.",
                )
            else:
                self._chart.set_empty_content(
                    f"No Readings in Selected Time Range for {dev_name}",
                    "Try expanding the filter range (for example, 7D, 30D, or All) or choosing a different custom date window.",
                )
            self._chart.set_readings(readings, window_bounds=window_bounds)
            return

        readings = self._repo.get_readings(start_time=start_ts, end_time=end_ts)
        latest = self._repo.get_latest_reading()
        self._update_mac_indicator(latest)
        self._update_summary_cards(readings)

        interval = int(self._settings.get("sampling_interval_seconds", 30))
        if self._repo.get_reading_count() == 0:
            self._chart.set_empty_content(
                "No Battery History Recorded Yet",
                f"Automatic collection runs every {interval} seconds while 7 percent is open. "
                "No simulated readings are generated.",
            )
        else:
            self._chart.set_empty_content(
                "No Readings in Selected Time Range",
                "Try expanding the filter range (for example, 7D or All) or choosing a different custom date window.",
            )
        self._chart.set_readings(readings, window_bounds=window_bounds)

    def _update_mac_indicator(self, latest: Optional[object]) -> None:
        self._device_title.setText("This MacBook")
        self._subtitle.setText("Interactive timeline recorded from your computer's battery")
        if latest is None or not latest.has_battery or latest.percentage is None:  # type: ignore[attr-defined]
            self._circular_gauge.update_state(None, BatteryStatus.UNKNOWN, icon_kind="computer", connected=True)
            self._inline_pct_label.setText("—")
            self._device_meta.setText("No saved computer battery readings yet")
            return
        pct = float(latest.percentage)  # type: ignore[attr-defined]
        status = latest.status  # type: ignore[attr-defined]
        ts = datetime.fromtimestamp(float(latest.timestamp)).strftime("%b %d, %H:%M:%S")  # type: ignore[attr-defined]
        self._circular_gauge.update_state(pct, status, icon_kind="computer", connected=True)
        self._inline_pct_label.setText(f"{pct:.0f}%")
        self._device_meta.setText(f"{status.display_label} · Last recorded {ts}")

    def _update_bt_indicator(self, dev: Optional[BluetoothBatteryDevice], total_count: int) -> None:
        if dev is None:
            self._circular_gauge.update_state(None, BatteryStatus.UNKNOWN, icon_kind="bluetooth", connected=False)
            self._device_title.setText("Bluetooth Device")
            self._inline_pct_label.setText("—")
            self._device_meta.setText("No saved data")
            return
        primary = dev.primary_percent
        pct = float(primary) if primary is not None else None
        status = (
            BatteryStatus.FULL
            if (pct is not None and pct >= 99.5 and dev.connected)
            else BatteryStatus.DISCHARGING
            if pct is not None
            else BatteryStatus.UNKNOWN
        )
        self._circular_gauge.update_state(pct, status, icon_kind=dev.icon_kind, connected=dev.connected)
        self._device_title.setText(
            f"{dev.name} · Connected" if dev.connected else f"{dev.name} · Disconnected"
        )
        self._inline_pct_label.setText(f"{pct:.0f}%" if pct is not None else "BT")
        state_desc = "Live connected device" if dev.connected else "Showing saved history while disconnected"
        self._subtitle.setText(f"{dev.name} · {state_desc}")
        parts = [f"{total_count:,} saved reading{'s' if total_count != 1 else ''}"]
        if dev.category:
            parts.append(dev.category)
        if dev.last_seen is not None:
            parts.append(f"Last seen {datetime.fromtimestamp(dev.last_seen).strftime('%b %d, %H:%M')}")
        self._device_meta.setText(" · ".join(parts))

    def _update_summary_cards(self, readings: list) -> None:
        pcts = [float(r.percentage) for r in readings if r.percentage is not None]
        self._stat_count.set_value(f"{len(pcts):,}")
        if pcts:
            self._stat_min.set_value(f"{min(pcts):.1f}%")
            self._stat_max.set_value(f"{max(pcts):.1f}%")
            self._stat_avg.set_value(f"{sum(pcts) / len(pcts):.1f}%")
        else:
            self._stat_min.set_value("—")
            self._stat_max.set_value("—")
            self._stat_avg.set_value("—")
