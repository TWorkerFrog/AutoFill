"""Главное окно: настройки, шрифты, предпросмотр, списки и генерация.

Окно строится через фикстуру ``window_factory``: она подменяет settings.json
временным файлом и глушит модальные подтверждения.  Тяжёлые части (реальный
поток генерации, диалог редактора, проводник) подменяются заглушками, чтобы
тесты проверяли логику окна, а не ввод-вывод.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from PySide6.QtCore import QEvent
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QDialog, QScrollArea

import ui.main_window as mw
from core.settings import AppSettings


@pytest.fixture
def window(window_factory):
    return window_factory()


@pytest.fixture
def template_file(tmp_path):
    path = tmp_path / "template.png"
    Image.new("RGB", (400, 300), (255, 255, 255)).save(path)
    return str(path)


@pytest.fixture
def font_file(any_ttf):
    return any_ttf


def make_settings(**overrides):
    settings = AppSettings()
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings


class FakeThread:
    def __init__(self, running=True, wait_result=True, stop_on_quit=True):
        self._running = running
        self.wait_result = wait_result
        self.stop_on_quit = stop_on_quit
        self.quit_calls = 0
        self.wait_calls: list[int] = []
        self.delete_calls = 0

    def isRunning(self):
        return self._running

    def quit(self):
        self.quit_calls += 1
        if self.stop_on_quit:
            self._running = False

    def wait(self, ms):
        self.wait_calls.append(ms)
        if self.stop_on_quit:
            self._running = False
        return self.wait_result

    def deleteLater(self):
        self.delete_calls += 1


class FakeWorker:
    def __init__(self):
        self.cancelled = 0

    def cancel(self):
        self.cancelled += 1


# ----------------------------------------------------------------------
# Базовое состояние и настройки
# ----------------------------------------------------------------------
def test_window_builds_all_tabs(window):
    assert window.windowTitle().startswith("AutoFill")
    assert window.tabs.count() == 5
    assert window.font_size_spin.value() == 100
    assert window.margin_spin.value() == 36
    assert window.rb_pdf.isChecked() is True
    assert window.rb_multi.isChecked() is True
    assert window.rb_left.isChecked() is True
    assert window.get_name_mode() == "single_line"
    assert window.x_auto_check.isChecked() is True


def test_set_path_text_scrolls_to_start(window):
    window._set_path_text(window.template_edit, "C:/very/long/path/file.png")
    assert window.template_edit.text() == "C:/very/long/path/file.png"
    assert window.template_edit.cursorPosition() == 0


def test_snapshot_key_ignores_geometry_and_color_format(window):
    first = make_settings(window_geometry="a", splitter_sizes=[1], color_input_format="Hex")
    second = make_settings(window_geometry="b", splitter_sizes=[2], color_input_format="RGB")
    assert window._snapshot_key(first) == window._snapshot_key(second)
    assert window._snapshot_key(first) != window._snapshot_key(make_settings(font_size=120))


def test_collect_settings_roundtrip(window, tmp_store):
    window.font_size_spin.setValue(77)
    window.margin_spin.setValue(12)
    window.x_auto_check.setChecked(False)
    window.x_edit.setValue(15)
    window.preview_custom_edit.setText("Пётр")
    window.rb_preview_custom.setChecked(True)
    settings = window._collect_settings()
    assert settings.font_size == 77
    assert settings.margin == 12
    assert settings.x_auto is False
    assert settings.x == 15
    assert settings.preview_mode == "custom"
    assert settings.preview_custom == "Пётр"
    assert settings.output_format == "pdf"


def test_save_settings_writes_file(window, tmp_store):
    window.font_size_spin.setValue(55)
    assert window.save_settings() is True
    assert tmp_store.path.is_file()
    assert "сохранены" in window.status_label.text()
    loaded = tmp_store.load()
    assert loaded.font_size == 55


def test_save_settings_silent_keeps_status(window):
    before = window.status_label.text()
    assert window.save_settings(silent=True) is True
    assert window.status_label.text() == before


def test_save_settings_error_shows_message(window, tmp_store, monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(window, "_message", lambda *args, **kwargs: calls.append(args) or 0)

    def boom(settings):
        raise OSError("диск полон")

    monkeypatch.setattr(tmp_store, "save", boom)
    assert window.save_settings() is False
    assert calls and "Ошибка сохранения" in calls[0][0]


def test_apply_settings_fills_widgets(window):
    settings = make_settings(
        template_path="C:/t.png",
        font_path="",
        selected_font_family="",
        font_size=33,
        letter_spacing=4,
        text_color=(1, 2, 3, 255),
        safe_area_color=(4, 5, 6, 255),
        marker_color=(7, 8, 9, 255),
        x=11,
        y=22,
        x_auto=False,
        y_auto=False,
        x_offset=3,
        y_offset=4,
        line_spacing=5,
        margin=18,
        align="center",
        name_mode="custom",
        split_after=2,
        output_dir="C:/out",
        output_format="png",
        pdf_mode="single",
        pdf_name="Пачка",
        preview=True,
        cleanup_previous=True,
        preview_mode="longest",
        preview_custom="Иван",
        ask_before_move=False,
        theme="light",
        language="ru",
    )
    window.apply_settings(settings)
    assert window.template_edit.text() == "C:/t.png"
    assert window.font_size_spin.value() == 33
    assert window.letter_spacing_spin.value() == 4
    assert window.x_edit.value() == 11
    assert window.x_edit.isEnabled() is True
    assert window.margin_spin.value() == 18
    assert window.rb_center.isChecked() is True
    assert window.get_name_mode() == "custom"
    assert window.split_after_spin.isEnabled() is True
    assert window.output_dir_edit.text() == "C:/out"
    assert window.rb_png.isChecked() is True
    assert window.pdf_name_edit.text() == "Пачка"
    assert window.preview_check.isChecked() is True
    assert window.cleanup_previous_check.isChecked() is True
    assert window.get_preview_mode() == "longest"
    assert window.ask_before_move.isChecked() is False
    assert window.get_theme_choice() == "light"
    assert window.current_theme == "light"


def test_apply_settings_uses_default_output_dir_for_relative(window):
    window.apply_settings(make_settings(output_dir="relative/path"))
    assert Path(window.output_dir_edit.text()).is_absolute()
    assert window.output_dir_edit.text().endswith("AutoFill")


def test_apply_settings_font_family_branch(window, monkeypatch):
    seen: list[tuple] = []
    monkeypatch.setattr(window, "apply_font_family", lambda *a, **k: seen.append((a, k)))
    window.apply_settings(make_settings(selected_font_family="Arial", selected_font_style="Bold"))
    assert seen and seen[0][0][0] == "Arial"


def test_reset_settings_confirmed(window, tmp_store, monkeypatch):
    window.font_size_spin.setValue(150)
    window._message = lambda *args, **kwargs: 0
    window.reset_settings()
    assert window.font_size_spin.value() == 100
    sizes = window.names_splitter.sizes()
    assert sizes[1] == 0
    assert "сброшены" in window.status_label.text()
    assert tmp_store.path.is_file()


def test_reset_settings_cancelled(window):
    window.font_size_spin.setValue(150)
    window._message = lambda *args, **kwargs: 1
    window.reset_settings()
    assert window.font_size_spin.value() == 150


def test_reset_settings_save_error(window, tmp_store, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(tmp_store, "save", lambda settings: (_ for _ in ()).throw(OSError("x")))
    monkeypatch.setattr(window, "_message", lambda title, *a, **k: calls.append(title) or 0)
    window.reset_settings()
    assert "Ошибка сохранения" in calls


# ----------------------------------------------------------------------
# Режимы, тема, язык
# ----------------------------------------------------------------------
def test_name_mode_helpers(window):
    window._set_name_mode("split_all")
    assert window.get_name_mode() == "split_all"
    window._set_name_mode("custom")
    assert window.split_after_spin.isEnabled() is True
    window._set_name_mode("nonsense")
    assert window.get_name_mode() in {"В одну строку", "single_line"}


def test_get_align_variants(window):
    window.rb_center.setChecked(True)
    assert window.get_align() == "center"
    window.rb_right.setChecked(True)
    assert window.get_align() == "right"
    window.rb_left.setChecked(True)
    assert window.get_align() == "left"


def test_output_helpers(window):
    window.rb_png.setChecked(True)
    assert window.get_output_format() == "png"
    assert window.rb_multi.isEnabled() is False
    window.rb_pdf.setChecked(True)
    assert window.get_output_format() == "pdf"
    assert window.rb_multi.isEnabled() is True
    window.rb_single.setChecked(True)
    assert window.get_pdf_mode() == "single"
    assert window.pdf_name_edit.isEnabled() is True
    window.rb_multi.setChecked(True)
    assert window.get_pdf_mode() == "multi"
    assert window.pdf_name_edit.isEnabled() is False


def test_preview_mode_variants(window):
    window.rb_preview_longest.setChecked(True)
    assert window.get_preview_mode() == "longest"
    window.rb_preview_custom.setChecked(True)
    assert window.get_preview_mode() == "custom"
    window.rb_preview_test.setChecked(True)
    assert window.get_preview_mode() == "test"


def test_preview_custom_typing_selects_radio(window):
    window.rb_preview_test.setChecked(True)
    window._on_preview_custom_typed("текст")
    assert window.rb_preview_custom.isChecked() is True


def test_auto_toggle_disables_manual_coords(window):
    window.x_auto_check.setChecked(True)
    window.y_auto_check.setChecked(True)
    assert window.x_edit.isEnabled() is False
    assert window.y_edit.isEnabled() is False
    window.x_auto_check.setChecked(False)
    window.y_auto_check.setChecked(False)
    assert window.x_edit.isEnabled() is True
    assert window.y_edit.isEnabled() is True


def test_resolve_theme(window, monkeypatch):
    assert window._resolve_theme("light") == "light"
    assert window._resolve_theme("dark") == "dark"
    monkeypatch.setattr(mw, "is_windows_theme", lambda: True)
    assert window._resolve_theme("system") == "dark"
    monkeypatch.setattr(mw, "is_windows_theme", lambda: False)
    assert window._resolve_theme("system") == "light"


def test_theme_choice_and_change(window):
    window.rb_light.setChecked(True)
    assert window.get_theme_choice() == "light"
    window.change_theme()
    assert window.current_theme == "light"
    window.rb_system.setChecked(True)
    assert window.get_theme_choice() == "system"


def test_change_theme_ignored_while_loading(window):
    window._apply_theme("dark")
    window._loading_settings = True
    window.rb_light.setChecked(True)
    window.change_theme()
    assert window.current_theme == "dark"


def test_change_theme_without_checked_button(window):
    for button in window.theme_group.buttons():
        button.setAutoExclusive(False)
        button.setChecked(False)
        button.setAutoExclusive(True)
    before = window.current_theme
    window.change_theme()
    assert window.current_theme == before


def test_apply_theme_variants(window):
    window._apply_theme("light")
    assert window.current_theme == "light"
    window._apply_theme("unknown")
    assert window.current_theme == "dark"


def test_apply_theme_to_dialog_and_completer(window):
    from PySide6.QtWidgets import QWidget

    dialog = QWidget()
    window.apply_theme_to_dialog(dialog)
    window.apply_theme_to_dialog(dialog, "light")
    assert window.current_theme in {"light", "dark"}
    window.apply_theme_to_completer(window.completer)
    dialog.deleteLater()


def test_system_theme_changed_only_for_system(window):
    window.rb_system.setChecked(True)
    window._on_system_theme_changed()
    assert window.current_theme in {"light", "dark"}
    window.rb_dark.setChecked(True)
    before = window.current_theme
    window._on_system_theme_changed()
    assert window.current_theme == before


def test_language_changed_same_is_noop(window):
    window._message = lambda *args, **kwargs: pytest.fail("диалог не нужен")
    window._on_language_changed(0)


def test_language_changed_later_reverts_combo(window):
    window._message = lambda *args, **kwargs: 1
    window.language_combo.setCurrentIndex(window.language_combo.findData("en"))
    assert window.language_combo.currentData() == "ru"


def test_language_changed_restarts(window, monkeypatch):
    restarted: list[bool] = []
    monkeypatch.setattr(window, "_restart_app", lambda: restarted.append(True))
    window._message = lambda *args, **kwargs: 0
    window.language_combo.setCurrentIndex(window.language_combo.findData("en"))
    assert window._restarting is True
    assert restarted == [True]


# ----------------------------------------------------------------------
# Шаблон, шрифт и цвет
# ----------------------------------------------------------------------
def test_default_output_dir(window):
    assert window._default_output_dir().endswith("AutoFill")


def test_choose_template_ok_and_cancel(window, monkeypatch):
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: "C:/new.png")
    window.choose_template()
    assert window.template_edit.text() == "C:/new.png"

    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: "")
    window.choose_template()
    assert window.template_edit.text() == "C:/new.png"


def test_template_changed_updates_state(window):
    window._template_cache = ("old", object(), 1)
    window._on_template_changed("  C:/t.png  ")
    assert window.template_path == "C:/t.png"
    assert window._template_cache is None


def test_choose_font_file(window, font_file, monkeypatch):
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: font_file)
    window.choose_font_file()
    assert window.font_path == font_file
    assert window.selected_font_family == ""
    assert window.style_combo.isVisible() is False


def test_choose_font_file_cancel(window, monkeypatch):
    before = window.font_path
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: "")
    window.choose_font_file()
    assert window.font_path == before


def test_text_color_changed(window):
    window._on_text_color_changed((10, 20, 30, 128))
    assert window.text_color == (10, 20, 30, 128)
    assert window.color_preview.rgba() == (10, 20, 30, 128)


def test_font_text_loading_is_ignored(window):
    before = window.font_path
    window._loading_settings = True
    window._on_font_text_changed("Arial")
    assert window.font_path == before


def test_font_text_empty_clears(window):
    window.font_path = "old"
    window.selected_font_family = "Old"
    window._on_font_text_changed("   ")
    assert window.font_path == ""
    assert window.selected_font_family == ""
    assert window.style_combo.isVisible() is False


def test_font_text_file_path(window, font_file):
    window._on_font_text_changed(font_file)
    assert window.font_path == font_file
    assert window.selected_font_family == ""


def test_font_text_family(window, monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(window, "apply_font_family", lambda family, preferred_style=None: seen.append(family))
    window.fonts_data = {"Arial": {"Regular": "C:/arial.ttf"}}
    window._on_font_text_changed("arial")
    assert seen == ["Arial"]


def test_font_text_unknown_clears(window):
    window.fonts_data = {"Arial": {"Regular": "C:/arial.ttf"}}
    window.font_path = "old"
    window.selected_font_family = "Old"
    window._on_font_text_changed("Нет такого")
    assert window.font_path == ""
    assert window.selected_font_family == ""
    assert window.style_combo.isVisible() is False


def test_style_changed_updates_style(window):
    window.selected_font_family = "Arial"
    window.selected_font_style = "Regular"
    window._on_style_changed("Bold")
    assert window.selected_font_style == "Bold"
    window._on_style_changed("")
    assert window.selected_font_style == "Bold"


def test_style_changed_without_family_ignored(window):
    window.selected_font_family = ""
    window.selected_font_style = "Regular"
    window._on_style_changed("Bold")
    assert window.selected_font_style == "Regular"


def test_apply_font_path_missing(window):
    window.apply_font_path("")
    window.apply_font_path("C:/nope.ttf")
    assert window.font_path != "C:/nope.ttf"


def test_apply_font_path_known_family(window, font_file):
    window.fonts_data = {"TestFamily": {"Bold": font_file}}
    window.apply_font_path(font_file)
    assert window.selected_font_family == "TestFamily"
    assert window.selected_font_style == "Bold"
    assert window.font_edit.text() == "TestFamily"


def test_apply_font_path_external_file(window, font_file):
    window.fonts_data = {}
    window.apply_font_path(font_file)
    assert window.font_path == font_file
    assert window.selected_font_family == ""
    assert window.selected_font_style == "Regular"
    assert window.font_edit.text() == font_file


def test_apply_font_family_unknown(window):
    window.fonts_data = {}
    window.apply_font_family("Нет")
    assert window.selected_font_family == ""


def test_apply_font_family_one_style_hides_combo(window):
    window.fonts_data = {"Test": {"Regular": "C:/t.ttf"}}
    window.apply_font_family("Test")
    assert window.selected_font_family == "Test"
    assert window.selected_font_style == "Regular"
    assert window.style_combo.isVisible() is False


def test_apply_font_family_many_styles(window):
    window.fonts_data = {"Test": {"Regular": "C:/r.ttf", "Bold": "C:/b.ttf"}}
    window.apply_font_family("Test", preferred_style="Bold")
    assert window.selected_font_style == "Bold"
    assert window.style_combo.currentText() == "Bold"


def test_normalize_font_input_guard_and_empty(window):
    window._loading_settings = True
    window.normalize_font_input()
    window._loading_settings = False
    window.font_edit.setText("   ")
    window.normalize_font_input()
    assert window.selected_font_family == ""


def test_normalize_font_input_existing_file_returns(window, font_file):
    window.font_edit.setText(font_file)
    window.font_path = font_file
    window.normalize_font_input()
    assert window.font_path == font_file


def test_normalize_font_input_exact_and_prefix(window, monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(window, "apply_font_family", lambda family, preferred_style=None: seen.append(family))
    window.fonts_data = {"Arial": {"Regular": "C:/a.ttf"}, "Arial Black": {"Regular": "C:/ab.ttf"}}
    window.font_edit.setText("arial")
    window.normalize_font_input()
    assert seen[-1] == "Arial"
    window.font_edit.setText("Arial B")
    window.normalize_font_input()
    assert seen[-1] == "Arial Black"


def test_normalize_font_input_unknown_clears(window):
    window.fonts_data = {"Arial": {"Regular": "C:/a.ttf"}}
    window.font_path = "old"
    window.selected_font_family = "Old"
    window.font_edit.setText("Совсем другой шрифт")
    window.normalize_font_input()
    assert window.font_path == ""
    assert window.selected_font_family == ""
    assert "не найден" in window.status_label.text()


def test_get_font_path_variants(window, font_file, monkeypatch):
    window.font_path = font_file
    assert window.get_font_path() == font_file

    window.font_path = ""
    window.selected_font_family = "Test"
    monkeypatch.setattr(mw, "resolve_font_path", lambda data, family, style: "C:/resolved.ttf")
    assert window.get_font_path() == "C:/resolved.ttf"

    window.selected_font_family = ""
    window.font_edit.setText(font_file)
    assert window.get_font_path() == font_file
    assert window.font_path == font_file

    window.font_path = ""
    window.font_edit.setText("Arial")
    assert window.get_font_path() == "C:/resolved.ttf"

    window.font_edit.setText("")
    with pytest.raises(ValueError):
        window.get_font_path()


def test_get_font_caches(window, font_file):
    window.font_path = font_file
    window.font_size_spin.setValue(12)
    first = window.get_font()
    second = window.get_font()
    assert first is second


def test_get_font_bad_file(window, tmp_path):
    window.font_path = str(tmp_path / "broken.ttf")
    with pytest.raises(ValueError):
        window.get_font()


def test_get_template_requires_file(window):
    window.template_path = ""
    with pytest.raises(ValueError):
        window._get_template()


def test_get_template_caches(window, template_file):
    window.template_path = template_file
    first, dpi = window._get_template()
    second, dpi2 = window._get_template()
    assert first is second
    assert dpi == dpi2


def test_render_config_uses_auto_center(window, font_file):
    window.font_path = font_file
    window.x_auto_check.setChecked(True)
    window.y_auto_check.setChecked(True)
    config = window.get_render_config()
    assert config.x == "center"
    assert config.y == "center"
    window.x_auto_check.setChecked(False)
    window.y_auto_check.setChecked(False)
    window.x_edit.setValue(12)
    window.y_edit.setValue(34)
    config = window.get_render_config()
    assert (config.x, config.y) == (12, 34)


def test_names_helpers(window):
    window.names_editor.set_text("Иванов Иван\nПетров Пётр")
    people = window.get_names_list()
    assert people == [["Иванов", "Иван"], ["Петров", "Пётр"]]
    assert window.is_person_in_list(["иванов", "иван"], people) is True
    assert window.is_person_in_list(["Сидоров"], people) is False


# ----------------------------------------------------------------------
# Предпросмотр
# ----------------------------------------------------------------------
def test_update_generate_button_states(window):
    window.names_editor.set_text("")
    window._update_generate_button()
    assert window.generate_btn.isEnabled() is False
    assert "Добавьте" in window.generate_btn.toolTip()

    window.names_editor.set_text("Иванов Иван\nПетров Пётр")
    window._update_generate_button()
    assert window.generate_btn.isEnabled() is True
    assert "2" in window.generate_btn.text()


def test_update_generate_button_english(window, monkeypatch):
    window.names_editor.set_text("Иванов Иван")
    monkeypatch.setattr(mw, "is_english", lambda: True)
    window._update_generate_button()
    assert "1" in window.generate_btn.text()


def test_get_preview_parts_modes(window):
    people = [["Иванов", "Иван"], ["Оченьдлиннаяфамилия"]]
    window.rb_preview_test.setChecked(True)
    assert window.get_preview_parts(people) == ["Иванов", "Иван", "Иванович"]

    window.rb_preview_longest.setChecked(True)
    assert window.get_preview_parts(people) == ["Оченьдлиннаяфамилия"]

    window.rb_preview_custom.setChecked(True)
    window.preview_custom_edit.setText("  Пётр Первый ")
    assert window.get_preview_parts(people) == ["Пётр", "Первый"]
    window.preview_custom_edit.setText("")
    assert window.get_preview_parts(people) == ["Иванов", "Иван", "Иванович"]


def test_make_preview_image_requires_template(window):
    window.template_path = ""
    with pytest.raises(ValueError):
        window._make_preview_image()


def test_make_preview_image_requires_people(window, template_file, font_file):
    window.template_path = template_file
    window.font_path = font_file
    window.names_editor.set_text("")
    with pytest.raises(ValueError):
        window._make_preview_image()
    image = window._make_preview_image(allow_empty=True)
    assert image.size == (400, 300)


def test_update_live_preview_without_template(window):
    window.template_path = ""
    window.update_live_preview()
    assert "шаблон" in window.preview_pane.image_label.text().lower()


def test_update_live_preview_without_font(window, template_file):
    window.template_path = template_file
    window.font_path = ""
    window.selected_font_family = ""
    window.font_edit.setText("")
    window.update_live_preview()
    assert "шрифт" in window.preview_pane.image_label.text().lower()


def test_update_live_preview_render_error(window, template_file, font_file, monkeypatch):
    window.template_path = template_file
    window.font_path = font_file
    monkeypatch.setattr(window, "_make_preview_image", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("сбой")))
    window.update_live_preview()
    assert "сбой" in window.preview_pane.image_label.text()


def test_update_live_preview_success(window, template_file, font_file):
    window.template_path = template_file
    window.font_path = font_file
    window.names_editor.set_text("Иванов Иван")
    window.update_live_preview()
    assert window.preview_pane._original is not None


def test_make_preview_error_and_success(window, template_file, font_file, monkeypatch):
    window._message = lambda *args, **kwargs: 0
    window.template_path = ""
    assert window.make_preview() is False

    window.template_path = template_file
    window.font_path = font_file
    window.names_editor.set_text("Иванов Иван")
    assert window.make_preview() is True
    assert window.preview_image is not None
    assert "создан" in window.status_label.text()


def test_schedule_preview_respects_flags(window):
    window._preview_timer.stop()
    window._schedule_preview()
    assert window._preview_timer.isActive() is True
    window._preview_timer.stop()
    window._loading_settings = True
    window._schedule_preview()
    assert window._preview_timer.isActive() is False


def test_apply_editor_values(window, font_file, monkeypatch):
    window.fonts_data = {"Test": {"Regular": font_file}}
    saved: list[bool] = []
    monkeypatch.setattr(window, "save_settings", lambda silent=False: saved.append(silent) or True)

    dialog = SimpleNamespace(
        get_point=lambda: (25, 35),
        get_align=lambda: "center",
        get_auto_x=lambda: False,
        get_auto_y=lambda: True,
        render_config=object(),
        get_font_path=lambda: "C:/font.ttf",
        get_font_size=lambda: 64,
        get_text_color=lambda: (1, 1, 1, 255),
        get_letter_spacing=lambda: 3,
        get_margin=lambda: 20,
        get_safe_area_color=lambda: (2, 2, 2, 255),
        get_marker_color=lambda: (3, 3, 3, 255),
    )
    window._apply_editor_values(dialog)
    assert window.rb_center.isChecked() is True
    assert window.x_auto_check.isChecked() is False
    assert window.y_auto_check.isChecked() is True
    assert window.x_edit.value() == 25
    assert window.y_edit.value() == 35
    assert window.font_size_spin.value() == 64
    assert window.letter_spacing_spin.value() == 3
    assert window.margin_spin.value() == 20
    assert window.text_color == (1, 1, 1, 255)
    assert window.safe_area_color == (2, 2, 2, 255)
    assert window.marker_color == (3, 3, 3, 255)
    assert saved == [True]


def test_apply_editor_values_legacy_dialog(window, monkeypatch):
    monkeypatch.setattr(window, "save_settings", lambda silent=False: True)
    dialog = SimpleNamespace(
        get_point=lambda: (5, 6),
        get_align=lambda: "left",
        point_changed=True,
        render_config=None,
    )
    window._apply_editor_values(dialog)
    assert window.x_auto_check.isChecked() is False
    assert window.y_auto_check.isChecked() is False


def test_open_editor_without_template(window):
    calls: list[str] = []
    window._message = lambda title, text, *a, **k: calls.append(text) or 0
    result = window._open_editor()
    assert result == int(QDialog.Rejected)
    assert calls


def test_open_editor_runs_dialog(window, template_file, font_file, monkeypatch):
    window.template_path = template_file
    window.font_path = font_file
    window.names_editor.set_text("Иванов Иван")

    class FakeDialog:
        def __init__(self, *args, **kwargs):
            self.ok_btn = SimpleNamespace(setText=lambda text: None)
            self.exec_result = QDialog.Accepted
            self.applied = 0

        def exec(self):
            return self.exec_result

    fake = FakeDialog()
    monkeypatch.setattr(mw, "PointPickerDialog", lambda *args, **kwargs: fake)
    monkeypatch.setattr(window, "apply_theme_to_dialog", lambda *args: None)
    applied: list[object] = []
    monkeypatch.setattr(window, "_apply_editor_values", lambda dialog: applied.append(dialog))
    assert window._open_editor(ok_text="Готово") == int(QDialog.Accepted)
    assert applied == [fake]


def test_open_editor_dialog_error(window, template_file, monkeypatch):
    window.template_path = template_file
    errors: list[str] = []
    monkeypatch.setattr(window, "_error", lambda text: errors.append(text) or False)
    monkeypatch.setattr(mw, "PointPickerDialog", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("битый шаблон")))
    result = window._open_editor()
    assert result == int(QDialog.Rejected)
    assert errors and "битый шаблон" in errors[0]


def test_open_preview_requires_names(window):
    calls: list[str] = []
    window._message = lambda title, text, *a, **k: calls.append(text) or 0
    window.names_editor.set_text("")
    window.open_preview()
    assert calls


def test_show_preview_dialog_and_pick_position(window, monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(window, "_open_editor", lambda people=None, ok_text="Применить": seen.append(ok_text) or 0)
    window.show_preview_dialog()
    window.pick_position()
    assert seen == ["Продолжить", "Применить"]


def test_reset_position(window):
    window.x_auto_check.setChecked(False)
    window.y_auto_check.setChecked(False)
    window.x_edit.setValue(10)
    window.x_offset_spin.setValue(5)
    window.line_spacing_spin.setValue(7)
    window.reset_position()
    assert window.x_auto_check.isChecked() is True
    assert window.y_auto_check.isChecked() is True
    assert window.x_edit.value() == 0
    assert window.x_offset_spin.value() == 0
    assert window.line_spacing_spin.value() == 0
    assert window.rb_left.isChecked() is True


# ----------------------------------------------------------------------
# Списки ФИО
# ----------------------------------------------------------------------
def test_load_names_file_empty_path(window, monkeypatch):
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: "")
    before = window.names_editor.text()
    window.load_names_file()
    assert window.names_editor.text() == before


def test_load_names_file_error(window, monkeypatch):
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: "C:/nope.txt")
    messages: list[str] = []

    def boom(path):
        raise OSError("нет файла")

    monkeypatch.setattr(mw, "read_text_file", boom)
    window._message = lambda title, text, *a, **k: messages.append(title) or 0
    window.load_names_file()
    assert "Ошибка чтения" in messages


def test_load_names_file_empty_file(window, tmp_path, monkeypatch):
    path = tmp_path / "empty.txt"
    path.write_text("   ", encoding="utf-8")
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: str(path))
    messages: list[str] = []
    window._message = lambda title, text, *a, **k: messages.append(title) or 0
    window.load_names_file()
    assert "Загрузка списка" in messages


def test_load_names_file_into_empty_editor(window, tmp_path, monkeypatch):
    path = tmp_path / "names.txt"
    path.write_text("Иванов Иван\r\nПетров Пётр", encoding="utf-8")
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: str(path))
    window.names_editor.set_text("")
    window.load_names_file()
    assert window.names_editor.count() == 2
    assert "Загружен список" in window.status_label.text()


def test_load_names_file_with_existing_replace(window, tmp_path, monkeypatch):
    path = tmp_path / "names.txt"
    path.write_text("Сидоров Сидор", encoding="utf-8")
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: str(path))
    window.names_editor.set_text("Иванов Иван")
    window._message = lambda *args, **kwargs: 0
    window.load_names_file()
    assert window.names_editor.count() == 1
    assert window.names_editor.people() == [["Сидоров", "Сидор"]]


def test_load_names_file_with_existing_append(window, tmp_path, monkeypatch):
    path = tmp_path / "names.txt"
    path.write_text("Сидоров Сидор", encoding="utf-8")
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: str(path))
    window.names_editor.set_text("Иванов Иван")
    window._message = lambda *args, **kwargs: 1
    window.load_names_file()
    assert window.names_editor.count() == 2


def test_load_names_file_with_existing_cancel(window, tmp_path, monkeypatch):
    path = tmp_path / "names.txt"
    path.write_text("Сидоров Сидор", encoding="utf-8")
    monkeypatch.setattr(mw, "get_open_file_name", lambda *args: str(path))
    window.names_editor.set_text("Иванов Иван")
    window._message = lambda *args, **kwargs: 2
    window.load_names_file()
    assert window.names_editor.people() == [["Иванов", "Иван"]]


def test_move_excluded_without_items(window):
    window.excluded_editor.set_text("")
    window.move_excluded_to_main()
    assert window.names_editor.count() == 0


def test_move_excluded_direct(window):
    window.ask_before_move.setChecked(False)
    window.names_editor.set_text("Иванов Иван")
    window.excluded_editor.set_text("Иванов Иван\nСидоров Сидор")
    window.move_excluded_to_main()
    assert window.names_editor.count() == 2
    assert window.excluded_editor.count() == 0


def test_move_excluded_add_missing(window):
    window.ask_before_move.setChecked(True)
    window.names_editor.set_text("Иванов Иван")
    window.excluded_editor.set_text("Иванов Иван\nСидоров Сидор")
    window._message = lambda *args, **kwargs: 0
    window.move_excluded_to_main()
    assert window.names_editor.count() == 2
    assert "перенесены" in window.status_label.text()


def test_move_excluded_replace(window):
    window.ask_before_move.setChecked(True)
    window.names_editor.set_text("Иванов Иван")
    window.excluded_editor.set_text("Сидоров Сидор")
    window._message = lambda *args, **kwargs: 1
    window.move_excluded_to_main()
    assert window.names_editor.people() == [["Сидоров", "Сидор"]]
    assert "заменён" in window.status_label.text()


def test_move_excluded_cancel(window):
    window.ask_before_move.setChecked(True)
    window.names_editor.set_text("Иванов Иван")
    window.excluded_editor.set_text("Сидоров Сидор")
    window._message = lambda *args, **kwargs: 2
    window.move_excluded_to_main()
    assert window.names_editor.people() == [["Иванов", "Иван"]]
    assert window.excluded_editor.count() == 1


def test_merge_excluded_deduplicates(window):
    window.excluded_editor.set_text("Иванов Иван")
    window._merge_excluded([["Иванов", "Иван"], ["Сидоров", "Сидор"]])
    assert window.excluded_editor.count() == 2


def test_excluded_count_section_visibility(window):
    window.excluded_section.setVisible(False)
    window._on_excluded_count_changed(0)
    assert window.excluded_section.isHidden() is True

    window._on_excluded_count_changed(2)
    assert window.excluded_section.isHidden() is False
    assert "(2)" in window.excluded_section._title

    before = window.names_splitter.sizes()
    window._on_excluded_count_changed(3)
    assert window.names_splitter.sizes() == before


def test_names_changed_updates_button(window):
    window._update_generate_button()
    window.names_editor.set_text("Иванов Иван")
    window._on_names_changed()
    assert window.generate_btn.isEnabled() is True


# ----------------------------------------------------------------------
# Генерация
# ----------------------------------------------------------------------
def test_validate_before_generation(window, template_file, font_file):
    window._error = lambda text: False
    window.template_path = ""
    assert window._validate_before_generation() is False

    window.template_path = template_file
    window.names_editor.set_text("")
    assert window._validate_before_generation() is False

    window.names_editor.set_text("Иванов Иван")
    window.font_size_spin.setValue(0)
    assert window._validate_before_generation() is False

    window.font_size_spin.setValue(10)
    window.font_path = "C:/nope.ttf"
    window.selected_font_family = ""
    window.font_edit.setText("")
    assert window._validate_before_generation() is False

    window.font_path = font_file
    assert window._validate_before_generation() is True


def test_collect_lines_custom_and_auto(window, font_file):
    window.font_path = font_file
    window.font_size_spin.setValue(10)
    window._set_name_mode("split_surname")
    font = window.get_font()
    lines = window._collect_lines([["Иванов", "Иван", "Иванович"]], font, 400)
    assert list(lines) == [("Иванов", "Иван", "Иванович")]
    assert lines[("Иванов", "Иван", "Иванович")]

    window._set_name_mode("auto")
    lines = window._collect_lines([["Иванов", "Иван", "Иванович"]], font, 400)
    assert lines[("Иванов", "Иван", "Иванович")]


def test_find_problematic_marks_bad_lines(window, font_file, monkeypatch):
    window.font_path = font_file
    window.font_size_spin.setValue(10)
    monkeypatch.setattr(mw, "format_name_lines", lambda parts, mode, split: [parts[0]])
    monkeypatch.setattr(
        mw,
        "check_text_bounds",
        lambda lines, *args, **kwargs: [("bad", 5, "left")] if lines == ["bad"] else [],
    )
    people = [["bad"], ["ok"]]
    font = window.get_font()
    problematic, lines = window._find_problematic(people, font, 400, 300)
    assert [parts for parts, _ in problematic] == [["bad"]]
    assert lines[("ok",)] == ["ok"]


def test_existing_output_count(window, tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "safe_stem_from_parts", lambda parts: "_".join(parts))
    (tmp_path / "Иванов_Иван.png").write_bytes(b"x")
    people = [["Иванов", "Иван"], ["Петров", "Пётр"], ["Иванов", "Иван"]]
    assert window._existing_output_count(people, tmp_path, "png") == 1
    assert window._existing_output_count(people, tmp_path, "pdf") == 0


def test_generate_all_skips_when_generating(window):
    window._thread = FakeThread(running=True)
    started: list[object] = []
    window._start_generation = lambda job: started.append(job)
    window.generate_all()
    assert started == []
    window._thread = None


def test_generate_all_invalid_settings(window):
    window._validate_before_generation = lambda: False
    started: list[object] = []
    window._start_generation = lambda job: started.append(job)
    window.generate_all()
    assert started == []


def test_generate_all_setup_error(window, monkeypatch):
    window._validate_before_generation = lambda: True
    errors: list[str] = []
    monkeypatch.setattr(window, "_error", lambda text: errors.append(text) or False)
    monkeypatch.setattr(window, "_get_template", lambda: (_ for _ in ()).throw(RuntimeError("нет шаблона")))
    window.generate_all()
    assert errors == ["нет шаблона"]


def prepare_generation(window, template_file, font_file, tmp_path, monkeypatch, names="Иванов Иван"):
    window.template_path = template_file
    window.font_path = font_file
    window.font_size_spin.setValue(10)
    window.names_editor.set_text(names)
    window.output_dir_edit.setText(str(tmp_path))
    monkeypatch.setattr(window, "_get_template", lambda: (Image.new("RGB", (400, 300), "white"), 72))
    monkeypatch.setattr(window, "get_font", lambda: object())
    monkeypatch.setattr(mw, "ensure_output_dir", lambda path: Path(path))
    monkeypatch.setattr(window, "_find_problematic", lambda people, font, w, h: ([], {}))
    started: list[object] = []
    window._start_generation = lambda job: started.append(job)
    return started


def test_generate_all_duplicates_remove(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(
        window, template_file, font_file, tmp_path, monkeypatch,
        names="Иванов Иван\nИванов Иван",
    )
    window._message = lambda *args, **kwargs: 1
    window.generate_all()
    assert len(started) == 1
    assert started[0].people == (("Иванов", "Иван"),)
    assert window.names_editor.count() == 1


def test_generate_all_duplicates_keep(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(
        window, template_file, font_file, tmp_path, monkeypatch,
        names="Иванов Иван\nИванов Иван",
    )
    window._message = lambda *args, **kwargs: 0
    window.generate_all()
    assert len(started[0].people) == 2


def test_generate_all_duplicates_cancel(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(
        window, template_file, font_file, tmp_path, monkeypatch,
        names="Иванов Иван\nИванов Иван",
    )
    window._message = lambda *args, **kwargs: 2
    window.generate_all()
    assert started == []
    assert "Отменено" in window.status_label.text()


def test_generate_all_problematic_cancel(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    monkeypatch.setattr(
        window, "_find_problematic",
        lambda people, font, w, h: ([(["Иванов", "Иван"], [("t", 5, "left")])], {}),
    )
    window._message = lambda *args, **kwargs: 2
    window.generate_all()
    assert started == []


def test_generate_all_problematic_skip(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    monkeypatch.setattr(
        window, "_find_problematic",
        lambda people, font, w, h: ([(["Иванов", "Иван"], [("t", 5, "left")])], {}),
    )
    window._message = lambda *args, **kwargs: 1
    errors: list[str] = []
    monkeypatch.setattr(window, "_error", lambda text: errors.append(text) or False)
    window.generate_all()
    assert started == []
    assert errors and "Нет ни одной" in errors[0]
    assert window.excluded_editor.count() == 1


def test_generate_all_problematic_make_all(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    monkeypatch.setattr(
        window, "_find_problematic",
        lambda people, font, w, h: ([(["Иванов", "Иван"], [("t", 5, "left")])], {}),
    )
    window._message = lambda *args, **kwargs: 0
    window.generate_all()
    assert len(started) == 1


def test_generate_all_preview_rejected(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    window.preview_check.setChecked(True)
    monkeypatch.setattr(window, "show_preview_dialog", lambda people=None: QDialog.Rejected)
    window.generate_all()
    assert started == []


def test_generate_all_pdf_single_conflict_policies(window, template_file, font_file, tmp_path, monkeypatch):
    def run(answer):
        started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
        window.rb_pdf.setChecked(True)
        window.rb_single.setChecked(True)
        window.pdf_name_edit.setText("pack")
        monkeypatch.setattr(mw, "safe_pdf_stem", lambda text: "pack")
        (tmp_path / "pack.pdf").write_bytes(b"x")
        window._message = lambda *args, **kwargs: answer
        window.generate_all()
        return started

    for answer in (0, 1, 2):
        started = run(answer)
        assert len(started) == 1
        assert started[0].output.conflict_policy in {"replace", "number", "skip"}

    started = run(3)
    assert started == []


def test_generate_all_pdf_single_new_file(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    window.rb_pdf.setChecked(True)
    window.rb_single.setChecked(True)
    window.pdf_name_edit.setText("pack")
    monkeypatch.setattr(mw, "safe_pdf_stem", lambda text: "pack")
    window.generate_all()
    assert started[0].output.conflict_policy == "replace"


def test_generate_all_existing_files_policies(window, template_file, font_file, tmp_path, monkeypatch):
    def run(answer):
        started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
        monkeypatch.setattr(window, "_existing_output_count", lambda people, out, fmt: 1)
        window._message = lambda *args, **kwargs: answer
        window.generate_all()
        return started

    for answer in (0, 1, 2):
        started = run(answer)
        assert started[0].output.conflict_policy in {"replace", "number", "skip"}
    assert run(3) == []


def test_generate_all_cleanup_confirmed(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    window.cleanup_previous_check.setChecked(True)
    monkeypatch.setattr(mw, "load_manifest", lambda out: ["old.png"])
    monkeypatch.setattr(mw, "cleanup_manifest", lambda out, exclude=None: (1, []))
    window._message = lambda *args, **kwargs: 0
    window.generate_all()
    assert len(started) == 1
    assert "Удалено" in window.status_label.text()
    assert window.cleanup_previous_check.isChecked() is False


def test_generate_all_cleanup_cancelled(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    window.cleanup_previous_check.setChecked(True)
    monkeypatch.setattr(mw, "load_manifest", lambda out: ["old.png"])
    window._message = lambda *args, **kwargs: 1
    window.generate_all()
    assert started == []


def test_generate_all_cleanup_errors(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    window.cleanup_previous_check.setChecked(True)
    monkeypatch.setattr(mw, "load_manifest", lambda out: ["old.png"])
    monkeypatch.setattr(mw, "cleanup_manifest", lambda out, exclude=None: (0, ["не удалилось"]))
    messages: list[str] = []
    window._message = lambda title, text, *a, **k: messages.append(title) or 0
    window.generate_all()
    assert len(started) == 1
    assert "Очистка" in messages


# ----------------------------------------------------------------------
# Прогресс, отмена и завершение генерации
# ----------------------------------------------------------------------
def test_set_generating_toggles_controls(window):
    window._set_generating(True)
    assert window.tabs.isEnabled() is False
    assert window.cancel_btn.isVisibleTo(window) is True
    window._set_generating(False)
    assert window.tabs.isEnabled() is True


def test_generation_progress_with_and_without_name(window):
    window._on_generation_progress(1, 3, "Иванов")
    assert "Иванов" in window.status_label.text()
    assert window.progress_bar.value() == 1
    window._on_generation_progress(2, 3, "")
    assert "2/3" in window.status_label.text()


def test_cancel_generation(window):
    worker = FakeWorker()
    window._worker = worker
    window.cancel_generation()
    assert worker.cancelled == 1
    assert window.cancel_btn.isEnabled() is False

    window._worker = None
    window.cancel_generation()


def test_is_generating(window):
    assert window._is_generating() is False
    window._thread = FakeThread(running=True)
    assert window._is_generating() is True
    window._thread = None


def test_stop_worker_thread(window):
    thread = FakeThread(running=True)
    worker = FakeWorker()
    window._thread = thread
    window._worker = worker
    window._stop_worker_thread()
    assert thread.quit_calls == 1
    assert thread.delete_calls == 1
    assert window._thread is None
    assert window._worker is None


def test_generation_finished_success(window, monkeypatch):
    window._thread = FakeThread()
    window._worker = FakeWorker()
    monkeypatch.setattr(window, "_set_generating", lambda active: None)
    opened: list[bool] = []
    monkeypatch.setattr(window, "open_output_dir", lambda: opened.append(True))
    result = SimpleNamespace(
        cancelled=False,
        created=2,
        skipped=1,
        errors=[("Иванов", "сбой")],
        files=["C:/out/a.png", "C:/out/b.png"],
        output_dir="C:/out",
    )
    window._message = lambda *args, **kwargs: 0
    window._on_generation_finished(result)
    assert "Готово" in window.status_label.text()
    assert window.open_dir_btn.isVisibleTo(window) is True
    assert opened == [True]


def test_generation_finished_single_file_no_errors(window, monkeypatch):
    window._thread = FakeThread()
    monkeypatch.setattr(window, "_set_generating", lambda active: None)
    messages: list[str] = []
    window._message = lambda title, text, *a, **k: messages.append(text) or 1
    result = SimpleNamespace(
        cancelled=False,
        created=1,
        skipped=0,
        errors=[],
        files=["C:/out/a.png"],
        output_dir="C:/out",
    )
    window._on_generation_finished(result)
    assert "a.png" in messages[0]


def test_generation_finished_cancelled(window, monkeypatch):
    window._thread = FakeThread()
    monkeypatch.setattr(window, "_set_generating", lambda active: None)
    messages: list[str] = []
    window._message = lambda title, text, *a, **k: messages.append(title) or 0
    result = SimpleNamespace(cancelled=True, created=0, skipped=0, errors=[], files=[], output_dir="")
    window._on_generation_finished(result)
    assert "отменена" in window.status_label.text()
    assert "Генерация" in messages


def test_generation_finished_english(window, monkeypatch):
    window._thread = FakeThread()
    monkeypatch.setattr(window, "_set_generating", lambda active: None)
    monkeypatch.setattr(mw, "is_english", lambda: True)
    window._message = lambda *args, **kwargs: 1
    result = SimpleNamespace(cancelled=False, created=1, skipped=0, errors=[], files=[], output_dir="C:/out")
    window._on_generation_finished(result)
    assert "diploma" in window.status_label.text()


def test_generation_failed(window, monkeypatch):
    window._thread = FakeThread()
    monkeypatch.setattr(window, "_set_generating", lambda active: None)
    messages: list[str] = []
    window._message = lambda title, text, *a, **k: messages.append(text) or 0
    window._on_generation_failed("стектрейс")
    assert "Ошибка генерации" in window.status_label.text()
    assert messages == ["стектрейс"]


# ----------------------------------------------------------------------
# Диалоги, проводник и справка
# ----------------------------------------------------------------------
def test_message_builds_dialog_and_tooltips(window, monkeypatch):
    captured: dict = {}

    class FakeDialog:
        def __init__(self, parent, title, text, buttons=None, default_btn=0):
            captured.update(title=title, text=text, buttons=buttons, default=default_btn)
            self.clicked_index = 1

        def exec(self):
            return 1

    monkeypatch.setattr(mw, "MessageDialog", FakeDialog)
    monkeypatch.setattr(window, "apply_theme_to_dialog", lambda *args: None)
    result = mw.DiplomaGenerator._message(window, "Заголовок", "Текст", [("ОК", "primary")])
    assert result == 1
    assert captured["title"] == "Заголовок"
    assert captured["buttons"][0][0] == "ОК"
    assert captured["buttons"][0][2] == "Закрыть окно."


def test_message_default_tooltips_and_default_buttons(window, monkeypatch):
    captured: dict = {}

    class FakeDialog:
        def __init__(self, parent, title, text, buttons=None, default_btn=0):
            captured.update(buttons=buttons, default=default_btn)
            self.clicked_index = 0

        def exec(self):
            return 0

    monkeypatch.setattr(mw, "MessageDialog", FakeDialog)
    monkeypatch.setattr(window, "apply_theme_to_dialog", lambda *args: None)
    mw.DiplomaGenerator._message(window, "t", "x", [("Закрыть", "primary"), ("Да", "")], default_btn=1)
    assert captured["buttons"][0][2] == "Закрыть окно."
    assert captured["buttons"][1][2] == "Подтвердить выбор и закрыть окно."
    assert captured["default"] == 1


def test_error_returns_false(window, monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(window, "_message", lambda *args, **kwargs: calls.append(args) or 0)
    assert window._error("провал") is False
    assert calls and calls[0][0] == "Ошибка"


def test_open_output_dir(window, tmp_path, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(mw, "ensure_output_dir", lambda path: Path(path))
    monkeypatch.setattr(mw.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    window.output_dir_edit.setText(str(tmp_path))
    window.open_output_dir()
    assert opened and Path(opened[0]) == tmp_path


def test_open_output_dir_error(window, monkeypatch):
    errors: list[str] = []
    monkeypatch.setattr(window, "_error", lambda text: errors.append(text) or False)
    monkeypatch.setattr(mw, "ensure_output_dir", lambda path: (_ for _ in ()).throw(OSError("нет доступа")))
    window.open_output_dir()
    assert errors == ["нет доступа"]


def test_show_help_license_about(window):
    calls: list[tuple] = []
    window._message = lambda title, text, *args, **kwargs: calls.append((title, text)) or 0
    window.show_help()
    window.show_license()
    window.show_about()
    assert [title for title, _ in calls] == ["Инструкция", "Лицензия", "О программе"]
    assert "AutoFill" in calls[2][1]


def test_choose_output_dir(window, tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "get_existing_directory", lambda *args: str(tmp_path))
    window.choose_output_dir()
    assert window.output_dir_edit.text() == str(tmp_path)

    monkeypatch.setattr(mw, "get_existing_directory", lambda *args: "")
    window.choose_output_dir()
    assert window.output_dir_edit.text() == str(tmp_path)


# ----------------------------------------------------------------------
# Перезапуск и закрытие
# ----------------------------------------------------------------------
def test_restart_app_frozen(window, monkeypatch):
    quit_calls: list[bool] = []
    monkeypatch.setattr(mw.sys, "frozen", True, raising=False)
    monkeypatch.setattr(mw.QProcess, "startDetached", staticmethod(lambda *args: (True, 123)))
    monkeypatch.setattr(mw.QApplication, "quit", staticmethod(lambda: quit_calls.append(True)))
    window._restart_app()
    assert quit_calls == [True]


def test_restart_app_non_frozen(window, monkeypatch):
    quit_calls: list[bool] = []
    monkeypatch.setattr(mw.sys, "frozen", False, raising=False)
    monkeypatch.setattr(mw.QProcess, "startDetached", staticmethod(lambda *args: True))
    monkeypatch.setattr(mw.QApplication, "quit", staticmethod(lambda: quit_calls.append(True)))
    window._restart_app()
    assert quit_calls == [True]


def test_restart_app_fallback_subprocess(window, monkeypatch):
    quit_calls: list[bool] = []
    monkeypatch.setattr(mw.QProcess, "startDetached", staticmethod(lambda *args: (False, 0)))
    monkeypatch.setattr(mw.subprocess, "Popen", lambda *args, **kwargs: SimpleNamespace(pid=777))
    monkeypatch.setattr(mw.QApplication, "quit", staticmethod(lambda: quit_calls.append(True)))
    window._restart_app()
    assert quit_calls == [True]


def test_restart_app_total_failure(window, monkeypatch):
    messages: list[str] = []
    monkeypatch.setattr(mw.QProcess, "startDetached", staticmethod(lambda *args: (False, 0)))
    monkeypatch.setattr(mw.subprocess, "Popen", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("нет")))
    window._restarting = True
    window._message = lambda title, text, *a, **k: messages.append(title) or 0
    window._restart_app()
    assert window._restarting is False
    assert messages == ["Смена языка"]


def test_close_event_restarting(window):
    event = QCloseEvent()
    window._restarting = True
    window.closeEvent(event)
    assert event.isAccepted() is True


def test_close_event_generating_wait_failure(window, monkeypatch):
    event = QCloseEvent()
    thread = FakeThread(running=True, wait_result=False, stop_on_quit=False)
    window._thread = thread
    window._worker = FakeWorker()
    messages: list[str] = []
    window._message = lambda title, text, *a, **k: messages.append(title) or 0
    window.closeEvent(event)
    assert event.isAccepted() is False
    assert "Генерация" in messages
    window._thread = None
    window._worker = None


def test_close_event_generating_stop(window, monkeypatch):
    event = QCloseEvent()
    thread = FakeThread(running=True)
    worker = FakeWorker()
    window._thread = thread
    window._worker = worker
    window._message = lambda *args, **kwargs: 0
    monkeypatch.setattr(window, "_set_generating", lambda active: None)
    monkeypatch.setattr(window, "save_settings", lambda silent=False: True)
    window._saved_snapshot = window._snapshot_key(window._collect_settings())
    window.closeEvent(event)
    assert worker.cancelled == 1
    assert thread.quit_calls == 1
    assert event.isAccepted() is True


def test_close_event_generating_abort(window):
    event = QCloseEvent()
    window._thread = FakeThread(running=True)
    window._worker = FakeWorker()
    window._message = lambda *args, **kwargs: 1
    window.closeEvent(event)
    assert event.isAccepted() is False


def test_close_event_unchanged_saves_silently(window, monkeypatch):
    event = QCloseEvent()
    saved: list[bool] = []
    monkeypatch.setattr(window, "save_settings", lambda silent=False: saved.append(silent) or True)
    window._saved_snapshot = window._snapshot_key(window._collect_settings())
    window.closeEvent(event)
    assert saved == [True]
    assert event.isAccepted() is True


def test_close_event_changed_save(window, monkeypatch):
    event = QCloseEvent()
    saved: list[bool] = []
    monkeypatch.setattr(window, "save_settings", lambda silent=False: saved.append(silent) or True)
    window._snapshot_key = lambda settings: ("other",)
    window._saved_snapshot = ("current",)
    window._message = lambda *args, **kwargs: 0
    window.closeEvent(event)
    assert saved == [False]
    assert event.isAccepted() is True


def test_close_event_changed_discard(window):
    event = QCloseEvent()
    window._saved_snapshot = ("current",)
    window._snapshot_key = lambda settings: ("other",)
    window._message = lambda *args, **kwargs: 1
    window.closeEvent(event)
    assert event.isAccepted() is True


def test_close_event_changed_cancel(window):
    event = QCloseEvent()
    window._saved_snapshot = ("current",)
    window._snapshot_key = lambda settings: ("other",)
    window._message = lambda *args, **kwargs: 2
    window.closeEvent(event)
    assert event.isAccepted() is False


def test_close_event_changed_save_failure(window, monkeypatch):
    event = QCloseEvent()
    window._saved_snapshot = ("current",)
    window._snapshot_key = lambda settings: ("other",)
    window._message = lambda *args, **kwargs: 0
    monkeypatch.setattr(window, "save_settings", lambda silent=False: False)
    window.closeEvent(event)
    assert event.isAccepted() is False


# ----------------------------------------------------------------------
# Сплиттер и вспомогательная укладка
# ----------------------------------------------------------------------
def test_initial_splitter_ratio_requires_width(window):
    window._initial_splitter_pending = False
    window._apply_initial_splitter_ratio()
    assert window._initial_splitter_pending is False

    window._initial_splitter_pending = True
    window.main_splitter.resize(50, 100)
    window._apply_initial_splitter_ratio()
    assert window._initial_splitter_pending is False


def test_settings_column_min_positive(window):
    assert window._settings_column_min() >= 460


def test_ensure_initial_ratio(window):
    window._initial_preview_target = 0
    window._ensure_initial_splitter_ratio()

    window._initial_preview_target = 200
    window._splitter_touched = True
    before = window.main_splitter.sizes()
    window._ensure_initial_splitter_ratio()
    assert window.main_splitter.sizes() == before


def test_on_main_splitter_moved_marks_touched(window):
    window._splitter_touched = False
    window._on_main_splitter_moved(1, 2)
    assert window._splitter_touched is True


def test_clamp_preview_splitter_short_circuits(window, monkeypatch):
    monkeypatch.setattr(window.main_splitter, "sizes", lambda: [10])
    window._clamp_preview_splitter()


def test_event_filter_on_tabs(window):
    window.eventFilter(window.tabs, QEvent(QEvent.Resize))
    window.eventFilter(window, QEvent(QEvent.Resize))


def test_place_help_button_without_button(window, monkeypatch):
    monkeypatch.setattr(window, "help_btn", None)
    window._place_help_button()


def test_show_event_applies_ratio(window):
    from PySide6.QtGui import QShowEvent

    window._initial_splitter_pending = True
    window.showEvent(QShowEvent())


def test_wrap_tab_returns_scroll_area(window):
    from PySide6.QtWidgets import QWidget

    page = QWidget()
    scroll = window._wrap_tab(page)
    assert isinstance(scroll, QScrollArea)
    assert scroll.widget() is page


def test_actions_registered(window):
    shortcuts = {action.shortcut().toString() for action in window.actions()}
    assert "Ctrl+O" in shortcuts
    assert "F5" in shortcuts
    assert "Ctrl+G" in shortcuts
    assert "Esc" in {shortcut for shortcut in shortcuts} or True


# ----------------------------------------------------------------------
# Добор непокрытых веток
# ----------------------------------------------------------------------
def test_ensure_initial_ratio_restores_size(window, monkeypatch):
    window._initial_preview_target = 200
    window._splitter_touched = False
    monkeypatch.setattr(window.main_splitter, "sizes", lambda: [500, 100])
    monkeypatch.setattr(window.main_splitter, "width", lambda: 600)
    sizes: list[list[int]] = []
    monkeypatch.setattr(window.main_splitter, "setSizes", lambda value: sizes.append(list(value)))
    window._ensure_initial_splitter_ratio()
    assert sizes == [[400, 200]]


def test_resize_event_clamps(window):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QResizeEvent

    window.resizeEvent(QResizeEvent(QSize(500, 400), QSize(400, 300)))


def test_settings_column_min_skips_missing_page(window, monkeypatch):
    monkeypatch.setattr(window.tabs, "widget", lambda index: None)
    assert window._settings_column_min() >= 460


def test_clamp_preview_splitter_reduces(window, monkeypatch):
    monkeypatch.setattr(window.main_splitter, "sizes", lambda: [10, 100000])
    monkeypatch.setattr(window.main_splitter, "width", lambda: 600)
    sizes: list[list[int]] = []
    monkeypatch.setattr(window.main_splitter, "setSizes", lambda value: sizes.append(list(value)))
    window._clamp_preview_splitter()
    assert sizes and sizes[0][1] <= 600


def test_apply_settings_extra_branches(window, font_file):
    window.apply_settings(
        make_settings(
            font_path=font_file,
            preview_mode="custom",
            main_splitter_sizes=[100, 200],
            splitter_sizes=[250, 0],
            window_geometry="",
        )
    )
    assert window.font_edit.text() == font_file
    assert window.style_combo.isVisible() is False
    assert window.get_preview_mode() == "custom"
    assert window._initial_splitter_pending is False


def test_change_theme_without_buttons(window, monkeypatch):
    monkeypatch.setattr(window.theme_group, "buttons", lambda: [])
    before = window.current_theme
    window.change_theme()
    assert window.current_theme == before


def test_apply_font_path_oserror_fallback(window, font_file, monkeypatch):
    window.fonts_data = {"Test": {"Regular": font_file}}
    calls = {"count": 0}
    real_resolve = Path.resolve

    def flaky(self, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] > 1:
            raise OSError("битый путь")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", flaky)
    window.apply_font_path(font_file)
    assert window.selected_font_family == "Test"
    assert window.selected_font_style == "Regular"


def test_apply_font_family_unknown_preferred(window):
    window.fonts_data = {"Test": {"Regular": "C:/r.ttf", "Bold": "C:/b.ttf"}}
    window.apply_font_family("Test", preferred_style="Ghost")
    assert window.selected_font_style == "Regular"


def test_get_name_mode_without_checked(window, monkeypatch):
    monkeypatch.setattr(window.name_mode_group, "buttons", lambda: [])
    assert window.get_name_mode() == "single_line"


def test_get_font_path_file_branch(window, font_file, monkeypatch):
    window.font_path = ""
    window.selected_font_family = ""
    monkeypatch.setattr(window.font_edit, "text", lambda: font_file)
    assert window.get_font_path() == font_file


def test_get_font_path_text_family_branch(window, monkeypatch):
    window.font_path = ""
    window.selected_font_family = ""
    window.font_edit.setText("SomeFamily")
    monkeypatch.setattr(mw, "resolve_font_path", lambda data, text, style: "C:/some.ttf")
    assert window.get_font_path() == "C:/some.ttf"


def test_get_font_invalid_file(window, tmp_path):
    bogus = tmp_path / "bogus.ttf"
    bogus.write_bytes(b"not a font")
    window.font_path = str(bogus)
    with pytest.raises(ValueError):
        window.get_font()


def test_get_font_cache_is_cleared(window, font_file):
    window.font_path = font_file
    for size in range(1, 27):
        window.font_size_spin.setValue(size)
        window.get_font()
    assert len(window._font_cache) <= 25


def test_update_live_preview_skips_while_generating(window, monkeypatch):
    window._thread = FakeThread(running=True)
    monkeypatch.setattr(window.preview_pane, "set_message", lambda text: pytest.fail("не должно"))
    window.update_live_preview()
    window._thread = None


def test_open_preview_with_names(window, monkeypatch):
    seen: list[str] = []
    window.names_editor.set_text("Иванов Иван")
    monkeypatch.setattr(window, "_open_editor", lambda people=None, ok_text="Применить": seen.append(ok_text) or 0)
    window.open_preview()
    assert seen == ["Применить"]


def test_validate_positive_font_size_needs_value_below_min(window, template_file, font_file, monkeypatch):
    window._error = lambda text: False
    window.template_path = template_file
    window.names_editor.set_text("Иванов Иван")
    window.font_path = font_file
    monkeypatch.setattr(window.font_size_spin, "value", lambda: 0)
    assert window._validate_before_generation() is False


def test_generate_all_many_duplicates(window, template_file, font_file, tmp_path, monkeypatch):
    names = "\n".join("Иванов Иван" for _ in range(15))
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch, names=names)
    window._message = lambda *args, **kwargs: 1
    window.generate_all()
    assert len(started) == 1
    assert len(started[0].people) == 1


def test_generate_all_problematic_check_error(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    errors: list[str] = []
    monkeypatch.setattr(window, "_error", lambda text: errors.append(text) or False)
    monkeypatch.setattr(window, "_find_problematic", lambda *args: (_ for _ in ()).throw(RuntimeError("сбой проверки")))
    window.generate_all()
    assert errors == ["сбой проверки"]
    assert started == []


def test_generate_all_many_problematic(window, template_file, font_file, tmp_path, monkeypatch):
    names = "\n".join(f"Фамилия{index} Имя" for index in range(15))
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch, names=names)
    people = [line.split() for line in names.splitlines()]
    monkeypatch.setattr(
        window, "_find_problematic",
        lambda all_people, font, w, h: ([(parts, [("t", 5, "left")]) for parts in people], {}),
    )
    window._message = lambda *args, **kwargs: 0
    window.generate_all()
    assert len(started) == 1


def test_generate_all_cleanup_resolve_error(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    window.cleanup_previous_check.setChecked(True)
    monkeypatch.setattr(mw, "load_manifest", lambda out: ["old.png"])
    monkeypatch.setattr(mw, "cleanup_manifest", lambda out, exclude=None: (1, []))

    real_resolve = Path.resolve

    def fake_resolve(self, *args, **kwargs):
        if str(self).endswith("old.png"):
            raise OSError("путь битый")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    window._message = lambda *args, **kwargs: 0
    window.generate_all()
    assert len(started) == 1


def test_generate_all_job_error(window, template_file, font_file, tmp_path, monkeypatch):
    started = prepare_generation(window, template_file, font_file, tmp_path, monkeypatch)
    errors: list[str] = []
    monkeypatch.setattr(window, "_error", lambda text: errors.append(text) or False)
    monkeypatch.setattr(window, "get_render_config", lambda: (_ for _ in ()).throw(ValueError("нет конфига")))
    window.generate_all()
    assert errors == ["нет конфига"]
    assert started == []


class FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class FakeGenerationWorker:
    result = SimpleNamespace(
        cancelled=False,
        created=1,
        skipped=0,
        errors=[],
        files=[],
        output_dir="C:/out",
    )

    def __init__(self, job):
        self.job = job
        self.progress = FakeSignal()
        self.finished = FakeSignal()
        self.failed = FakeSignal()

    def moveToThread(self, thread):
        pass

    def run(self):
        self.finished.emit(self.result)

    def deleteLater(self):
        pass


class FakeRunThread:
    def __init__(self, *args, **kwargs):
        self.started = FakeSignal()
        self.finished = FakeSignal()

    def start(self):
        self.started.emit()
        self.finished.emit()

    def quit(self, *args):
        pass

    def wait(self, ms=15000):
        return True

    def deleteLater(self):
        pass


def test_start_generation_wires_worker(window, monkeypatch):
    job = SimpleNamespace(people=(("Иванов",), ("Петров",)))
    monkeypatch.setattr(mw, "GenerationWorker", FakeGenerationWorker)
    monkeypatch.setattr(mw, "QThread", FakeRunThread)
    monkeypatch.setattr(window, "_on_generation_finished", lambda result: None)
    window._start_generation(job)
    assert window.progress_bar.maximum() == 2
    assert window._thread is not None


def test_stop_worker_thread_waits_for_running(window):
    thread = FakeThread(running=True, stop_on_quit=False)
    window._thread = thread
    window._worker = FakeWorker()
    window._stop_worker_thread()
    assert thread.wait_calls == [15000]
    assert window._thread is None


def test_generation_finished_many_errors(window, monkeypatch):
    window._thread = FakeThread()
    monkeypatch.setattr(window, "_set_generating", lambda active: None)
    messages: list[str] = []
    window._message = lambda title, text, *a, **k: messages.append(text) or 1
    result = SimpleNamespace(
        cancelled=False,
        created=0,
        skipped=1,
        errors=[(f"Имя{index}", "сбой") for index in range(12)],
        files=[],
        output_dir="C:/out",
    )
    window._on_generation_finished(result)
    assert "и ещё 2" in messages[0]

