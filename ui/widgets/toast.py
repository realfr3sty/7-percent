"""Non-intrusive floating toast banner for feedback and notifications."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from ui.styles.theme import ThemePalette


class ToastBanner(QFrame):
    """Temporary feedback banner pinned near the bottom edge of the main window."""

    def __init__(self, palette: ThemePalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setVisible(False)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        self._label = QLabel()
        self._label.setWordWrap(True)
        layout.addWidget(self._label)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.apply_palette(palette)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(
            f"""
            ToastBanner {{
                background-color: {palette.bg_elevated};
                border: 1px solid {palette.border_strong};
                border-radius: 10px;
            }}
            QLabel {{
                color: {palette.text_primary};
                font-size: 13px;
                font-weight: 500;
            }}
            """
        )

    def show_message(self, text: str, duration_ms: int = 3800) -> None:
        self._label.setText(text)
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None:
            w = min(460, max(260, self.sizeHint().width() + 24))
            self.setFixedWidth(w)
            self.adjustSize()
            x = (parent.width() - self.width()) // 2
            y = parent.height() - self.height() - 22
            self.move(max(12, x), max(12, y))
        self.show()
        self.raise_()
        self._timer.start(duration_ms)
