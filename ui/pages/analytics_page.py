"""Analytics page showing daily trends, charging/discharging averages, and period comparisons."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from analytics.engine import PeriodComparison, compute_analytics, format_duration
from database.repository import BatteryRepository
from ui.styles.theme import ThemePalette
from ui.widgets.bar_chart import SimpleBarChartWidget
from ui.widgets.empty_state import EmptyStateWidget
from ui.widgets.stat_card import StatCard


class AnalyticsPage(QWidget):
    """Displays real battery analytics strictly computed from stored SQLite records."""

    def __init__(
        self,
        repository: BatteryRepository,
        palette: ThemePalette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repo = repository
        self._palette = palette

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 24, 28, 28)
        layout.setSpacing(18)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Analytics")
        title.setObjectName("PageTitle")
        sub = QLabel("Daily averages, speed metrics, and weekly/monthly comparisons based purely on recorded data")
        sub.setObjectName("PageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(sub)
        header.addLayout(title_col)
        header.addStretch()
        layout.addLayout(header)

        self._empty = EmptyStateWidget(
            "Not Enough Data for Analytics Yet",
            "Analytics charts and weekly/monthly comparisons populate automatically once 7 percent collects real readings over time.",
        )
        layout.addWidget(self._empty)

        self._body = QWidget()
        body_layout = QVBoxLayout(self._body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(18)

        # Rate KPIs
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(12)
        self._kpi_chg_rate = StatCard("Avg. Charging Speed", "—", "Actual % gained / hour")
        self._kpi_dis_rate = StatCard("Avg. Discharge Speed", "—", "Actual % lost / hour")
        self._kpi_chg_watts = StatCard("Avg. Charge Power", "Unavailable", "OS electrical reading")
        self._kpi_dis_watts = StatCard("Avg. Discharge Power", "Unavailable", "OS electrical reading")
        kpi_grid.addWidget(self._kpi_chg_rate, 0, 0)
        kpi_grid.addWidget(self._kpi_dis_rate, 0, 1)
        kpi_grid.addWidget(self._kpi_chg_watts, 0, 2)
        kpi_grid.addWidget(self._kpi_dis_watts, 0, 3)
        body_layout.addLayout(kpi_grid)

        # Daily average battery level chart
        avg_card = QFrame()
        avg_card.setObjectName("Card")
        avg_layout = QVBoxLayout(avg_card)
        avg_layout.setContentsMargins(16, 14, 16, 14)
        avg_title = QLabel("Average Daily Battery Level (%)")
        avg_title.setObjectName("SectionTitle")
        avg_layout.addWidget(avg_title)
        self._daily_avg_chart = SimpleBarChartWidget(palette, y_label="%", y_max=100.0)
        avg_layout.addWidget(self._daily_avg_chart)
        body_layout.addWidget(avg_card)

        # Daily charging vs discharging time charts
        time_row = QHBoxLayout()
        time_row.setSpacing(14)

        chg_card = QFrame()
        chg_card.setObjectName("Card")
        chg_layout = QVBoxLayout(chg_card)
        chg_layout.setContentsMargins(16, 14, 16, 14)
        chg_title = QLabel("Charging Time per Day (minutes)")
        chg_title.setObjectName("SectionTitle")
        chg_layout.addWidget(chg_title)
        self._daily_chg_chart = SimpleBarChartWidget(palette, y_label="min")
        chg_layout.addWidget(self._daily_chg_chart)
        time_row.addWidget(chg_card)

        dis_card = QFrame()
        dis_card.setObjectName("Card")
        dis_layout = QVBoxLayout(dis_card)
        dis_layout.setContentsMargins(16, 14, 16, 14)
        dis_title = QLabel("Discharging Time per Day (minutes)")
        dis_title.setObjectName("SectionTitle")
        dis_layout.addWidget(dis_title)
        self._daily_dis_chart = SimpleBarChartWidget(palette, y_label="min")
        dis_layout.addWidget(self._daily_dis_chart)
        time_row.addWidget(dis_card)
        body_layout.addLayout(time_row)

        # Weekly & monthly comparison cards
        comp_row = QHBoxLayout()
        comp_row.setSpacing(14)
        self._weekly_card = self._build_comparison_card("Weekly Comparison")
        self._monthly_card = self._build_comparison_card("Monthly Comparison")
        comp_row.addWidget(self._weekly_card["frame"])
        comp_row.addWidget(self._monthly_card["frame"])
        body_layout.addLayout(comp_row)

        layout.addWidget(self._body)
        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        self.refresh()

    def _build_comparison_card(self, heading: str) -> dict[str, object]:
        frame = QFrame()
        frame.setObjectName("Card")
        col = QVBoxLayout(frame)
        col.setContentsMargins(18, 16, 18, 16)
        col.setSpacing(6)
        title = QLabel(heading)
        title.setObjectName("SectionTitle")
        subtitle = QLabel("")
        subtitle.setObjectName("MutedLabel")
        avg_lbl = QLabel("—")
        avg_lbl.setObjectName("SecondaryLabel")
        chg_lbl = QLabel("—")
        chg_lbl.setObjectName("SecondaryLabel")
        dis_lbl = QLabel("—")
        dis_lbl.setObjectName("SecondaryLabel")
        col.addWidget(title)
        col.addWidget(subtitle)
        col.addSpacing(4)
        col.addWidget(avg_lbl)
        col.addWidget(chg_lbl)
        col.addWidget(dis_lbl)
        return {
            "frame": frame,
            "subtitle": subtitle,
            "avg": avg_lbl,
            "chg": chg_lbl,
            "dis": dis_lbl,
        }

    def _fill_comparison(self, card: dict[str, object], comp: PeriodComparison) -> None:
        card["subtitle"].setText(comp.label)  # type: ignore[union-attr]
        cur_avg = f"{comp.current_avg_percent:.1f}%" if comp.current_avg_percent is not None else "—"
        prev_avg = f"{comp.previous_avg_percent:.1f}%" if comp.previous_avg_percent is not None else "No prior data"
        card["avg"].setText(f"Average Level: {cur_avg}  (prior: {prev_avg})")  # type: ignore[union-attr]
        card["chg"].setText(
            f"Charging Time: {format_duration(comp.current_charging_seconds)}  "
            f"(prior: {format_duration(comp.previous_charging_seconds)})"
        )  # type: ignore[union-attr]
        card["dis"].setText(
            f"Discharging Time: {format_duration(comp.current_discharging_seconds)}  "
            f"(prior: {format_duration(comp.previous_discharging_seconds)})"
        )  # type: ignore[union-attr]

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._daily_avg_chart.apply_palette(palette)
        self._daily_chg_chart.apply_palette(palette)
        self._daily_dis_chart.apply_palette(palette)
        self.refresh()

    def refresh(self) -> None:
        readings = self._repo.get_readings()
        charging = self._repo.get_sessions("charging", limit=2000)
        discharging = self._repo.get_sessions("discharging", limit=2000)
        summary = compute_analytics(readings, charging, discharging)

        self._empty.setVisible(not summary.has_data)
        self._body.setVisible(summary.has_data)
        if not summary.has_data:
            return

        self._kpi_chg_rate.set_value(
            f"{summary.avg_charging_rate_pct_per_hr:.1f} %/hr" if summary.avg_charging_rate_pct_per_hr is not None else "—"
        )
        self._kpi_dis_rate.set_value(
            f"{summary.avg_discharging_rate_pct_per_hr:.1f} %/hr" if summary.avg_discharging_rate_pct_per_hr is not None else "—"
        )
        self._kpi_chg_watts.set_value(
            f"{summary.avg_charging_power_watts:.1f} W" if summary.avg_charging_power_watts is not None else "Unavailable"
        )
        self._kpi_dis_watts.set_value(
            f"{summary.avg_discharging_power_watts:.1f} W" if summary.avg_discharging_power_watts is not None else "Unavailable"
        )

        recent = summary.daily_points[-30:]
        labels = [d.date_label for d in recent]
        self._daily_avg_chart.set_data(labels, [d.average_percent for d in recent], color=self._palette.accent)
        self._daily_chg_chart.set_data(
            labels, [round(d.charging_seconds / 60.0, 1) for d in recent], color=self._palette.success
        )
        self._daily_dis_chart.set_data(
            labels, [round(d.discharging_seconds / 60.0, 1) for d in recent], color=self._palette.warning
        )

        self._fill_comparison(self._weekly_card, summary.weekly_comparison)
        self._fill_comparison(self._monthly_card, summary.monthly_comparison)
