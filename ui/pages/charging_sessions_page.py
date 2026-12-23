"""Charging Sessions page with table history, speed vs wattage distinction, and session graph inspector."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from analytics.engine import format_duration
from database.repository import BatteryRepository
from models.battery import BatterySession
from ui.styles.theme import ThemePalette
from ui.widgets.battery_chart import BatteryChartWidget
from ui.widgets.empty_state import EmptyStateWidget
from ui.widgets.stat_card import StatCard


class ChargingSessionsPage(QWidget):
    """Displays recorded charging sessions and opens individual session graphs."""

    def __init__(
        self,
        repository: BatteryRepository,
        palette: ThemePalette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repo = repository
        self._palette = palette
        self._sessions: list[BatterySession] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Charging Sessions")
        title.setObjectName("PageTitle")
        sub = QLabel(
            "Charging speed (%/hr) is calculated from actual recorded percentage changes; "
            "electrical power (W) is displayed separately only when exposed by the OS."
        )
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(sub)
        header.addLayout(title_col)
        header.addStretch()
        layout.addLayout(header)

        grid = QGridLayout()
        grid.setSpacing(12)
        self._card_count = StatCard("Total Sessions", "0")
        self._card_duration = StatCard("Total Charge Time", "0s")
        self._card_rate = StatCard("Avg. Est. Speed", "—", "Actual % gained / hour")
        self._card_watts = StatCard("Avg. OS Power", "Unavailable", "Electrical sensor only")
        grid.addWidget(self._card_count, 0, 0)
        grid.addWidget(self._card_duration, 0, 1)
        grid.addWidget(self._card_rate, 0, 2)
        grid.addWidget(self._card_watts, 0, 3)
        layout.addLayout(grid)

        self._empty = EmptyStateWidget(
            "No Charging Sessions Recorded Yet",
            "Connect your charger while 7 percent is running to automatically record start/end time, duration, percentage gained, and actual charging speed.",
        )
        layout.addWidget(self._empty)

        self._table = QTableWidget(0, 7)
        self._table.setHorizontalHeaderLabels(
            ["Start Time", "End Time", "Start %", "End %", "Duration", "Gained", "Est. Speed (%/hr)"]
        )
        self._table.setAlternatingRowColors(True)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._table.itemSelectionChanged.connect(self._on_selection_changed)
        self._table.setMinimumHeight(180)
        layout.addWidget(self._table)

        # Inspector card for selected session graph
        inspector = QFrame()
        inspector.setObjectName("Card")
        insp_layout = QVBoxLayout(inspector)
        insp_layout.setContentsMargins(16, 14, 16, 14)
        insp_layout.setSpacing(8)
        self._insp_title = QLabel("Session Graph Inspector")
        self._insp_title.setObjectName("SectionTitle")
        insp_layout.addWidget(self._insp_title)

        self._chart = BatteryChartWidget(
            palette,
            empty_title="Select a Charging Session",
            empty_description="Click any session row above to inspect its recorded battery curve.",
            show_toolbar=False,
            min_height=220,
        )
        insp_layout.addWidget(self._chart)
        layout.addWidget(inspector, stretch=1)

        self.refresh()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._chart.apply_palette(palette)

    def refresh(self) -> None:
        self._sessions = self._repo.get_sessions("charging", limit=300)
        count = len(self._sessions)
        total_dur = sum(s.duration_seconds for s in self._sessions)
        rates = [s.rate_percent_per_hour for s in self._sessions if s.rate_percent_per_hour is not None and s.rate_percent_per_hour > 0]
        watts = [s.avg_power_watts for s in self._sessions if s.avg_power_watts is not None]

        self._card_count.set_value(f"{count:,}")
        self._card_duration.set_value(format_duration(total_dur))
        self._card_rate.set_value(f"{sum(rates) / len(rates):.1f} %/hr" if rates else "—")
        self._card_watts.set_value(f"{sum(watts) / len(watts):.1f} W" if watts else "Unavailable")

        has_rows = count > 0
        self._empty.setVisible(not has_rows)
        self._table.setVisible(has_rows)
        self._table.setRowCount(count)

        for row_idx, s in enumerate(self._sessions):
            start_txt = datetime.fromtimestamp(s.start_time).strftime("%Y-%m-%d %H:%M")
            end_txt = "Active" if s.is_active else (
                datetime.fromtimestamp(s.end_time).strftime("%Y-%m-%d %H:%M") if s.end_time else "—"
            )
            vals = [
                start_txt,
                end_txt,
                f"{s.start_percent:.1f}%",
                f"{s.end_percent:.1f}%" if s.end_percent is not None else "—",
                format_duration(s.duration_seconds),
                f"+{s.percent_delta:.1f}%",
                f"{s.rate_percent_per_hour:.1f} %/hr" if s.rate_percent_per_hour is not None else "—",
            ]
            for col_idx, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                if col_idx >= 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self._table.setItem(row_idx, col_idx, item)

        if has_rows:
            self._table.selectRow(0)
        else:
            self._insp_title.setText("Session Graph Inspector")
            self._chart.set_readings([])

    def _on_selection_changed(self) -> None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return
        idx = rows[0].row()
        if idx < 0 or idx >= len(self._sessions):
            return
        s = self._sessions[idx]
        start_txt = datetime.fromtimestamp(s.start_time).strftime("%Y-%m-%d %H:%M")
        power_note = f" · Avg OS Power: {s.avg_power_watts:.1f} W" if s.avg_power_watts is not None else ""
        self._insp_title.setText(
            f"Session starting {start_txt} (+{s.percent_delta:.1f}% over {format_duration(s.duration_seconds)}{power_note})"
        )
        end_bound = (s.end_time + 60) if s.end_time is not None else None
        readings = self._repo.get_readings(start_time=s.start_time - 30, end_time=end_bound)
        self._chart.set_readings(readings)
