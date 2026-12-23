"""Smooth animated battery indicator and horizontal level bar widgets."""

from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from models.battery import BatteryStatus
from ui.styles.icons import render_icon_pixmap
from ui.styles.theme import ThemePalette, parse_qcolor


class AnimatedBatteryGauge(QWidget):
    """High-DPI vector battery capsule with smooth percentage and charging glow animation."""

    def __init__(self, palette: ThemePalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._target_percent = 0.0
        self._display_percent = 0.0
        self._status = BatteryStatus.UNKNOWN
        self._has_battery = False
        self._pulse_phase = 0.0
        self.setMinimumSize(148, 72)
        self.setMaximumHeight(82)

        self._anim = QPropertyAnimation(self, b"displayPercent", self)
        self._anim.setDuration(550)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(45)
        self._pulse_timer.timeout.connect(self._tick_pulse)

    def set_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def get_display_percent(self) -> float:
        return self._display_percent

    def set_display_percent(self, value: float) -> None:
        self._display_percent = max(0.0, min(100.0, float(value)))
        self.update()

    displayPercent = Property(float, get_display_percent, set_display_percent)

    def update_state(self, percentage: float | None, status: BatteryStatus) -> None:
        self._status = status
        if percentage is None or status == BatteryStatus.NO_BATTERY:
            self._has_battery = False
            self._target_percent = 0.0
            self._pulse_timer.stop()
            self._anim.stop()
            self._display_percent = 0.0
            self.update()
            return

        self._has_battery = True
        self._target_percent = max(0.0, min(100.0, float(percentage)))
        self._anim.stop()
        self._anim.setStartValue(self._display_percent)
        self._anim.setEndValue(self._target_percent)
        self._anim.start()

        if status == BatteryStatus.CHARGING:
            if not self._pulse_timer.isActive():
                self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
            self._pulse_phase = 0.0
        self.update()

    def _tick_pulse(self) -> None:
        self._pulse_phase = (self._pulse_phase + 0.06) % 1.0
        self.update()

    def _fill_color(self) -> QColor:
        if not self._has_battery:
            return QColor(self._palette.text_muted)
        if self._status in (BatteryStatus.CHARGING, BatteryStatus.FULL):
            return QColor(self._palette.success)
        if self._target_percent <= 10.0:
            return QColor(self._palette.danger)
        if self._target_percent <= 20.0:
            return QColor(self._palette.warning)
        return QColor(self._palette.accent)

    def paintEvent(self, event: object) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = float(self.width())
        h = float(self.height())
        cap_w = 8.0
        gap = 5.0
        pad = 4.0
        body_rect = QRectF(pad, pad, w - pad * 2 - cap_w - gap, h - pad * 2)
        radius = min(14.0, body_rect.height() * 0.24)

        # Outer shell
        shell_pen = QPen(parse_qcolor(self._palette.border_strong), 2.2)
        painter.setPen(shell_pen)
        painter.setBrush(parse_qcolor(self._palette.bg_surface_alt))
        painter.drawRoundedRect(body_rect, radius, radius)

        # Terminal cap
        cap_h = body_rect.height() * 0.34
        cap_rect = QRectF(
            body_rect.right() + gap,
            body_rect.center().y() - cap_h / 2.0,
            cap_w,
            cap_h,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(parse_qcolor(self._palette.border_strong))
        painter.drawRoundedRect(cap_rect, 3.5, 3.5)

        if self._has_battery and self._display_percent > 0.2:
            inset = 6.0
            inner_max_w = body_rect.width() - inset * 2
            fill_w = max(8.0, inner_max_w * (self._display_percent / 100.0))
            fill_rect = QRectF(
                body_rect.left() + inset,
                body_rect.top() + inset,
                min(inner_max_w, fill_w),
                body_rect.height() - inset * 2,
            )
            base_color = self._fill_color()
            grad = QLinearGradient(fill_rect.left(), fill_rect.top(), fill_rect.right(), fill_rect.bottom())
            grad.setColorAt(0.0, base_color.darker(108))
            grad.setColorAt(1.0, base_color.lighter(110))
            painter.setBrush(grad)
            painter.drawRoundedRect(fill_rect, max(4.0, radius - 5.0), max(4.0, radius - 5.0))

            # Subtle animated sheen while charging
            if self._status == BatteryStatus.CHARGING:
                clip = QPainterPath()
                clip.addRoundedRect(fill_rect, max(4.0, radius - 5.0), max(4.0, radius - 5.0))
                painter.save()
                painter.setClipPath(clip)
                sheen_x = fill_rect.left() + (fill_rect.width() + 40.0) * self._pulse_phase - 20.0
                sheen_grad = QLinearGradient(sheen_x - 18, 0, sheen_x + 18, 0)
                sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
                sheen_grad.setColorAt(0.5, QColor(255, 255, 255, 70))
                sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
                painter.fillRect(fill_rect, sheen_grad)
                painter.restore()

        # Center charging lightning bolt when charging
        if self._status == BatteryStatus.CHARGING:
            cx, cy = body_rect.center().x(), body_rect.center().y()
            bolt = QPainterPath()
            bolt.moveTo(cx + 3, cy - 15)
            bolt.lineTo(cx - 8, cy + 1)
            bolt.lineTo(cx - 1, cy + 1)
            bolt.lineTo(cx - 4, cy + 15)
            bolt.lineTo(cx + 8, cy - 1)
            bolt.lineTo(cx + 1, cy - 1)
            bolt.closeSubpath()
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(QColor(0, 0, 0, 90), 1.0))
            painter.drawPath(bolt)

        painter.end()


class BatteryLevelBar(QWidget):
    """Slim rounded progress bar synced smoothly to current battery percentage."""

    def __init__(self, palette: ThemePalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._percent = 0.0
        self._has_battery = False
        self._status = BatteryStatus.UNKNOWN
        self.setFixedHeight(10)

        self._anim = QPropertyAnimation(self, b"barPercent", self)
        self._anim.setDuration(480)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def set_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def get_bar_percent(self) -> float:
        return self._percent

    def set_bar_percent(self, value: float) -> None:
        self._percent = max(0.0, min(100.0, float(value)))
        self.update()

    barPercent = Property(float, get_bar_percent, set_bar_percent)

    def update_state(self, percentage: float | None, status: BatteryStatus) -> None:
        self._status = status
        if percentage is None or status == BatteryStatus.NO_BATTERY:
            self._has_battery = False
            self._anim.stop()
            self._percent = 0.0
            self.update()
            return
        self._has_battery = True
        self._anim.stop()
        self._anim.setStartValue(self._percent)
        self._anim.setEndValue(max(0.0, min(100.0, float(percentage))))
        self._anim.start()

    def paintEvent(self, event: object) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0, 0, float(self.width()), float(self.height()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._palette.bg_surface_alt))
        painter.drawRoundedRect(rect, 5.0, 5.0)

        if self._has_battery and self._percent > 0.2:
            if self._status in (BatteryStatus.CHARGING, BatteryStatus.FULL):
                color = QColor(self._palette.success)
            elif self._percent <= 10.0:
                color = QColor(self._palette.danger)
            elif self._percent <= 20.0:
                color = QColor(self._palette.warning)
            else:
                color = QColor(self._palette.accent)
            fill_w = max(8.0, rect.width() * (self._percent / 100.0))
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(0, 0, fill_w, rect.height()), 5.0, 5.0)
        painter.end()


