"""Design tokens, OS dark/light detection, accent palettes, and QSS builder."""

from __future__ import annotations

from dataclasses import dataclass
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication

from config.constants import ACCENT_COLORS

_RGBA_RE = re.compile(
    r"^rgba\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d*\.?\d+)\s*\)$",
    re.IGNORECASE,
)


def parse_qcolor(value: str | QColor) -> QColor:
    """Convert hex (#RRGGBB) or CSS rgba(r, g, b, a) strings into a valid QColor.

    Qt's QColor() and pyqtgraph's mkPen/mkBrush do not parse CSS rgba(...) strings.
    """
    if isinstance(value, QColor):
        return QColor(value)
    text = str(value).strip()
    match = _RGBA_RE.match(text)
    if match:
        r = max(0, min(255, int(match.group(1))))
        g = max(0, min(255, int(match.group(2))))
        b = max(0, min(255, int(match.group(3))))
        alpha_raw = float(match.group(4))
        a = int(round(alpha_raw * 255)) if alpha_raw <= 1.0 else int(round(alpha_raw))
        return QColor(r, g, b, max(0, min(255, a)))
    return QColor(text)


@dataclass(frozen=True)
class ThemePalette:
    mode: str  # "dark" | "light"
    bg_window: str
    bg_sidebar: str
    bg_surface: str
    bg_surface_alt: str
    bg_elevated: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_muted: str
    success: str
    warning: str
    danger: str
    chart_grid: str
    chart_charging_band: str
    chart_discharging_band: str


def detect_system_theme() -> str:
    """Detect OS preferred color scheme using Qt 6.5+ styleHints API."""
    try:
        hints = QGuiApplication.styleHints()
        if hints is not None and hasattr(hints, "colorScheme"):
            scheme = hints.colorScheme()
            if scheme == Qt.ColorScheme.Light:
                return "light"
            if scheme == Qt.ColorScheme.Dark:
                return "dark"
    except Exception:
        pass
    return "dark"


def resolve_palette(theme_mode: str = "dark", accent_key: str = "emerald") -> ThemePalette:
    effective = detect_system_theme() if theme_mode == "auto" else (theme_mode if theme_mode in ("dark", "light") else "dark")
    accent_info = ACCENT_COLORS.get(accent_key, ACCENT_COLORS["emerald"])

    if effective == "light":
        return ThemePalette(
            mode="light",
            bg_window="#F4F5F7",
            bg_sidebar="#EAECEF",
            bg_surface="#FFFFFF",
            bg_surface_alt="#F8F9FB",
            bg_elevated="#FFFFFF",
            border="rgba(15, 23, 42, 0.08)",
            border_strong="rgba(15, 23, 42, 0.16)",
            text_primary="#0F172A",
            text_secondary="#475569",
            text_muted="#64748B",
            accent=accent_info["light_primary"],
            accent_hover=accent_info["primary"],
            accent_muted=accent_info["muted"],
            success="#34C759",
            warning="#FF9500",
            danger="#FF3B30",
            chart_grid="#E2E8F0",
            chart_charging_band="rgba(52, 199, 89, 0.11)",
            chart_discharging_band="rgba(255, 149, 0, 0.08)",
        )

    return ThemePalette(
        mode="dark",
        bg_window="#0D0F13",
        bg_sidebar="#12151B",
        bg_surface="#161A22",
        bg_surface_alt="#1B2029",
        bg_elevated="#1F2530",
        border="rgba(255, 255, 255, 0.07)",
        border_strong="rgba(255, 255, 255, 0.14)",
        text_primary="#F4F6FA",
        text_secondary="#A1A9B8",
        text_muted="#6D7686",
        accent=accent_info["primary"],
        accent_hover=accent_info["hover"],
        accent_muted=accent_info["muted"],
        success="#30D158",
        warning="#FF9F0A",
        danger="#FF453A",
        chart_grid="#252B36",
        chart_charging_band="rgba(48, 209, 88, 0.11)",
        chart_discharging_band="rgba(255, 159, 10, 0.08)",
    )


