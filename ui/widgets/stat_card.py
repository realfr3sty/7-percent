"""Minimal rounded statistic card widget with clean typographic hierarchy."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget


class StatCard(QFrame):
    """Displays a single metric value with optional subtitle; never fabricates values."""

    def __init__(
        self,
        label: str,
        initial_value: str = "—",
        subtitle: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(4)

        self.label_widget = QLabel(label)
        self.label_widget.setObjectName("MetricLabel")
        layout.addWidget(self.label_widget)

        self.value_widget = QLabel(initial_value)
        self.value_widget.setObjectName("MetricValue")
        layout.addWidget(self.value_widget)

        self.subtitle_widget = QLabel(subtitle)
        self.subtitle_widget.setObjectName("MutedLabel")
        self.subtitle_widget.setWordWrap(True)
        self.subtitle_widget.setVisible(bool(subtitle))
        layout.addWidget(self.subtitle_widget)

    def set_value(self, value: str, subtitle: str | None = None) -> None:
        self.value_widget.setText(value)
        if subtitle is not None:
            self.subtitle_widget.setText(subtitle)
            self.subtitle_widget.setVisible(bool(subtitle))
