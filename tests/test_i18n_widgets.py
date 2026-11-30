"""Локализация живых виджетов и подключение переводов Qt."""

from __future__ import annotations

import builtins

import pytest
from PySide6.QtCore import QTranslator
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QWidget,
)

import core.i18n as i18n
from core.i18n import (
    install_qt_translations,
    is_english,
    set_language,
    translate_widget_tree,
)


@pytest.fixture
def english():
    set_language("en")
    yield
    set_language("ru")


class TestTranslateWidgetTree:
    def test_does_nothing_in_russian(self, qapp):
        set_language("ru")
        label = QLabel("Настройки")
        translate_widget_tree(label)
        assert label.text() == "Настройки"

    def test_translates_label_and_window_metadata(self, qapp, english):
        label = QLabel("Настройки")
        label.setWindowTitle("Настройки")
        label.setToolTip("Настройки")
        label.setStatusTip("Настройки")
        label.setWhatsThis("Настройки")

        translate_widget_tree(label)

        assert label.text() == "Settings"
        assert label.windowTitle() == "Settings"
        assert label.toolTip() == "Settings"
        assert label.statusTip() == "Settings"
        assert label.whatsThis() == "Settings"

    def test_empty_metadata_is_skipped(self, qapp, english):
        label = QLabel("Настройки")
        translate_widget_tree(label)
        assert label.windowTitle() == ""
        assert label.toolTip() == ""

    def test_translates_buttons_and_group_box(self, qapp, english):
        button = QPushButton("Настройки")
        checkbox = QPushButton("Вывод")
        group = QGroupBox("Позиция")
        group.setTitle("Позиция")

        translate_widget_tree(button)
        translate_widget_tree(checkbox)
        translate_widget_tree(group)

        assert button.text() == "Settings"
        assert checkbox.text() == "Output"
        assert group.title() == "Position"

    def test_translates_placeholders(self, qapp, english):
        line = QLineEdit()
        line.setPlaceholderText("Имя")
        plain = QPlainTextEdit()
        plain.setPlaceholderText("Имя")

        translate_widget_tree(line)
        translate_widget_tree(plain)

        assert line.placeholderText() == "Name"
        assert plain.placeholderText() == "Name"

    def test_empty_placeholders_are_skipped(self, qapp, english):
        line = QLineEdit()
        plain = QPlainTextEdit()
        translate_widget_tree(line)
        translate_widget_tree(plain)
        assert line.placeholderText() == ""
        assert plain.placeholderText() == ""

    def test_combo_translates_only_items_without_data(self, qapp, english):
        combo = QComboBox()
        combo.addItem("Настройки")
        combo.addItem("Настройки", "user-data")
        combo.addItem("Строка без перевода 7")

        translate_widget_tree(combo)

        assert combo.itemText(0) == "Settings"
        assert combo.itemText(1) == "Настройки"
        assert combo.itemText(2) == "Строка без перевода 7"

    def test_tabs_are_translated(self, qapp, english):
        tabs = QTabWidget()
        tabs.addTab(QWidget(), "Настройки")
        tabs.addTab(QWidget(), "Вывод")

        translate_widget_tree(tabs)

        assert tabs.tabText(0) == "Settings"
        assert tabs.tabText(1) == "Output"

    def test_actions_are_translated(self, qapp, english):
        root = QWidget()
        action = QAction("Настройки", root)
        action.setToolTip("Настройки")
        action.setStatusTip("Настройки")
        QAction("Вывод", root)

        translate_widget_tree(root)

        assert action.text() == "Settings"
        assert action.toolTip() == "Settings"
        assert action.statusTip() == "Settings"

    def test_children_are_walked(self, qapp, english):
        root = QWidget()
        child = QLabel("Настройки", root)
        translate_widget_tree(root)
        assert child.text() == "Settings"
        assert is_english()


class _FakeTranslator(QTranslator):
    """Подменяет загрузку .qm, чтобы не зависеть от файлов Qt."""

    succeed = True
    loaded: list[str] = []

    def load(self, filename, *args, **kwargs):  # noqa: D102 - Qt API
        type(self).loaded.append(str(filename))
        return type(self).succeed


