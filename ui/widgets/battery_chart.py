"""Interactive PyQtGraph battery history chart with hover tooltip, zoom/pan, and session bands."""

from __future__ import annotations

import bisect
from datetime import datetime
from typing import Optional

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from models.battery import BatteryReading, BatteryStatus
from ui.styles.theme import ThemePalette, parse_qcolor
from ui.widgets.empty_state import EmptyStateWidget


def _smooth_series(xs: list[float], ys: list[float], subdivisions: int = 4) -> tuple[list[float], list[float]]:
    """Pure-Python Catmull-Rom-style clamped interpolation between recorded readings."""
    n = len(xs)
    if n < 3:
        return xs, ys
    out_x: list[float] = []
    out_y: list[float] = []
    for i in range(n - 1):
        x0, y0 = xs[max(0, i - 1)], ys[max(0, i - 1)]
        x1, y1 = xs[i], ys[i]
        x2, y2 = xs[i + 1], ys[i + 1]
        x3, y3 = xs[min(n - 1, i + 2)], ys[min(n - 1, i + 2)]
        dx = x2 - x1
        if dx <= 0:
            continue
        # Only smooth closely spaced segments so sleep gaps stay visually honest
        if dx > 1800:
            out_x.append(x1)
            out_y.append(y1)
            continue
        m1 = (y2 - y0) / 2.0
        m2 = (y3 - y1) / 2.0
        for step in range(subdivisions):
            t = step / float(subdivisions)
            t2 = t * t
            t3 = t2 * t
            h00 = 2 * t3 - 3 * t2 + 1
            h10 = t3 - 2 * t2 + t
            h01 = -2 * t3 + 3 * t2
            h11 = t3 - t2
            yv = h00 * y1 + h10 * m1 + h01 * y2 + h11 * m2
            out_x.append(x1 + dx * t)
            out_y.append(max(0.0, min(100.0, yv)))
    out_x.append(xs[-1])
    out_y.append(ys[-1])
    return out_x, out_y


