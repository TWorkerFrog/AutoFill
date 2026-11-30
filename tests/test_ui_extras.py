"""Мелкие UI-помощники: темы, предпросмотр, диалоги и Windows-утилиты."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QResizeEvent
from PySide6.QtWidgets import QComboBox, QCompleter, QDialog, QLineEdit, QWidget

import core.screen_utils as screen_utils
import core.windows_utils as windows_utils
import ui.button_row as button_row
import ui.message_dialog as message_dialog
import ui.preview_pane as preview_pane
import ui.themed_dialogs as themed_dialogs
from core.i18n import set_language


@pytest.fixture(autouse=True)
def restore_language():
    yield
    set_language("ru")


class TestThemedDialogs:
    def test_style_popup_none(self):
        themed_dialogs.style_popup(None, "dark")

    def test_apply_theme_tree_with_combo_and_completer(self, qapp):
        root = QWidget()
        combo = QComboBox(root)
        combo.addItems(["a", "b"])
        edit = QLineEdit(root)
        edit.setCompleter(QCompleter(["x"], root))
        themed_dialogs.apply_theme_tree(root, "light")
        assert root.property("theme") == "light"
        assert combo.property("theme") == "light"
        assert edit.property("theme") == "light"
        assert combo.view().property("theme") == "light"
        assert edit.completer().popup().property("theme") == "light"
        root.deleteLater()

    def test_apply_title_bar_and_exec(self, qapp, monkeypatch):
        calls = []
        monkeypatch.setattr(themed_dialogs, "set_title_bar_color", lambda w, c: calls.append(("color", c)))
        monkeypatch.setattr(themed_dialogs, "set_title_bar_light_theme", lambda w, light: calls.append(("theme", light)))
        monkeypatch.setattr(themed_dialogs.QTimer, "singleShot", lambda *args: None)
        dialog = QDialog()
        themed_dialogs.apply_title_bar(dialog, "dark")
        assert calls[0] == ("color", "#1E1E1E")
        assert calls[1] == ("theme", False)
        themed_dialogs.apply_title_bar(dialog, "light")
        assert calls[2] == ("color", "#F5F6FA")
        assert calls[3] == ("theme", True)
        monkeypatch.setattr(dialog, "exec", lambda: 7)
        assert themed_dialogs.exec_themed(dialog, "dark") == 7
        dialog.close()

    def test_native_dialogs(self, qapp, monkeypatch):
        monkeypatch.setattr(
            themed_dialogs.QFileDialog, "getOpenFileName",
            lambda *args: ("C:/file.png", "Images (*.png)"),
        )
        assert themed_dialogs.get_open_file_name(None, "t", "d", "f") == "C:/file.png"
        monkeypatch.setattr(
            themed_dialogs.QFileDialog, "getExistingDirectory", lambda *args: "C:/dir"
        )
        assert themed_dialogs.get_existing_directory(None, "t", "d") == "C:/dir"

    def test_get_color_uses_parent_theme(self, qapp, monkeypatch):
        import ui.color_picker as color_picker

        seen = []
        monkeypatch.setattr(
            color_picker, "open_color_picker",
            lambda parent, theme, caption, current: seen.append(theme) or (1, 2, 3, 4),
        )
        parent = QWidget()
        assert themed_dialogs.get_color(parent, "t", (1, 2, 3, 4)) == (1, 2, 3, 4)
        assert seen == ["dark"]
        parent.setProperty("theme", "light")
        themed_dialogs.get_color(parent, "t", (1, 2, 3, 4))
        assert seen[-1] == "light"
        themed_dialogs.get_color(None, "t", (1, 2, 3, 4))
        assert seen[-1] == "dark"
        parent.deleteLater()


class TestPreviewPane:
    def test_set_image_rgb_and_rgba(self, qapp):
        pane = preview_pane.PreviewPane()
        pane.resize(400, 400)
        pane.image_label.resize(200, 200)
        pane.set_image(Image.new("RGB", (20, 20), "red"))
        assert pane._original is not None
        assert pane.hint_label.isHidden() is False
        pane.set_image(Image.new("RGBA", (20, 20), (0, 0, 0, 0)))
        assert pane._original is not None
        pane._rescale()
        assert pane.image_label.text() == ""
        pane.close()
        pane.deleteLater()

    def test_set_message_clear_and_rescale_guards(self, qapp):
        pane = preview_pane.PreviewPane()
        pane.set_message("Нет файла")
        assert pane._original is None
        assert pane.image_label.text() == "Нет файла"
        assert pane.hint_label.isHidden() is True
        pane._rescale()
        pane.clear()
        assert "шаблон" in pane.image_label.text().lower()
        pane.set_image(Image.new("RGB", (4, 4), "white"))
        pane.image_label.setText("Маркер")
        pane.image_label.setMinimumSize(0, 0)
        pane.image_label.resize(0, 0)
        pane._rescale()
        assert pane.image_label.text() == "Маркер"
        pane.close()
        pane.deleteLater()

    def test_events(self, qapp):
        pane = preview_pane.PreviewPane()
        opened = []
        pane.openRequested.connect(lambda: opened.append(True))
        pane.eventFilter(pane, QEvent(QEvent.Resize))
        pane.eventFilter(pane.image_label, QEvent(QEvent.Resize))
        pane.resizeEvent(QResizeEvent(pane.size(), pane.size()))
        pos = QPointF(1, 1)
        dbl_click = QMouseEvent(
            QEvent.MouseButtonDblClick, pos, pos,
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        pane.mouseDoubleClickEvent(dbl_click)
        assert opened == []
        pane.set_image(Image.new("RGB", (4, 4), "white"))
        pane.mouseDoubleClickEvent(dbl_click)
        assert opened == [True]
        pane.eventFilter(pane.image_label, QEvent(QEvent.Resize))
        pane.close()
        pane.deleteLater()


class TestWindowsUtils:
    def test_get_windows_version_fallback(self, monkeypatch):
        monkeypatch.setattr(windows_utils.platform, "version", lambda: "bad")
        assert windows_utils.get_windows_version() == (10, 0, 0)
        monkeypatch.setattr(windows_utils.platform, "version", lambda: "10")
        assert windows_utils.get_windows_version() == (10, 0, 0)
        monkeypatch.setattr(windows_utils.platform, "version", lambda: "10.0.19041.1")
        assert windows_utils.get_windows_version() == (10, 0, 19041)

    def test_is_windows_theme_variants(self, monkeypatch):
        monkeypatch.setattr(windows_utils, "sys", SimpleNamespace(platform="linux"))
        assert windows_utils.is_windows_theme() is True
        monkeypatch.setattr(windows_utils, "sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(windows_utils, "winreg", None)
        assert windows_utils.is_windows_theme() is True

        fake_reg = SimpleNamespace(
            HKEY_CURRENT_USER=1,
            OpenKey=lambda *args: 42,
            QueryValueEx=lambda key, name: (0, 1),
            CloseKey=lambda key: None,
        )
        monkeypatch.setattr(windows_utils, "winreg", fake_reg)
        assert windows_utils.is_windows_theme() is True
        fake_reg.QueryValueEx = lambda key, name: (1, 1)
        assert windows_utils.is_windows_theme() is False
        fake_reg.QueryValueEx = lambda key, name: (_ for _ in ()).throw(OSError("нет ключа"))
        assert windows_utils.is_windows_theme() is True
        fake_reg.QueryValueEx = lambda key, name: (0, 1)
        fake_reg.CloseKey = lambda key: (_ for _ in ()).throw(OSError("не закрылось"))
        assert windows_utils.is_windows_theme() is True

    def test_dwm_set_variants(self, monkeypatch):
        monkeypatch.setattr(windows_utils, "sys", SimpleNamespace(platform="linux"))
        assert windows_utils._dwm_set(1, 2, 3) is False
        monkeypatch.setattr(windows_utils, "sys", SimpleNamespace(platform="win32"))
        monkeypatch.delattr(windows_utils.ctypes, "windll", raising=False)
        assert windows_utils._dwm_set(1, 2, 3) is False

        monkeypatch.setattr(
            windows_utils.ctypes, "windll",
            SimpleNamespace(dwmapi=SimpleNamespace(
                DwmSetWindowAttribute=lambda *args: (_ for _ in ()).throw(OSError("нет DWM")),
            )),
            raising=False,
        )
        assert windows_utils._dwm_set(1, 2, 3) is False
        monkeypatch.setattr(
            windows_utils.ctypes, "windll",
            SimpleNamespace(dwmapi=SimpleNamespace(DwmSetWindowAttribute=lambda *args: 0)),
            raising=False,
        )
        assert windows_utils._dwm_set(1, 2, 3) is True

    def test_title_bar_helpers(self, qapp, monkeypatch):
        monkeypatch.setattr(windows_utils, "sys", SimpleNamespace(platform="linux"))
        window = QWidget()
        assert windows_utils.set_title_bar_color(window, "#FFFFFF") is False
        assert windows_utils.set_title_bar_light_theme(window) is False

        monkeypatch.setattr(windows_utils, "sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(windows_utils, "get_windows_version", lambda: (10, 0, 19041))
        assert windows_utils.set_title_bar_color(window, "#FFFFFF") is False
        monkeypatch.setattr(windows_utils, "get_windows_version", lambda: (10, 0, 22621))
        seen = []
        monkeypatch.setattr(windows_utils, "_dwm_set", lambda hwnd, attr, value: seen.append((attr, value)) or True)
        assert windows_utils.set_title_bar_color(window, "#010203") is True
        assert seen[-1] == (35, 0x030201)
        assert windows_utils.set_title_bar_color(window, "bad") is False
        assert windows_utils.set_title_bar_light_theme(window, True) is True
        assert seen[-1] == (20, 0)
        assert windows_utils.set_title_bar_light_theme(window, False) is True
        assert seen[-1] == (20, 1)
        monkeypatch.setattr(windows_utils, "_dwm_set", lambda *args: False)
        assert windows_utils.set_title_bar_light_theme(window) is False
        window.deleteLater()

    def test_title_bar_helpers_bad_hwnd(self, monkeypatch):
        monkeypatch.setattr(windows_utils, "sys", SimpleNamespace(platform="win32"))

        class BadWindow:
            def winId(self):
                raise TypeError("нет hwnd")

        assert windows_utils.set_title_bar_color(BadWindow(), "#FFFFFF") is False
        assert windows_utils.set_title_bar_light_theme(BadWindow()) is False


class TestSmallWidgets:
    def test_button_row_sizes(self, qapp):
        from PySide6.QtWidgets import QPushButton

        row = button_row.ButtonRow()
        assert row.needed_width() == 0
        for text in ("a", "bb", "ccc"):
            row.add_button(QPushButton(text, row))
        width = row.needed_width()
        assert width > 0
        assert row.minimumSizeHint().width() >= width
        assert row.sizeHint().width() >= width
        row.deleteLater()

    def test_message_dialog_click(self, qapp):
        dialog = message_dialog.MessageDialog(
            None, "t", "line1\nline2",
            [("OK", "primary", "tooltip"), ("Cancel", "")], default_btn=5,
        )
        assert dialog.buttons[0].isDefault() is False
        assert dialog.buttons[1].isDefault() is True
        assert dialog.buttons[0].toolTip() == "tooltip"
        dialog.button_clicked(1)
        assert dialog.clicked_index == 1
        assert dialog.result() == int(QDialog.Accepted)
        dialog.close()

    def test_message_dialog_expands_to_buttons(self, qapp, monkeypatch):
        monkeypatch.setattr(message_dialog.ButtonRow, "needed_width", lambda self: 5000)
        # Qt расширяет окно внутри setMinimumWidth, поэтому ветка resize
        # достигается только если width() вернуть заведомо меньшим.
        monkeypatch.setattr(message_dialog.MessageDialog, "width", lambda self: 100)
        resized = []
        monkeypatch.setattr(
            message_dialog.MessageDialog, "resize",
            lambda self, w, h: resized.append((w, h)),
        )
        dialog = message_dialog.MessageDialog(None, "t", "x", [("OK", "")])
        assert resized[-1][0] == 5040
        assert dialog.minimumWidth() == 5040
        dialog.close()

    def test_screen_utils(self, qapp):
        window = QWidget()
        assert screen_utils.screen_of(window) is not None
        assert screen_utils.screen_of(None) is not None
        assert all(value > 0 for value in screen_utils.get_screen_size(window))
        assert all(value > 0 for value in screen_utils.get_window_size(window, 0.1, 0.1))
        screen_utils.center_window(window)
        screen_utils.place_window_on_screen(window, window, min_width=100, min_height=100)
        window.deleteLater()
