from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from core.i18n import tr
from core.screen_utils import get_window_size
from ui.button_row import ButtonRow


class MessageDialog(QDialog):
    """Единый диалог сообщений/подтверждений.

    Результат клика хранится в ``clicked_index``.  Атрибут ``result`` больше не
    перекрывается: ``exec()`` возвращает обычный ``QDialog.Accepted`` или
    ``QDialog.Rejected``, а Esc/крестик всегда означают отмену.
    """

    def __init__(
        self,
        parent=None,
        title: str = "",
        text: str = "",
        buttons: list[tuple[str, str] | tuple[str, str, str]] | None = None,
        default_btn: int = 0,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        line_count = max(1, text.count("\n") + 1)
        width, _height = get_window_size(self, 0.36, 0.30)
        width = max(460, min(760, width))
        height = min(560, max(220, 150 + line_count * 22))
        self.setMinimumSize(440, 220)
        self.resize(width, height)

        self.clicked_index: int | None = None
        self.buttons: list[QPushButton] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 18)
        layout.setSpacing(18)

        self.text_browser = QTextBrowser(self)
        self.text_browser.setObjectName("message_text")
        self.text_browser.setPlainText(text)
        self.text_browser.document().setDocumentMargin(0)
        self.text_browser.setOpenExternalLinks(True)
        self.text_browser.setReadOnly(True)
        self.text_browser.setFrameShape(QTextBrowser.NoFrame)
        self.text_browser.setMinimumHeight(90)
        layout.addWidget(self.text_browser, 1)

        button_layout = ButtonRow(self)
        button_layout.setObjectName("dialog_buttons")

        button_specs = buttons or [(tr("Закрыть"), "primary")]
        default_index = max(0, min(int(default_btn), len(button_specs) - 1))

        for index, spec in enumerate(button_specs):
            button_text, role = spec[0], spec[1]
            tooltip = spec[2] if len(spec) > 2 else ""
            button = QPushButton(button_text, self)
            if role == "primary":
                button.setObjectName("primary_btn")
            button.setMinimumWidth(110)
            # Основная кнопка в стиле выше остальных на 2 px. Выравниваем
            # высоту, чтобы ряд выглядел строго одной строкой.
            button.setMinimumHeight(35)
            button.setAutoDefault(False)
            button.setDefault(index == default_index)
            if tooltip:
                button.setToolTip(tooltip)
            button.clicked.connect(lambda _checked=False, idx=index: self.button_clicked(idx))
            button_layout.add_button(button)
            self.buttons.append(button)

        layout.addWidget(button_layout)

        # Кнопки всегда остаются в одну строку: диалог сам становится
        # достаточно широким, чтобы подписи не перекрывались.
        min_width = max(440, button_layout.needed_width() + 40)
        self.setMinimumWidth(min_width)
        if self.width() < min_width:
            self.resize(min_width, self.height())

        if self.buttons:
            self.buttons[default_index].setFocus()

    def button_clicked(self, index: int) -> None:
        self.clicked_index = index
        self.accept()
