from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget


class ButtonRow(QWidget):
    """Одна строка кнопок диалога без переноса на новые строки.

    Кнопки сохраняют подписи целиком и не наезжают друг на друга: диалог
    сам расширяется до суммарной ширины кнопок. Сжатие ниже этого предела
    не даёт Qt перекрыть подписи, а лишь показывает их с многоточием.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._buttons: list[QPushButton] = []
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)

    def add_button(self, button: QPushButton) -> None:
        self._buttons.append(button)
        self._layout.addWidget(button)

    def needed_width(self) -> int:
        if not self._buttons:
            return 0
        widths = [
            max(button.minimumWidth(), button.sizeHint().width())
            for button in self._buttons
        ]
        return sum(widths) + self._layout.spacing() * (len(widths) - 1)

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(max(hint.width(), self.needed_width()), hint.height())

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(max(hint.width(), self.needed_width()), hint.height())