def build_stylesheet(p: ThemePalette) -> str:
    """Build cohesive macOS-inspired QSS stylesheet for 7 percent."""
    font_family = '"SF Pro Display", "SF Pro Text", "Segoe UI Variable", "Segoe UI", "Helvetica Neue", Arial, sans-serif'
    return f"""
    QMainWindow, QWidget#AppRoot {{
        background-color: {p.bg_window};
        color: {p.text_primary};
        font-family: {font_family};
        font-size: 13px;
    }}

    QWidget {{
        color: {p.text_primary};
        font-family: {font_family};
    }}

    QWidget#Sidebar {{
        background-color: {p.bg_sidebar};
        border-right: 1px solid {p.border};
    }}

    QFrame#Card, QFrame#HeroCard {{
        background-color: {p.bg_surface};
        border: 1px solid {p.border};
        border-radius: 14px;
    }}

    QFrame#SubCard {{
        background-color: {p.bg_surface_alt};
        border: 1px solid {p.border};
        border-radius: 10px;
    }}

    QFrame#Divider {{
        background-color: {p.border};
        max-height: 1px;
        min-height: 1px;
        border: none;
    }}

    QLabel#PageTitle {{
        font-size: 24px;
        font-weight: 600;
        color: {p.text_primary};
    }}

    QLabel#PageSubtitle {{
        font-size: 13px;
        color: {p.text_secondary};
    }}

    QLabel#SectionTitle {{
        font-size: 15px;
        font-weight: 600;
        color: {p.text_primary};
    }}

    QLabel#MutedLabel {{
        font-size: 12px;
        color: {p.text_muted};
    }}

    QLabel#SecondaryLabel {{
        font-size: 13px;
        color: {p.text_secondary};
    }}

    QLabel#HeroPercent {{
        font-size: 64px;
        font-weight: 700;
        color: {p.text_primary};
    }}

    QLabel#MetricValue {{
        font-size: 22px;
        font-weight: 600;
        color: {p.text_primary};
    }}

    QLabel#MetricLabel {{
        font-size: 12px;
        font-weight: 500;
        color: {p.text_secondary};
    }}

    QPushButton#NavButton {{
        background-color: transparent;
        color: {p.text_secondary};
        border: none;
        border-radius: 9px;
        padding: 9px 12px;
        text-align: left;
        font-size: 13px;
        font-weight: 500;
    }}

    QPushButton#NavButton:hover {{
        background-color: {p.bg_surface_alt};
        color: {p.text_primary};
    }}

    QPushButton#NavButton:checked {{
        background-color: {p.accent_muted};
        color: {p.accent};
        font-weight: 600;
    }}

    QPushButton#PrimaryButton {{
        background-color: {p.accent};
        color: #FFFFFF;
        border: none;
        border-radius: 8px;
        padding: 8px 16px;
        font-size: 13px;
        font-weight: 600;
    }}

    QPushButton#PrimaryButton:hover {{
        background-color: {p.accent_hover};
    }}

    QPushButton#PrimaryButton:disabled {{
        background-color: {p.bg_surface_alt};
        color: {p.text_muted};
    }}

    QPushButton#SecondaryButton {{
        background-color: {p.bg_surface_alt};
        color: {p.text_primary};
        border: 1px solid {p.border_strong};
        border-radius: 8px;
        padding: 7px 14px;
        font-size: 13px;
        font-weight: 500;
    }}

    QPushButton#SecondaryButton:hover {{
        background-color: {p.bg_elevated};
    }}

    QPushButton#DangerButton {{
        background-color: rgba(255, 69, 58, 0.14);
        color: {p.danger};
        border: 1px solid rgba(255, 69, 58, 0.35);
        border-radius: 8px;
        padding: 7px 14px;
        font-size: 13px;
        font-weight: 600;
    }}

    QPushButton#DangerButton:hover {{
        background-color: rgba(255, 69, 58, 0.24);
    }}

    QPushButton#SegmentButton {{
        background-color: transparent;
        color: {p.text_secondary};
        border: none;
        border-radius: 7px;
        padding: 6px 12px;
        font-size: 12px;
        font-weight: 500;
    }}

    QPushButton#SegmentButton:hover {{
        color: {p.text_primary};
    }}

    QPushButton#SegmentButton:checked {{
        background-color: {p.accent};
        color: #FFFFFF;
        font-weight: 600;
    }}

    QFrame#SegmentedBar {{
        background-color: {p.bg_surface_alt};
        border: 1px solid {p.border};
        border-radius: 9px;
    }}

    QComboBox, QSpinBox, QDateEdit, QLineEdit {{
        background-color: {p.bg_surface_alt};
        color: {p.text_primary};
        border: 1px solid {p.border_strong};
        border-radius: 8px;
        padding: 6px 10px;
        font-size: 13px;
        min-height: 20px;
    }}

    QComboBox:focus, QSpinBox:focus, QDateEdit:focus, QLineEdit:focus {{
        border-color: {p.accent};
    }}

    QComboBox::drop-down {{
        border: none;
        padding-right: 8px;
    }}

    QComboBox QAbstractItemView {{
        background-color: {p.bg_elevated};
        color: {p.text_primary};
        border: 1px solid {p.border_strong};
        selection-background-color: {p.accent_muted};
        selection-color: {p.text_primary};
        outline: none;
    }}

    QCheckBox {{
        spacing: 10px;
        color: {p.text_primary};
        font-size: 13px;
    }}

    QCheckBox::indicator {{
        width: 18px;
        height: 18px;
        border-radius: 5px;
        border: 1px solid {p.border_strong};
        background-color: {p.bg_surface_alt};
    }}

    QCheckBox::indicator:checked {{
        background-color: {p.accent};
        border-color: {p.accent};
    }}

    QTableWidget {{
        background-color: {p.bg_surface};
        alternate-background-color: {p.bg_surface_alt};
        color: {p.text_primary};
        gridline-color: {p.border};
        border: 1px solid {p.border};
        border-radius: 12px;
        selection-background-color: {p.accent_muted};
        selection-color: {p.text_primary};
        outline: none;
    }}

    QTableWidget::item {{
        padding: 8px 10px;
        border-bottom: 1px solid {p.border};
    }}

    QHeaderView::section {{
        background-color: {p.bg_surface_alt};
        color: {p.text_secondary};
        font-size: 12px;
        font-weight: 600;
        padding: 9px 10px;
        border: none;
        border-bottom: 1px solid {p.border_strong};
    }}

    QScrollArea {{
        border: none;
        background-color: transparent;
    }}

    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px;
    }}

    QScrollBar::handle:vertical {{
        background: {p.border_strong};
        border-radius: 4px;
        min-height: 28px;
    }}

    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}

    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
        margin: 2px;
    }}

    QScrollBar::handle:horizontal {{
        background: {p.border_strong};
        border-radius: 4px;
        min-width: 28px;
    }}

    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0px;
    }}

    QToolTip {{
        background-color: {p.bg_elevated};
        color: {p.text_primary};
        border: 1px solid {p.border_strong};
        border-radius: 6px;
        padding: 6px 8px;
        font-size: 12px;
    }}

    QMessageBox {{
        background-color: {p.bg_surface};
    }}
    """
