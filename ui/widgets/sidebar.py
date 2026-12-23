"""Sleek macOS-style sidebar navigation widget."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config.constants import APP_NAME, APP_VERSION
from ui.styles.icons import make_app_logo_pixmap, make_icon
from ui.styles.theme import ThemePalette

NAV_ITEMS: list[tuple[str, str, str]] = [
    ("dashboard", "Dashboard", "dashboard"),
    ("history", "Battery History", "history"),
    ("charging", "Charging Sessions", "charging"),
    ("discharging", "Discharging Sessions", "discharging"),
    ("analytics", "Analytics", "analytics"),
    ("settings", "Settings", "settings"),
    ("about", "About 7 percent", "about"),
]


class SidebarWidget(QWidget):
    """Left navigation rail with brand lockup, section links, and active state."""

    page_selected = Signal(str)

    def __init__(self, palette: ThemePalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(236)
        self._palette = palette
        self._buttons: dict[str, QPushButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 18, 14, 16)
        root.setSpacing(6)

        # Brand header
        brand = QHBoxLayout()
        brand.setContentsMargins(6, 2, 6, 14)
        brand.setSpacing(10)
        self._logo = QLabel()
        self._logo.setPixmap(make_app_logo_pixmap(30, palette.accent))
        brand.addWidget(self._logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        name_lbl = QLabel(APP_NAME)
        name_lbl.setStyleSheet("font-size: 16px; font-weight: 700;")
        sub_lbl = QLabel("Battery Monitor")
        sub_lbl.setObjectName("MutedLabel")
        title_col.addWidget(name_lbl)
        title_col.addWidget(sub_lbl)
        brand.addLayout(title_col)
        brand.addStretch()
        root.addLayout(brand)

        # Primary navigation
        for key, label, icon_name in NAV_ITEMS[:5]:
            btn = self._create_nav_button(key, label, icon_name)
            root.addWidget(btn)

        root.addSpacing(8)
        divider = QFrame()
        divider.setObjectName("Divider")
        root.addWidget(divider)
        root.addSpacing(8)

        for key, label, icon_name in NAV_ITEMS[5:]:
            btn = self._create_nav_button(key, label, icon_name)
            root.addWidget(btn)

        root.addStretch()

        footer = QLabel(f"Local SQLite · v{APP_VERSION}")
        footer.setObjectName("MutedLabel")
        footer.setContentsMargins(10, 0, 10, 0)
        root.addWidget(footer)

        self.select_page("dashboard", emit_signal=False)

    def _create_nav_button(self, key: str, label: str, icon_name: str) -> QPushButton:
        btn = QPushButton(f"  {label}")
        btn.setObjectName("NavButton")
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setProperty("icon_name", icon_name)
        btn.clicked.connect(lambda _checked=False, k=key: self._on_clicked(k))
        self._group.addButton(btn)
        self._buttons[key] = btn
        return btn

    def _on_clicked(self, key: str) -> None:
        self._refresh_icons()
        self.page_selected.emit(key)

    def select_page(self, key: str, emit_signal: bool = True) -> None:
        btn = self._buttons.get(key)
        if btn is not None:
            btn.setChecked(True)
            self._refresh_icons()
            if emit_signal:
                self.page_selected.emit(key)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._logo.setPixmap(make_app_logo_pixmap(30, palette.accent))
        self._refresh_icons()

    def _refresh_icons(self) -> None:
        for btn in self._buttons.values():
            icon_name = str(btn.property("icon_name"))
            color = self._palette.accent if btn.isChecked() else self._palette.text_secondary
            btn.setIcon(make_icon(icon_name, color=color, size=18))
