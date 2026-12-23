"""Main Dashboard page displaying live battery status, circular device gauge, and inline history graph."""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from analytics.engine import format_duration, range_key_to_bounds
from database.repository import BatteryRepository
from models.battery import BatteryReading, BatteryStatus, QuickStats
from models.bluetooth import BluetoothBatteryDevice
from ui.styles.icons import make_icon
from ui.styles.theme import ThemePalette
from ui.widgets.battery_chart import BatteryChartWidget
from ui.widgets.battery_gauge import (
    AnimatedBatteryGauge,
    BatteryLevelBar,
    CircularBatteryIndicator,
)
from ui.widgets.stat_card import StatCard

INLINE_RANGE_PRESETS: list[tuple[str, str]] = [
    ("1h", "1H"),
    ("6h", "6H"),
    ("24h", "24H"),
    ("7d", "7D"),
    ("30d", "30D"),
    ("all", "All"),
]


class DashboardPage(QWidget):
    """Primary desktop overview with device switcher, circular indicator, inline line graph, and stats."""

    def __init__(
        self,
        palette: ThemePalette,
        on_open_history: Callable[[], None],
        repository: Optional[BatteryRepository] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._on_open_history = on_open_history
        self._repo = repository
        self._last_reading: Optional[BatteryReading] = None
        self._bt_devices: list[BluetoothBatteryDevice] = []
        self._last_bt_snapshot: Optional[tuple] = None
        self._selected_device_key: str = "__mac__"
        self._selected_range: str = "24h"
        self._device_buttons: list[QPushButton] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 24, 28, 28)
        layout.setSpacing(20)

        # Header
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Dashboard")
        title.setObjectName("PageTitle")
        self._subtitle = QLabel("Live computer & Bluetooth battery telemetry stored locally in SQLite")
        self._subtitle.setObjectName("PageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(self._subtitle)
        header.addLayout(title_col)
        header.addStretch()

        self._history_btn = QPushButton("View History")
        self._history_btn.setObjectName("SecondaryButton")
        self._history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._history_btn.clicked.connect(self._on_open_history)
        header.addWidget(self._history_btn)
        layout.addLayout(header)

        # Device switcher bar: This MacBook + connected & saved (even disconnected) Bluetooth devices
        self._switcher_bar = QFrame()
        self._switcher_bar.setObjectName("SegmentedBar")
        self._switcher_layout = QHBoxLayout(self._switcher_bar)
        self._switcher_layout.setContentsMargins(4, 4, 4, 4)
        self._switcher_layout.setSpacing(4)
        layout.addWidget(self._switcher_bar)
        self._rebuild_device_switcher()

        # Unified Hero Card: Circular Progress Indicator (with device icon inside + inline %) ABOVE the line graph
        hero = QFrame()
        hero.setObjectName("HeroCard")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(24, 22, 24, 20)
        hero_layout.setSpacing(16)

        hero_top = QHBoxLayout()
        hero_top.setSpacing(20)

        # Circular progress indicator with device icon centered inside
        self._circular_gauge = CircularBatteryIndicator(palette, diameter=94)
        hero_top.addWidget(self._circular_gauge, alignment=Qt.AlignmentFlag.AlignVCenter)

        pct_col = QVBoxLayout()
        pct_col.setSpacing(3)
        self._status_label = QLabel("Reading battery state…")
        self._status_label.setStyleSheet("font-size: 14px; font-weight: 600;")
        self._percent_label = QLabel("—")
        self._percent_label.setObjectName("HeroPercent")
        self._plug_label = QLabel("Power source: Checking")
        self._plug_label.setObjectName("SecondaryLabel")
        pct_col.addWidget(self._status_label)
        pct_col.addWidget(self._percent_label)
        pct_col.addWidget(self._plug_label)
        hero_top.addLayout(pct_col)

        hero_top.addStretch()

        gauge_col = QVBoxLayout()
        gauge_col.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        self._gauge = AnimatedBatteryGauge(palette)
        self._updated_label = QLabel("Waiting for first sample")
        self._updated_label.setObjectName("MutedLabel")
        self._updated_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        gauge_col.addWidget(self._gauge)
        gauge_col.addWidget(self._updated_label)
        hero_top.addLayout(gauge_col)
        hero_layout.addLayout(hero_top)

        self._progress_bar = BatteryLevelBar(palette)
        hero_layout.addWidget(self._progress_bar)

        self._notice_label = QLabel("")
        self._notice_label.setObjectName("SecondaryLabel")
        self._notice_label.setWordWrap(True)
        self._notice_label.setVisible(False)
        hero_layout.addWidget(self._notice_label)

        # Subtle divider between circular progress indicator and inline line graph
        divider = QFrame()
        divider.setObjectName("Divider")
        hero_layout.addWidget(divider)

        # Inline graph header with range switcher
        chart_header = QHBoxLayout()
        self._chart_title = QLabel("Battery History")
        self._chart_title.setObjectName("SectionTitle")
        chart_header.addWidget(self._chart_title)
        chart_header.addStretch()

        range_bar = QFrame()
        range_bar.setObjectName("SegmentedBar")
        range_layout = QHBoxLayout(range_bar)
        range_layout.setContentsMargins(3, 3, 3, 3)
        range_layout.setSpacing(2)
        self._range_group = QButtonGroup(self)
        self._range_group.setExclusive(True)
        self._range_buttons: dict[str, QPushButton] = {}
        for key, label in INLINE_RANGE_PRESETS:
            btn = QPushButton(label)
            btn.setObjectName("SegmentButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self._select_range(k))
            self._range_group.addButton(btn)
            self._range_buttons[key] = btn
            range_layout.addWidget(btn)
        self._range_buttons[self._selected_range].setChecked(True)
        chart_header.addWidget(range_bar)
        hero_layout.addLayout(chart_header)

        self._inline_chart = BatteryChartWidget(
            palette,
            empty_title="No Battery History Recorded Yet",
            empty_description="Keep 7 percent running to record real readings for this device in SQLite.",
            show_toolbar=True,
            min_height=250,
        )
        hero_layout.addWidget(self._inline_chart)

        layout.addWidget(hero)

        # Quick statistics section
        qs_title = QLabel("Quick Statistics")
        qs_title.setObjectName("SectionTitle")
        layout.addWidget(qs_title)

        qs_grid = QGridLayout()
        qs_grid.setSpacing(12)
        self._card_current = StatCard("Current Level", "—", "Latest live reading")
        self._card_high = StatCard("Highest Recorded", "—", "All saved readings")
        self._card_low = StatCard("Lowest Recorded", "—", "All saved readings")
        self._card_avg = StatCard("Average Level", "—", "All saved readings")
        self._card_chg_dur = StatCard("Charging Duration", "0s", "Recorded sessions")
        self._card_dis_dur = StatCard("Discharging Duration", "0s", "Recorded sessions")

        qs_grid.addWidget(self._card_current, 0, 0)
        qs_grid.addWidget(self._card_high, 0, 1)
        qs_grid.addWidget(self._card_low, 0, 2)
        qs_grid.addWidget(self._card_avg, 1, 0)
        qs_grid.addWidget(self._card_chg_dur, 1, 1)
        qs_grid.addWidget(self._card_dis_dur, 1, 2)
        layout.addLayout(qs_grid)

        # Hardware & Battery Information (strictly real OS-exposed values only)
        hw_title = QLabel("Hardware & Battery Information")
        hw_title.setObjectName("SectionTitle")
        layout.addWidget(hw_title)

        hw_note = QLabel(
            "Only measurements reliably exposed by your operating system are displayed. "
            "Unsupported fields appear as Unavailable and are never estimated or fabricated."
        )
        hw_note.setObjectName("MutedLabel")
        hw_note.setWordWrap(True)
        layout.addWidget(hw_note)

        hw_grid = QGridLayout()
        hw_grid.setSpacing(12)
        self._hw_remaining = StatCard("Estimated Time Remaining", "Unavailable", "OS estimate")
        self._hw_health = StatCard("Battery Health", "Unavailable", "Full / design capacity")
        self._hw_power = StatCard("Electrical Power", "Unavailable", "Real OS wattage only")
        self._hw_design = StatCard("Design Capacity", "Unavailable", "Factory specification")
        self._hw_full = StatCard("Full Charge Capacity", "Unavailable", "Current max capacity")
        self._hw_cycles = StatCard("Cycle Count", "Unavailable", "Reported charge cycles")
        self._hw_temp = StatCard("Battery Temperature", "Unavailable", "OS thermal sensor")
        self._hw_tech = StatCard("Battery Technology", "Unavailable", "Reported chemistry")
        self._hw_voltage = StatCard("Terminal Voltage", "Unavailable", "Live pack voltage")

        cards = [
            self._hw_remaining,
            self._hw_health,
            self._hw_power,
            self._hw_design,
            self._hw_full,
            self._hw_cycles,
            self._hw_temp,
            self._hw_tech,
            self._hw_voltage,
        ]
        for idx, card in enumerate(cards):
            hw_grid.addWidget(card, idx // 3, idx % 3)
        layout.addLayout(hw_grid)

        # Connected & Saved Bluetooth Devices (history retained even when disconnected)
        bt_title = QLabel("Bluetooth Devices (Connected & Saved History)")
        bt_title.setObjectName("SectionTitle")
        layout.addWidget(bt_title)

        bt_note = QLabel(
            "Updated automatically in real time as devices connect, disconnect, or report battery changes. "
            "Previously connected devices remain selectable so you can review their last known percentage and history even when disconnected."
        )
        bt_note.setObjectName("MutedLabel")
        bt_note.setWordWrap(True)
        layout.addWidget(bt_note)

        self._bt_empty = QLabel("No Bluetooth devices detected yet. Connect an accessory and 7 percent will show it automatically.")
        self._bt_empty.setObjectName("SecondaryLabel")
        layout.addWidget(self._bt_empty)

        self._bt_grid = QGridLayout()
        self._bt_grid.setSpacing(12)
        self._bt_cards: list[StatCard] = []
        layout.addLayout(self._bt_grid)

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._circular_gauge.set_palette(palette)
        self._gauge.set_palette(palette)
        self._progress_bar.set_palette(palette)
        self._inline_chart.apply_palette(palette)
        self._rebuild_device_switcher()
        self._render_hero()

    def _device_key(self, dev: BluetoothBatteryDevice) -> str:
        return dev.device_key

    def _format_bt_button_label(self, dev: BluetoothBatteryDevice) -> str:
        pct = dev.primary_percent
        if dev.connected:
            return f"{dev.name} ({pct}%)" if pct is not None else dev.name
        if pct is not None:
            return f"{dev.name} · Offline ({pct}%)"
        return f"{dev.name} · Offline"

    def _rebuild_device_switcher(self) -> None:
        for btn in self._device_buttons:
            self._switcher_layout.removeWidget(btn)
            btn.deleteLater()
        self._device_buttons.clear()
        # Clear trailing stretch item if present
        while self._switcher_layout.count() > 0:
            item = self._switcher_layout.takeAt(0)
            if item is not None and item.widget() is not None:
                item.widget().deleteLater()

        entries: list[tuple[str, str, str]] = [("__mac__", "This MacBook", "computer")]
        for dev in self._bt_devices:
            entries.append((self._device_key(dev), self._format_bt_button_label(dev), dev.icon_kind))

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
        self._render_hero()
        self.refresh_inline_history()

    def _select_range(self, key: str) -> None:
        self._selected_range = key
        self.refresh_inline_history()

    def refresh_inline_history(self) -> None:
        if self._repo is None:
            return
        start_ts, end_ts = range_key_to_bounds(self._selected_range)
        window_bounds = (
            (start_ts, end_ts)
            if (start_ts is not None and end_ts is not None and self._selected_range != "all")
            else None
        )

        if self._selected_device_key != "__mac__":
            dev = next((d for d in self._bt_devices if d.device_key == self._selected_device_key), None)
            dev_name = dev.name if dev is not None else "Bluetooth Device"
            readings = self._repo.get_bluetooth_readings(
                self._selected_device_key,
                start_time=start_ts,
                end_time=end_ts,
            )
            total_count = self._repo.get_bluetooth_reading_count(self._selected_device_key)
            state_tag = "Connected" if (dev is not None and dev.connected) else "Disconnected History"
            self._chart_title.setText(f"{dev_name} · {state_tag}")
            if total_count == 0:
                self._inline_chart.set_empty_content(
                    f"No Battery History Yet for {dev_name}",
                    "7 percent automatically saves real battery percentages reported by macOS whenever this device is connected.",
                )
            else:
                self._inline_chart.set_empty_content(
                    f"No Readings in Selected Range for {dev_name}",
                    "Try selecting a wider time range such as 7D, 30D, or All to view earlier saved history.",
                )
            self._inline_chart.set_readings(readings, window_bounds=window_bounds)
            return

        readings = self._repo.get_readings(start_time=start_ts, end_time=end_ts)
        total_count = self._repo.get_reading_count()
        self._chart_title.setText("This MacBook · Battery History")
        if total_count == 0:
            self._inline_chart.set_empty_content(
                "No Battery History Recorded Yet",
                "7 percent automatically records real computer battery readings to SQLite. Keep it running to build your timeline.",
            )
        else:
            self._inline_chart.set_empty_content(
                "No Readings in Selected Range",
                "Try expanding the range (for example, 7D, 30D, or All).",
            )
        self._inline_chart.set_readings(readings, window_bounds=window_bounds)

    def _render_hero(self) -> None:
        if self._selected_device_key != "__mac__":
            dev = next((d for d in self._bt_devices if d.device_key == self._selected_device_key), None)
            if dev is not None:
                primary = dev.primary_percent
                pct: Optional[float] = float(primary) if primary is not None else None
                status = (
                    BatteryStatus.FULL
                    if (pct is not None and pct >= 99.5 and dev.connected)
                    else BatteryStatus.DISCHARGING
                    if pct is not None
                    else BatteryStatus.UNKNOWN
                )
                self._circular_gauge.update_state(pct, status, icon_kind=dev.icon_kind, connected=dev.connected)
                self._gauge.update_state(pct, status)
                self._progress_bar.update_state(pct, status)

                if dev.connected:
                    self._status_label.setText(f"{dev.name} · Connected via Bluetooth")
                    self._status_label.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {self._palette.accent};")
                else:
                    self._status_label.setText(f"{dev.name} · Disconnected (Saved History)")
                    self._status_label.setStyleSheet(
                        f"font-size: 14px; font-weight: 600; color: {self._palette.text_secondary};"
                    )

                if pct is not None:
                    self._percent_label.setText(f"{pct:.0f}%")
                else:
                    self._percent_label.setText("BT")

                detail_parts = []
                if dev.category:
                    detail_parts.append(dev.category)
                if dev.left_percent is not None:
                    detail_parts.append(f"Left {dev.left_percent}%")
                if dev.right_percent is not None:
                    detail_parts.append(f"Right {dev.right_percent}%")
                if dev.case_percent is not None:
                    detail_parts.append(f"Case {dev.case_percent}%")
                if dev.address:
                    detail_parts.append(dev.address)
                self._plug_label.setText(
                    " · ".join(detail_parts)
                    if detail_parts
                    else ("Connected Bluetooth device" if dev.connected else "Saved Bluetooth device")
                )

                if dev.last_seen is not None:
                    seen_str = datetime.fromtimestamp(dev.last_seen).strftime("%b %d, %H:%M")
                    self._updated_label.setText(
                        f"Last seen {seen_str} · {dev.source}" if not dev.connected else f"Updated {seen_str} · {dev.source}"
                    )
                else:
                    self._updated_label.setText(f"Source: {dev.source}")

                if not dev.connected and pct is not None:
                    self._notice_label.setText(
                        f"Showing the last saved battery level ({pct:.0f}%) and recorded history while {dev.name} is disconnected."
                    )
                    self._notice_label.setVisible(True)
                elif pct is None:
                    self._notice_label.setText(
                        f"{dev.name} is connected, but macOS did not report a battery percentage via "
                        "IOKit Accessories, system_profiler, ioreg, or pmset. Check macOS System Settings → Bluetooth "
                        "or the Batteries widget to verify."
                    )
                    self._notice_label.setVisible(True)
                else:
                    self._notice_label.setVisible(False)
                return

        if self._last_reading is None:
            self._circular_gauge.update_state(None, BatteryStatus.UNKNOWN, icon_kind="computer", connected=True)
            return

        reading = self._last_reading
        self._circular_gauge.update_state(
            reading.percentage,
            reading.status,
            icon_kind="computer",
            connected=True,
        )
        self._gauge.update_state(reading.percentage, reading.status)
        self._progress_bar.update_state(reading.percentage, reading.status)

        ts_str = datetime.fromtimestamp(reading.timestamp).strftime("%H:%M:%S")
        self._updated_label.setText(f"Updated {ts_str} · {reading.source}")

        if not reading.has_battery:
            self._percent_label.setText("AC")
            self._status_label.setText("No Battery Detected")
            self._status_label.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {self._palette.text_secondary};")
            self._plug_label.setText("Desktop computer or no internal battery exposed by OS")
            self._notice_label.setText(
                "No internal computer battery was detected on this machine. 7 percent is designed exclusively "
                "for computers and will automatically start recording if a battery becomes available."
            )
            self._notice_label.setVisible(True)
        else:
            pct = float(reading.percentage)
            self._percent_label.setText(f"{pct:.0f}%")
            self._status_label.setText(reading.status.display_label)
            color = (
                self._palette.success
                if reading.status in (BatteryStatus.CHARGING, BatteryStatus.FULL)
                else self._palette.warning
                if reading.status == BatteryStatus.DISCHARGING and pct <= 20
                else self._palette.danger
                if pct <= 10
                else self._palette.accent
            )
            self._status_label.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {color};")
            if reading.plugged_in is True:
                plug_text = "Power adapter plugged in"
            elif reading.plugged_in is False:
                plug_text = "Running on battery power"
            else:
                plug_text = "Power adapter status unavailable"
            self._plug_label.setText(plug_text)
            self._notice_label.setVisible(False)

    def update_reading(self, reading: BatteryReading) -> None:
        self._last_reading = reading
        if not reading.has_battery:
            self._card_current.set_value("No Battery", "Not present")
        else:
            self._card_current.set_value(f"{float(reading.percentage):.1f}%", reading.status.display_label)
        self._render_hero()

        # Update hardware info strictly when OS provides real values
        self._hw_remaining.set_value(
            format_duration(reading.remaining_seconds) if reading.remaining_seconds is not None else "Unavailable",
            "Time to full" if reading.status == BatteryStatus.CHARGING else "Time remaining" if reading.status == BatteryStatus.DISCHARGING else "Not applicable on AC",
        )
        self._hw_health.set_value(
            f"{reading.health_percent:.1f}%" if reading.health_percent is not None else "Unavailable",
            "Full charge vs design capacity" if reading.health_percent is not None else "Not exposed by OS",
        )
        self._hw_power.set_value(
            f"{reading.power_watts:.1f} W" if reading.power_watts is not None else "Unavailable",
            "Actual electrical measurement" if reading.power_watts is not None else "Not exposed by OS",
        )
        self._hw_design.set_value(
            f"{reading.design_capacity_mwh:,} mWh" if reading.design_capacity_mwh is not None else "Unavailable",
            "Factory rating" if reading.design_capacity_mwh is not None else "Not exposed by OS",
        )
        self._hw_full.set_value(
            f"{reading.full_charge_capacity_mwh:,} mWh" if reading.full_charge_capacity_mwh is not None else "Unavailable",
            "Measured maximum" if reading.full_charge_capacity_mwh is not None else "Not exposed by OS",
        )
        self._hw_cycles.set_value(
            f"{reading.cycle_count:,}" if reading.cycle_count is not None else "Unavailable",
            "Reported cycles" if reading.cycle_count is not None else "Not exposed by OS",
        )
        self._hw_temp.set_value(
            f"{reading.temperature_c:.1f} °C" if reading.temperature_c is not None else "Unavailable",
            "Battery sensor" if reading.temperature_c is not None else "Not exposed by OS",
        )
        self._hw_tech.set_value(
            reading.chemistry if reading.chemistry else "Unavailable",
            "Reported cell chemistry" if reading.chemistry else "Not exposed by OS",
        )
        self._hw_voltage.set_value(
            f"{reading.voltage_volts:.2f} V" if reading.voltage_volts is not None else "Unavailable",
            "Live voltage" if reading.voltage_volts is not None else "Not exposed by OS",
        )

    def update_quick_stats(self, stats: QuickStats) -> None:
        if stats.reading_count == 0:
            self._card_high.set_value("—", "No history yet")
            self._card_low.set_value("—", "No history yet")
            self._card_avg.set_value("—", "No history yet")
            self._card_chg_dur.set_value("0s", "No sessions yet")
            self._card_dis_dur.set_value("0s", "No sessions yet")
            return

        sub = f"From {stats.reading_count:,} reading{'s' if stats.reading_count != 1 else ''}"
        self._card_high.set_value(f"{stats.highest_percent:.1f}%" if stats.highest_percent is not None else "—", sub)
        self._card_low.set_value(f"{stats.lowest_percent:.1f}%" if stats.lowest_percent is not None else "—", sub)
        self._card_avg.set_value(f"{stats.average_percent:.1f}%" if stats.average_percent is not None else "—", sub)
        self._card_chg_dur.set_value(format_duration(stats.total_charging_seconds), "Total recorded charging")
        self._card_dis_dur.set_value(format_duration(stats.total_discharging_seconds), "Total recorded discharging")

    def update_bluetooth_devices(self, devices: list[BluetoothBatteryDevice]) -> None:
        """Render connected and saved disconnected Bluetooth devices strictly from real OS-reported data."""
        snap = tuple(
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
        changed = snap != self._last_bt_snapshot
        self._last_bt_snapshot = snap
        self._bt_devices = list(devices)
        if not changed:
            return
        self._rebuild_device_switcher()
        self._render_hero()
        if self._selected_device_key != "__mac__":
            self.refresh_inline_history()

        for card in self._bt_cards:
            self._bt_grid.removeWidget(card)
            card.deleteLater()
        self._bt_cards.clear()

        if not devices:
            self._bt_empty.setText(
                "No Bluetooth devices detected yet. Connect an accessory and 7 percent will show it automatically."
            )
            self._bt_empty.setVisible(True)
            return

        self._bt_empty.setVisible(False)
        for idx, dev in enumerate(devices):
            if dev.battery_percent is not None:
                value_str = f"{dev.battery_percent}%"
            elif dev.left_percent is not None or dev.right_percent is not None:
                parts = []
                if dev.left_percent is not None:
                    parts.append(f"L {dev.left_percent}%")
                if dev.right_percent is not None:
                    parts.append(f"R {dev.right_percent}%")
                value_str = " · ".join(parts)
            elif dev.case_percent is not None:
                value_str = f"Case {dev.case_percent}%"
            else:
                value_str = "Unavailable"

            sub_parts = ["Connected" if dev.connected else "Disconnected"]
            if dev.category:
                sub_parts.append(dev.category)
            if dev.case_percent is not None and (dev.left_percent is not None or dev.right_percent is not None):
                sub_parts.append(f"Case {dev.case_percent}%")
            if dev.left_percent is not None and dev.battery_percent is not None:
                sub_parts.append(f"L {dev.left_percent}%")
            if dev.right_percent is not None and dev.battery_percent is not None:
                sub_parts.append(f"R {dev.right_percent}%")
            if dev.last_seen is not None and not dev.connected:
                sub_parts.append(datetime.fromtimestamp(dev.last_seen).strftime("Last %b %d %H:%M"))

            card = StatCard(dev.name, value_str, " · ".join(sub_parts))
            self._bt_grid.addWidget(card, idx // 3, idx % 3)
            self._bt_cards.append(card)

    def show_error(self, message: str) -> None:
        self._notice_label.setText(message)
        self._notice_label.setVisible(True)
