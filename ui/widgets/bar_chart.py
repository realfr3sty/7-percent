"""Clean PyQtGraph bar chart widget for daily battery analytics."""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ui.styles.theme import ThemePalette, parse_qcolor
from ui.widgets.empty_state import EmptyStateWidget


class SimpleBarChartWidget(QWidget):
    """Displays daily averages or hours with clean themed bars and axis labels."""

    def __init__(
        self,
        palette: ThemePalette,
        y_label: str = "Value",
        y_max: float | None = None,
        empty_title: str = "No Data Yet",
        empty_desc: str = "Recorded daily metrics will appear here automatically.",
        min_height: int = 230,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._y_label = y_label
        self._y_max = y_max
        self._labels: list[str] = []
        self._values: list[float] = []
        self._bar_color: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._empty = EmptyStateWidget(empty_title, empty_desc)
        self._empty.setMinimumHeight(min_height)
        layout.addWidget(self._empty)

        self._plot = pg.PlotWidget()
        self._plot.setMinimumHeight(min_height)
        self._plot.setMenuEnabled(False)
        self._plot.setMouseEnabled(x=False, y=False)
        self._plot.setLabel("left", y_label)
        self._plot.setVisible(False)
        layout.addWidget(self._plot)
        self._apply_theme()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._apply_theme()
        self._render()

    def _apply_theme(self) -> None:
        p = self._palette
        self._plot.setBackground(parse_qcolor(p.bg_surface))
        pen = pg.mkPen(parse_qcolor(p.border_strong), width=1)
        tick = parse_qcolor(p.text_secondary)
        for name in ("bottom", "left"):
            axis = self._plot.getAxis(name)
            axis.setPen(pen)
            axis.setTextPen(tick)
            axis.setTickFont(QFont("SF Pro Text", 9))
        self._plot.showGrid(x=False, y=True, alpha=0.3)

    def set_data(self, labels: list[str], values: list[float], color: str | None = None) -> None:
        self._labels = labels
        self._values = values
        self._bar_color = color
        self._render()

    def _render(self) -> None:
        self._plot.clear()
        if not self._values:
            self._plot.setVisible(False)
            self._empty.setVisible(True)
            return

        self._empty.setVisible(False)
        self._plot.setVisible(True)
        color = parse_qcolor(self._bar_color or self._palette.accent)
        xs = list(range(len(self._values)))
        bars = pg.BarGraphItem(
            x=xs,
            height=self._values,
            width=0.58,
            brush=pg.mkBrush(color),
            pen=pg.mkPen(None),
        )
        self._plot.addItem(bars)

        ticks = [[(i, lbl[-5:] if len(lbl) >= 10 else lbl) for i, lbl in enumerate(self._labels)]]
        self._plot.getAxis("bottom").setTicks(ticks)
        ymax = self._y_max if self._y_max is not None else max(max(self._values) * 1.2, 1.0)
        self._plot.setYRange(0, ymax, padding=0.02)
        self._plot.setXRange(-0.6, max(0.6, len(self._values) - 0.4), padding=0.02)
