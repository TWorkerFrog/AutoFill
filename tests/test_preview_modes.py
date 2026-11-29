"""Предпросмотр и описания элементов управления.

Регрессии:
- тестовое имя в предпросмотре должно оставаться выбранным, даже в режиме
  «Авто»;
- поле «Свой текст» доступно для ввода;
- кнопки диалога остаются в одну строку и не перекрываются;
- русские подсказки должны сразу переводиться на английский.
"""

from __future__ import annotations

import ast
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

import resources_rc  # noqa: E402, F401
import ui.main_window as mw  # noqa: E402
from core.i18n_en import EN  # noqa: E402
from core.settings import AppSettings  # noqa: E402

SHORT_TEST_NAME = ["Иванов", "Иван", "Иванович"]


class PreviewModeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.temp_dir = tempfile.TemporaryDirectory()
        real_store = mw.SettingsStore
        mw.SettingsStore = lambda: real_store(Path(cls.temp_dir.name) / "settings.json")
        cls.addClassCleanup(setattr, mw, "SettingsStore", real_store)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def make_window(self):
        window = mw.DiplomaGenerator()
        window._message = lambda *args, **kwargs: 0
        window.apply_settings(AppSettings())
        return window

    def test_test_preview_always_uses_selected_test_name(self):
        window = self.make_window()
        people = [SHORT_TEST_NAME]
        for mode in ("single_line", "auto"):
            window._set_name_mode(mode)
            self.assertEqual(window.get_preview_parts(people), SHORT_TEST_NAME)
        window.close()

    def test_explicit_preview_sources_win_and_custom_field_is_editable(self):
        window = self.make_window()
        window._set_name_mode("auto")
        people = [SHORT_TEST_NAME]
        self.assertTrue(window.preview_custom_edit.isEnabled())
        window.rb_preview_longest.setChecked(True)
        self.assertEqual(window.get_preview_parts(people), SHORT_TEST_NAME)
        window.rb_preview_test.setChecked(True)
        window.preview_custom_edit.setText("Петров Пётр Петрович")
        window.preview_custom_edit.textEdited.emit("Петров Пётр Петрович")
        self.assertTrue(window.rb_preview_custom.isChecked())
        self.assertEqual(
            window.get_preview_parts(people), ["Петров", "Пётр", "Петрович"]
        )
        window.close()

    def test_font_style_controls_are_on_one_row_with_equal_gaps(self):
        window = self.make_window()
        window.show()
        self.app.processEvents()
        row = window.font_size_spin.parentWidget()
        labels = {label.text(): label for label in row.findChildren(QLabel)}

        size_spin = window.font_size_spin
        color_label = labels["Цвет:"]
        color_field = window.color_preview
        interval_label = labels["Интервал:"]
        interval_spin = window.letter_spacing_spin

        def vertical_center(widget):
            return widget.y() + widget.height() / 2

        self.assertAlmostEqual(vertical_center(size_spin), vertical_center(color_field), delta=1)
        self.assertAlmostEqual(vertical_center(size_spin), vertical_center(interval_spin), delta=1)

        gap_spin_to_label = color_label.x() - (size_spin.x() + size_spin.width())
        gap_label_to_field = color_field.x() - (color_label.x() + color_label.width())
        gap_field_to_label = interval_label.x() - (
            color_field.x() + color_field.width()
        )
        self.assertEqual(gap_spin_to_label, gap_label_to_field)
        self.assertEqual(gap_field_to_label, gap_spin_to_label)
        window.close()

    def test_auto_hint_has_exact_text_under_mode_group(self):
        window = self.make_window()
        layout = window.tab_format.layout()
        widgets = [
            layout.itemAt(i).widget()
            for i in range(layout.count())
            if layout.itemAt(i).widget() is not None
        ]
        titles = [w.title() if hasattr(w, "title") else "" for w in widgets]
        names = [w.objectName() for w in widgets]
        self.assertLess(titles.index("Режим формирования ФИО"), names.index("hint_label"))
        self.assertLess(names.index("hint_label"), titles.index("Параметры переноса"))

        hint = window.tab_format.findChild(QLabel, "hint_label")
        self.assertEqual(
            hint.text(),
            "В режиме «Авто» текст переносится по словам на любое число строк "
            "с учётом выбранного шрифта и полей для печати",
        )
        window.close()

    def test_auto_mode_wraps_long_custom_text(self):
        from PIL import ImageFont

        from core.name_format import format_name_lines, resolve_auto_lines

        font = ImageFont.load_default()
        self.assertIsNone(format_name_lines(SHORT_TEST_NAME, "auto"))
        short_lines = resolve_auto_lines(SHORT_TEST_NAME, font, 0, 220, 36)
        long_lines = resolve_auto_lines(
            ["Константинопольский", "Александр", "Владимирович"],
            font,
            0,
            220,
            36,
        )
        self.assertEqual(len(short_lines), 1)
        self.assertGreater(len(long_lines), len(short_lines))

    def test_dialog_buttons_have_tooltips_and_stay_in_one_row(self):
        from PySide6.QtWidgets import QWidget

        from ui.button_row import ButtonRow
        from ui.message_dialog import MessageDialog

        specs = [
            ("Заменить все", "primary", "Перезаписать старые файлы."),
            ("Создать с номерами", "", "Добавить номер к новому файлу."),
            ("Оставить существующие", "", "Пропустить старые файлы."),
            ("Отмена", "", "Не генерировать грамоты."),
        ]
        dialog = MessageDialog(None, "Конфликт", "Текст", buttons=specs)
        for button in dialog.buttons:
            self.assertTrue(button.toolTip(), f"Нет подсказки: {button.text()}")

        row = dialog.findChild(ButtonRow)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(len({button.y() for button in dialog.buttons}), 1)
        in_row = sorted(
            (button.x(), button.x() + button.width()) for button in dialog.buttons
        )
        for left, right in zip(in_row, in_row[1:], strict=False):
            self.assertLessEqual(left[1], right[0])
        # Диалог сам расширяется, поэтому кнопки не складываются в столбик.
        self.assertGreaterEqual(dialog.width(), row.needed_width() + 38)
        dialog.close()

        # Даже у кнопки «ОК» должно быть описание.
        captured: dict[str, object] = {}

        class FakeDialog(QWidget):
            clicked_index = 0

            def __init__(self, parent, title, text, buttons=None, default_btn=0):
                super().__init__(parent)
                captured["buttons"] = buttons

            def exec(self):
                return 0

        original = mw.MessageDialog
        mw.MessageDialog = FakeDialog
        self.addCleanup(setattr, mw, "MessageDialog", original)
        window = self.make_window()
        mw.DiplomaGenerator._message(
            window, "Ошибка", "Текст", [("ОК", "primary")]
        )
        specs_out = captured["buttons"]
        self.assertTrue(specs_out and specs_out[0][2])
        window.close()

    def test_all_literal_tooltips_have_english_translation(self):
        missing: list[str] = []
        for path in sorted((ROOT / "ui").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if not isinstance(func, ast.Attribute) or func.attr != "setToolTip":
                    continue
                if not node.args:
                    continue
                try:
                    value = ast.literal_eval(node.args[0])
                except (ValueError, TypeError, SyntaxError):
                    continue
                if not isinstance(value, str) or not value:
                    continue
                if re.fullmatch(r"[\x00-\x7f]+", value):
                    continue
                if value not in EN:
                    missing.append(f"{path.name}: {value!r}")
        self.assertEqual(missing, [], "Непереведённые подсказки:\n" + "\n".join(missing))


if __name__ == "__main__":
    unittest.main()