class CircularBatteryIndicator(QWidget):
    """Animated circular progress ring with a crisp vector device icon centered inside."""

    def __init__(
        self,
        palette: ThemePalette,
        diameter: int = 86,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._diameter = diameter
        self._ring_percent = 0.0
        self._target_percent = 0.0
        self._has_battery = False
        self._status = BatteryStatus.UNKNOWN
        self._icon_kind = "computer"
        self._connected = True
        self.setFixedSize(diameter, diameter)

        self._anim = QPropertyAnimation(self, b"ringPercent", self)
        self._anim.setDuration(520)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def set_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def get_ring_percent(self) -> float:
        return self._ring_percent

    def set_ring_percent(self, value: float) -> None:
        self._ring_percent = max(0.0, min(100.0, float(value)))
        self.update()

    ringPercent = Property(float, get_ring_percent, set_ring_percent)

    def update_state(
        self,
        percentage: float | None,
        status: BatteryStatus,
        icon_kind: str = "computer",
        connected: bool = True,
    ) -> None:
        self._status = status
        self._icon_kind = icon_kind or "bluetooth"
        self._connected = connected

        if percentage is None or status == BatteryStatus.NO_BATTERY:
            self._has_battery = False
            self._target_percent = 0.0
            self._anim.stop()
            self._ring_percent = 0.0
            self.update()
            return

        self._has_battery = True
        self._target_percent = max(0.0, min(100.0, float(percentage)))
        self._anim.stop()
        self._anim.setStartValue(self._ring_percent)
        self._anim.setEndValue(self._target_percent)
        self._anim.start()
        self.update()

    def _ring_color(self) -> QColor:
        if not self._has_battery:
            return parse_qcolor(self._palette.text_muted)
        if not self._connected:
            return parse_qcolor(self._palette.text_muted)
        if self._status in (BatteryStatus.CHARGING, BatteryStatus.FULL):
            return parse_qcolor(self._palette.success)
        if self._target_percent <= 10.0:
            return parse_qcolor(self._palette.danger)
        if self._target_percent <= 20.0:
            return parse_qcolor(self._palette.warning)
        return parse_qcolor(self._palette.accent)

    def paintEvent(self, event: object) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = float(self.width())
        h = float(self.height())
        stroke = max(6.5, min(w, h) * 0.088)
        margin = stroke / 2.0 + 3.0
        arc_rect = QRectF(margin, margin, w - margin * 2.0, h - margin * 2.0)

        # Subtle inner disc fill so the device icon pops cleanly inside the ring
        inner_pad = stroke * 0.92
        inner_rect = arc_rect.adjusted(inner_pad, inner_pad, -inner_pad, -inner_pad)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(parse_qcolor(self._palette.bg_surface_alt))
        painter.drawEllipse(inner_rect)

        # Background circular track
        track_color = parse_qcolor(self._palette.border_strong)
        track_pen = QPen(track_color, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(arc_rect)

        # Active progress arc starting at 12 o'clock (90° in Qt 1/16th degrees), sweeping clockwise
        ring_color = self._ring_color()
        if self._has_battery and self._ring_percent > 0.2:
            span = -int(round((self._ring_percent / 100.0) * 360.0 * 16.0))
            arc_pen = QPen(ring_color, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(arc_pen)
            painter.drawArc(arc_rect, 90 * 16, span)

        # Centered device vector icon tinted to harmonize with state/theme
        icon_size = max(24, int(round(min(w, h) * 0.36)))
        icon_hex = ring_color.name() if (self._has_battery and self._connected) else self._palette.text_secondary
        pixmap = render_icon_pixmap(self._icon_kind, color=icon_hex, size=icon_size, stroke_width=1.9)
        px = (w - icon_size) / 2.0
        py = (h - icon_size) / 2.0
        painter.drawPixmap(QRectF(px, py, icon_size, icon_size), pixmap, QRectF(0, 0, pixmap.width(), pixmap.height()))

        # Tiny charging lightning badge anchored neatly on bottom-right edge of the ring
        if self._status == BatteryStatus.CHARGING and self._connected:
            badge_r = max(10.0, min(w, h) * 0.13)
            bx = w - badge_r - 2.0
            by = h - badge_r - 2.0
            badge_rect = QRectF(bx - badge_r, by - badge_r, badge_r * 2.0, badge_r * 2.0)
            painter.setPen(QPen(parse_qcolor(self._palette.bg_surface), 2.0))
            painter.setBrush(parse_qcolor(self._palette.success))
            painter.drawEllipse(badge_rect)

            bolt = QPainterPath()
            s = badge_r * 0.56
            bolt.moveTo(bx + s * 0.2, by - s * 1.05)
            bolt.lineTo(bx - s * 0.65, by + s * 0.1)
            bolt.lineTo(bx - s * 0.05, by + s * 0.1)
            bolt.lineTo(bx - s * 0.25, by + s * 1.05)
            bolt.lineTo(bx + s * 0.65, by - s * 0.1)
            bolt.lineTo(bx + s * 0.05, by - s * 0.1)
            bolt.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawPath(bolt)

        painter.end()