class TestInstallQtTranslations:
    def test_missing_files_install_nothing(self, qapp, tmp_path, monkeypatch):
        monkeypatch.setattr(i18n, "QTranslator", _FakeTranslator)
        _FakeTranslator.loaded = []
        monkeypatch.setattr(i18n, "_translation_dirs", lambda: [tmp_path])
        monkeypatch.setattr(i18n, "_translators", [])

        install_qt_translations(qapp, "en")

        assert i18n._translators == []
        assert _FakeTranslator.loaded == []

    def test_english_names_and_fallback_directory(self, qapp, tmp_path, monkeypatch):
        empty = tmp_path / "empty"
        empty.mkdir()
        filled = tmp_path / "filled"
        filled.mkdir()
        (filled / "qtbase_en.qm").write_bytes(b"x")
        (filled / "qt_en.qm").write_bytes(b"x")

        monkeypatch.setattr(i18n, "QTranslator", _FakeTranslator)
        _FakeTranslator.loaded = []
        _FakeTranslator.succeed = True
        monkeypatch.setattr(i18n, "_translation_dirs", lambda: [empty, filled])
        monkeypatch.setattr(i18n, "_translators", [])

        install_qt_translations(qapp, "en")

        assert len(i18n._translators) == 2
        assert _FakeTranslator.loaded[0].endswith("qtbase_en.qm")
        assert _FakeTranslator.loaded[1].endswith("qt_en.qm")

    def test_russian_names(self, qapp, tmp_path, monkeypatch):
        (tmp_path / "qtbase_ru.qm").write_bytes(b"x")
        monkeypatch.setattr(i18n, "QTranslator", _FakeTranslator)
        _FakeTranslator.loaded = []
        _FakeTranslator.succeed = True
        monkeypatch.setattr(i18n, "_translation_dirs", lambda: [tmp_path])
        monkeypatch.setattr(i18n, "_translators", [])

        install_qt_translations(qapp, "ru")

        assert len(i18n._translators) == 1
        assert _FakeTranslator.loaded[0].endswith("qtbase_ru.qm")

    def test_failed_load_is_not_installed(self, qapp, tmp_path, monkeypatch):
        (tmp_path / "qtbase_en.qm").write_bytes(b"x")
        monkeypatch.setattr(i18n, "QTranslator", _FakeTranslator)
        _FakeTranslator.loaded = []
        _FakeTranslator.succeed = False
        monkeypatch.setattr(i18n, "_translation_dirs", lambda: [tmp_path])
        monkeypatch.setattr(i18n, "_translators", [])

        install_qt_translations(qapp, "en")

        assert i18n._translators == []

    def test_previous_translators_are_removed(self, qapp, tmp_path, monkeypatch):
        (tmp_path / "qtbase_en.qm").write_bytes(b"x")
        monkeypatch.setattr(i18n, "QTranslator", _FakeTranslator)
        _FakeTranslator.loaded = []
        _FakeTranslator.succeed = True
        monkeypatch.setattr(i18n, "_translation_dirs", lambda: [tmp_path])
        monkeypatch.setattr(i18n, "_translators", [])

        install_qt_translations(qapp, "en")
        first = list(i18n._translators)
        install_qt_translations(qapp, "en")

        assert first
        assert all(item not in i18n._translators for item in first)


class TestTranslationDirs:
    def test_includes_qt_and_pyside_paths(self, monkeypatch):
        monkeypatch.delattr(i18n.sys, "_MEIPASS", raising=False)
        dirs = i18n._translation_dirs()
        assert dirs
        assert all(hasattr(item, "is_dir") for item in dirs)

    def test_meipass_directory_is_added(self, monkeypatch, tmp_path):
        monkeypatch.setattr(i18n.sys, "_MEIPASS", str(tmp_path), raising=False)
        dirs = i18n._translation_dirs()
        assert tmp_path / "PySide6" / "translations" in dirs

    def test_import_error_is_swallowed(self, monkeypatch):
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "PySide6":
                raise ImportError("нет пакета")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)
        assert i18n._translation_dirs()