class BatteryChartWidget(QWidget):
    """Interactive line graph for battery percentage (0-100%) over local time."""

    def __init__(
        self,
        palette: ThemePalette,
        empty_title: str = "No Battery History Recorded Yet",
        empty_description: str = (
            "7 percent automatically records real battery readings to your local SQLite database. "
            "Keep 7 percent running and your graph will populate automatically."
        ),
        show_toolbar: bool = True,
        min_height: int = 340,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._readings: list[BatteryReading] = []
        self._timestamps: list[float] = []
        self._window_bounds: Optional[tuple[float, float]] = None
        self._show_shading = True
        self._smooth = False
        self._show_grid = True
        self._show_points = False
        self._last_render_sig: Optional[tuple] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        if show_toolbar:
            toolbar = QHBoxLayout()
            self._legend_label = QLabel(
                "Scroll to zoom · Drag to pan · Green band: Charging · Amber band: Discharging"
            )
            self._legend_label.setObjectName("MutedLabel")
            toolbar.addWidget(self._legend_label)
            toolbar.addStretch()
            self._reset_btn = QPushButton("Reset Zoom")
            self._reset_btn.setObjectName("SecondaryButton")
            self._reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._reset_btn.clicked.connect(self.reset_zoom)
            toolbar.addWidget(self._reset_btn)
            layout.addLayout(toolbar)
        else:
            self._legend_label = None
            self._reset_btn = None

        self._empty_state = EmptyStateWidget(empty_title, empty_description)
        self._empty_state.setMinimumHeight(min_height)
        layout.addWidget(self._empty_state)

        date_axis = pg.DateAxisItem(orientation="bottom")
        self._plot = pg.PlotWidget(axisItems={"bottom": date_axis})
        self._plot.setMinimumHeight(min_height)
        self._plot.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._plot.setMenuEnabled(False)
        self._plot.setMouseEnabled(x=True, y=False)
        self._plot.setClipToView(True)
        self._plot.setLabel("left", "Battery", units="%")
        self._plot.setYRange(0, 100, padding=0.04)
        self._plot.setLimits(yMin=-2, yMax=104)
        self._plot.getViewBox().setDefaultPadding(0.03)
        self._plot.setVisible(False)
        layout.addWidget(self._plot)

        self._vline = pg.InfiniteLine(angle=90, movable=False)
        self._hline = pg.InfiniteLine(angle=0, movable=False)
        self._hover_dot = pg.ScatterPlotItem(size=10)
        self._tooltip = pg.TextItem(anchor=(0, 1))
        self._tooltip.setZValue(100)
        self._vline.setZValue(90)
        self._hline.setZValue(90)
        self._hover_dot.setZValue(95)

        self._regions: list[pg.LinearRegionItem] = []
        self._curve: Optional[pg.PlotDataItem] = None
        self._points_item: Optional[pg.ScatterPlotItem] = None
        self._current_dot: Optional[pg.ScatterPlotItem] = None

        self._proxy = pg.SignalProxy(
            self._plot.scene().sigMouseMoved,
            rateLimit=45,
            slot=self._on_mouse_moved,
        )
        self._apply_chart_theme()

    def set_preferences(
        self,
        show_shading: bool = True,
        smooth: bool = False,
        show_grid: bool = True,
        show_points: bool = False,
    ) -> None:
        self._show_shading = show_shading
        self._smooth = smooth
        self._show_grid = show_grid
        self._show_points = show_points
        self._last_render_sig = None
        self._render()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._apply_chart_theme()
        self._last_render_sig = None
        self._render()

    def _apply_chart_theme(self) -> None:
        p = self._palette
        self._plot.setBackground(parse_qcolor(p.bg_surface))
        axis_pen = pg.mkPen(parse_qcolor(p.border_strong), width=1)
        tick_color = parse_qcolor(p.text_secondary)
        for name in ("bottom", "left"):
            axis = self._plot.getAxis(name)
            axis.setPen(axis_pen)
            axis.setTextPen(tick_color)
            axis.setTickFont(QFont("SF Pro Text", 10))
        self._plot.showGrid(x=self._show_grid, y=self._show_grid, alpha=0.35)
        self._vline.setPen(pg.mkPen(parse_qcolor(p.text_muted), width=1, style=Qt.PenStyle.DashLine))
        self._hline.setPen(pg.mkPen(parse_qcolor(p.text_muted), width=1, style=Qt.PenStyle.DashLine))
        self._tooltip.setColor(parse_qcolor(p.text_primary))

    def set_readings(
        self,
        readings: list[BatteryReading],
        window_bounds: Optional[tuple[float, float]] = None,
    ) -> None:
        filtered = [r for r in readings if r.percentage is not None]
        if filtered:
            sig: tuple = (
                len(filtered),
                round(filtered[0].timestamp, 1),
                round(filtered[-1].timestamp, 1),
                round(float(filtered[-1].percentage), 2),
                filtered[-1].status,
                (round(window_bounds[0], 0), round(window_bounds[1], 0)) if window_bounds else None,
            )
        else:
            sig = (0, (round(window_bounds[0], 0), round(window_bounds[1], 0)) if window_bounds else None)

        if sig == self._last_render_sig:
            return
        self._last_render_sig = sig
        self._readings = filtered
        self._timestamps = [r.timestamp for r in self._readings]
        self._window_bounds = window_bounds
        self._render()

    def set_empty_content(self, title: str, description: str) -> None:
        self._empty_state.set_content(title, description)

    def _init_overlay_items(self) -> None:
        p = self._palette
        self._vline = pg.InfiniteLine(angle=90, movable=False)
        self._hline = pg.InfiniteLine(angle=0, movable=False)
        self._hover_dot = pg.ScatterPlotItem(size=10)
        self._tooltip = pg.TextItem(anchor=(0, 1))
        self._vline.setPen(pg.mkPen(parse_qcolor(p.text_muted), width=1, style=Qt.PenStyle.DashLine))
        self._hline.setPen(pg.mkPen(parse_qcolor(p.text_muted), width=1, style=Qt.PenStyle.DashLine))
        self._tooltip.setColor(parse_qcolor(p.text_primary))
        self._vline.setZValue(90)
        self._hline.setZValue(90)
        self._hover_dot.setZValue(95)
        self._tooltip.setZValue(100)
        self._vline.hide()
        self._hline.hide()
        self._hover_dot.hide()
        self._tooltip.hide()
        self._plot.addItem(self._vline, ignoreBounds=True)
        self._plot.addItem(self._hline, ignoreBounds=True)
        self._plot.addItem(self._hover_dot, ignoreBounds=True)
        self._plot.addItem(self._tooltip, ignoreBounds=True)

    def reset_zoom(self) -> None:
        if self._window_bounds is not None:
            min_x, max_x = self._window_bounds
            if max_x <= min_x:
                min_x -= 30
                max_x += 30
            self._plot.setXRange(min_x, max_x, padding=0.02)
            self._plot.setYRange(0, 100, padding=0.04)
            return
        if not self._timestamps:
            return
        min_x, max_x = self._timestamps[0], self._timestamps[-1]
        if abs(max_x - min_x) < 60:
            min_x -= 30
            max_x += 30
        self._plot.setXRange(min_x, max_x, padding=0.04)
        self._plot.setYRange(0, 100, padding=0.04)

    def _render(self) -> None:
        self._plot.clear()
        self._regions.clear()
        self._plot.showGrid(x=self._show_grid, y=self._show_grid, alpha=0.35)

        if not self._readings:
            self._plot.setVisible(False)
            self._empty_state.setVisible(True)
            if self._reset_btn is not None:
                self._reset_btn.setEnabled(False)
            return

        self._empty_state.setVisible(False)
        self._plot.setVisible(True)
        if self._reset_btn is not None:
            self._reset_btn.setEnabled(True)

        p = self._palette

        # Session shading bands (charging / discharging)
        if self._show_shading and len(self._readings) >= 2:
            seg_start = 0
            for i in range(1, len(self._readings) + 1):
                end_of_run = (
                    i == len(self._readings)
                    or self._readings[i].status != self._readings[seg_start].status
                    or (self._readings[i].timestamp - self._readings[i - 1].timestamp) > 1800
                )
                if end_of_run:
                    st = self._readings[seg_start].status
                    if st in (BatteryStatus.CHARGING, BatteryStatus.DISCHARGING):
                        t0 = self._readings[seg_start].timestamp
                        t1 = self._readings[i - 1].timestamp
                        if t1 > t0:
                            color = (
                                QColor(48, 209, 88, 26)
                                if st == BatteryStatus.CHARGING
                                else QColor(255, 159, 10, 20)
                            )
                            region = pg.LinearRegionItem(
                                values=(t0, t1),
                                orientation="vertical",
                                brush=pg.mkBrush(color),
                                pen=pg.mkPen(None),
                                movable=False,
                            )
                            region.setZValue(-10)
                            self._plot.addItem(region)
                            self._regions.append(region)
                    seg_start = i

        xs = [r.timestamp for r in self._readings]
        ys = [float(r.percentage) for r in self._readings if r.percentage is not None]

        plot_x, plot_y = _smooth_series(xs, ys) if self._smooth else (xs, ys)
        accent_q = parse_qcolor(p.accent)
        fill_color = QColor(accent_q)
        fill_color.setAlpha(34)

        self._curve = self._plot.plot(
            plot_x,
            plot_y,
            pen=pg.mkPen(color=accent_q, width=2.4),
            fillLevel=0,
            brush=pg.mkBrush(fill_color),
        )

        if self._show_points:
            self._points_item = pg.ScatterPlotItem(
                x=xs,
                y=ys,
                size=6,
                brush=pg.mkBrush(parse_qcolor(p.bg_surface)),
                pen=pg.mkPen(accent_q, width=1.6),
            )
            self._plot.addItem(self._points_item)

        # Highlight most recent reading
        latest = self._readings[-1]
        dot_color = parse_qcolor(
            p.success if latest.status in (BatteryStatus.CHARGING, BatteryStatus.FULL) else p.accent
        )
        self._current_dot = pg.ScatterPlotItem(
            x=[latest.timestamp],
            y=[float(latest.percentage)],
            size=11,
            brush=pg.mkBrush(dot_color),
            pen=pg.mkPen(parse_qcolor(p.bg_surface), width=2.2),
        )
        self._current_dot.setZValue(50)
        self._plot.addItem(self._current_dot)

        # Recreate hover overlay items freshly so plot.clear() never leaves stale QGraphicsScene state
        self._init_overlay_items()
        self.reset_zoom()

    def _on_mouse_moved(self, evt: tuple) -> None:
        if not self._timestamps or not self._plot.isVisible():
            return
        pos = evt[0]
        if not self._plot.plotItem.vb.sceneBoundingRect().contains(pos):
            self._vline.hide()
            self._hline.hide()
            self._hover_dot.hide()
            self._tooltip.hide()
            return

        mouse_point = self._plot.plotItem.vb.mapSceneToView(pos)
        x_val = float(mouse_point.x())
        idx = bisect.bisect_left(self._timestamps, x_val)
        if idx <= 0:
            nearest = 0
        elif idx >= len(self._timestamps):
            nearest = len(self._timestamps) - 1
        else:
            prev_diff = abs(x_val - self._timestamps[idx - 1])
            next_diff = abs(self._timestamps[idx] - x_val)
            nearest = idx - 1 if prev_diff <= next_diff else idx

        reading = self._readings[nearest]
        pct = float(reading.percentage) if reading.percentage is not None else 0.0
        dt_str = datetime.fromtimestamp(reading.timestamp).strftime("%Y-%m-%d %H:%M:%S")
        power_line = f"<br>Power: {reading.power_watts:.1f} W" if reading.power_watts is not None else ""
        p = self._palette

        html = (
            f"<div style='background-color:{p.bg_elevated}; color:{p.text_primary}; "
            f"border:1px solid {p.border_strong}; padding:6px 9px; border-radius:6px; font-size:11px;'>"
            f"<b>{pct:.1f}%</b> · {reading.status.display_label}"
            f"<br><span style='color:{p.text_secondary};'>{dt_str}</span>"
            f"{power_line}</div>"
        )

        self._vline.setPos(reading.timestamp)
        self._hline.setPos(pct)
        self._hover_dot.setData(
            x=[reading.timestamp],
            y=[pct],
            brush=pg.mkBrush(parse_qcolor(p.accent)),
            pen=pg.mkPen("#FFFFFF", width=2),
        )
        self._tooltip.setHtml(html)

        vb_range = self._plot.viewRange()
        x_mid = (vb_range[0][0] + vb_range[0][1]) / 2.0
        anchor_x = 1.0 if reading.timestamp > x_mid else 0.0
        anchor_y = 0.0 if pct > 75.0 else 1.0
        self._tooltip.setAnchor((anchor_x, anchor_y))
        self._tooltip.setPos(reading.timestamp, pct)

        self._vline.show()
        self._hline.show()
        self._hover_dot.show()
        self._tooltip.show()
