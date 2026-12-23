"""About 7 percent page showing version, platform backend capabilities, and local data paths."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from config.constants import APP_DESCRIPTION, APP_NAME, APP_VERSION
from config.logging_config import get_app_data_dir, get_database_path, get_log_dir
from models.battery import PlatformCapabilities
from ui.styles.icons import make_app_logo_pixmap
from ui.styles.theme import ThemePalette


class AboutPage(QWidget):
    """Information about 7 percent, privacy commitment, and detected OS capabilities."""

    def __init__(
        self,
        capabilities: PlatformCapabilities,
        palette: ThemePalette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._caps = capabilities

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 24, 28, 28)
        layout.setSpacing(18)

        # Header card
        hero = QFrame()
        hero.setObjectName("HeroCard")
        h_layout = QHBoxLayout(hero)
        h_layout.setContentsMargins(24, 22, 24, 22)
        h_layout.setSpacing(18)

        self._logo = QLabel()
        self._logo.setPixmap(make_app_logo_pixmap(56, palette.accent))
        h_layout.addWidget(self._logo)

        info_col = QVBoxLayout()
        info_col.setSpacing(4)
        name_lbl = QLabel(f"{APP_NAME}  v{APP_VERSION}")
        name_lbl.setStyleSheet("font-size: 22px; font-weight: 700;")
        desc_lbl = QLabel(APP_DESCRIPTION)
        desc_lbl.setObjectName("SecondaryLabel")
        desc_lbl.setWordWrap(True)
        privacy_lbl = QLabel("100% local SQLite storage · No account · No cloud · No internet required · Computers only.")
        privacy_lbl.setObjectName("MutedLabel")
        privacy_lbl.setWordWrap(True)
        info_col.addWidget(name_lbl)
        info_col.addWidget(desc_lbl)
        info_col.addWidget(privacy_lbl)
        h_layout.addLayout(info_col, stretch=1)
        layout.addWidget(hero)

        # Host OS & Hardware Capabilities
        cap_card = QFrame()
        cap_card.setObjectName("Card")
        cap_outer = QVBoxLayout(cap_card)
        cap_outer.setContentsMargins(20, 18, 20, 18)
        cap_outer.setSpacing(12)
        cap_title = QLabel("Detected Host System & Battery Backend")
        cap_title.setObjectName("SectionTitle")
        cap_outer.addWidget(cap_title)

        form = QFormLayout()
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(8)
        form.addRow("Operating System", QLabel(f"{capabilities.os_name} {capabilities.os_version} ({capabilities.machine})"))
        form.addRow("Monitoring Backend", QLabel(capabilities.provider_name))
        form.addRow("Internal Battery Detected", QLabel("Yes" if capabilities.has_battery else "No"))
        form.addRow("Electrical Power (W)", QLabel("Supported" if capabilities.supports_power_watts else "Unavailable on host"))
        form.addRow("Battery Health", QLabel("Supported" if capabilities.supports_health else "Unavailable on host"))
        form.addRow("Design Capacity", QLabel("Supported" if capabilities.supports_design_capacity else "Unavailable on host"))
        form.addRow("Cycle Count", QLabel("Supported" if capabilities.supports_cycle_count else "Unavailable on host"))
        form.addRow("Temperature Sensor", QLabel("Supported" if capabilities.supports_temperature else "Unavailable on host"))
        cap_outer.addLayout(form)

        for note in capabilities.notes:
            n_lbl = QLabel(note)
            n_lbl.setObjectName("MutedLabel")
            n_lbl.setWordWrap(True)
            cap_outer.addWidget(n_lbl)
        layout.addWidget(cap_card)

        # Local Paths
        paths_card = QFrame()
        paths_card.setObjectName("Card")
        p_outer = QVBoxLayout(paths_card)
        p_outer.setContentsMargins(20, 18, 20, 18)
        p_outer.setSpacing(10)
        p_title = QLabel("Local Storage Paths")
        p_title.setObjectName("SectionTitle")
        p_outer.addWidget(p_title)

        p_form = QFormLayout()
        p_form.setHorizontalSpacing(24)
        p_form.setVerticalSpacing(8)
        p_form.addRow("Data Directory", QLabel(str(get_app_data_dir())))
        p_form.addRow("SQLite Database", QLabel(str(get_database_path())))
        p_form.addRow("Log Directory", QLabel(str(get_log_dir())))
        p_outer.addLayout(p_form)

        btn_row = QHBoxLayout()
        open_data = QPushButton("Open Data Folder")
        open_data.setObjectName("SecondaryButton")
        open_data.setCursor(Qt.CursorShape.PointingHandCursor)
        open_data.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(get_app_data_dir()))))
        open_logs = QPushButton("Open Logs Folder")
        open_logs.setObjectName("SecondaryButton")
        open_logs.setCursor(Qt.CursorShape.PointingHandCursor)
        open_logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(get_log_dir()))))
        btn_row.addWidget(open_data)
        btn_row.addWidget(open_logs)
        btn_row.addStretch()
        p_outer.addLayout(btn_row)
        layout.addWidget(paths_card)

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._logo.setPixmap(make_app_logo_pixmap(56, palette.accent))
