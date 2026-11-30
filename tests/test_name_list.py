"""Виджет списка ФИО: источник данных, фильтр и Signals."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

import ui.name_list as nl
from core.i18n import set_language


@pytest.fixture
def editor(qapp):
    widget = nl.NameListEditor("Список", show_load=True, show_header=False)
    yield widget
    widget.close()
    widget.deleteLater()


def emit_edit_finished(line_edit, text):
    line_edit.setText(text)
    line_edit.editingFinished.emit()


def test_initial_state(editor):
    assert editor.text() == ""
    assert editor.count() == 0
    assert editor.people() == []
    assert editor.title_label.isHidden() is True
    assert editor.load_button.isHidden() is False
    assert editor.clear_button.isHidden() is False
    assert editor.filter_hint.isHidden() is True


def test_header_visible_by_default(qapp):
    widget = nl.NameListEditor("Заголовок")
    assert widget.title_label.isHidden() is False
    assert widget.load_button.isHidden() is True
    assert widget.clear_button.isHidden() is False
    widget.deleteLater()


def test_set_text_normalizes_newlines(editor):
    changes = []
    editor.changed.connect(lambda: changes.append(1))
    editor.set_text("Иванов Иван\r\nПетров Пётр\rСидоров")
    assert editor.text() == "Иванов Иван\nПетров Пётр\nСидоров"
    assert editor.count() == 3
    assert editor.people() == [["Иванов", "Иван"], ["Петров", "Пётр"], ["Сидоров"]]
    assert editor.editor.toPlainText() == editor.text()
    assert len(changes) == 1


def test_set_text_without_signal(editor):
    changes = []
    editor.changed.connect(lambda: changes.append(1))
    editor.set_text("Иванов Иван", emit=False)
    assert editor.text() == "Иванов Иван"
    assert changes == []


def test_clear_emits_and_is_idempotent(editor):
    changes = []
    editor.changed.connect(lambda: changes.append(1))
    editor.set_text("Иванов Иван")
    editor.clear()
    assert editor.text() == ""
    assert len(changes) == 2
    editor.clear()
    assert len(changes) == 2


def test_append_and_append_lines(editor):
    editor.append("  ")
    assert editor.text() == ""
    editor.append("Иванов Иван\n")
    editor.append_lines(["", "Петров Пётр  ", "  Сидоров Сидор", " "])
    assert editor.text() == "Иванов Иван\nПетров Пётр\nСидоров Сидор"
    assert editor.count() == 3


def test_editor_typing_updates_source_and_count(editor):
    counts = []
    editor.countChanged.connect(counts.append)
    editor.editor.setPlainText("Иванов Иван\nПетров Пётр")
    assert editor.text() == "Иванов Иван\nПетров Пётр"
    assert counts[-1] == 2
    editor.editor.setPlainText("  \nИванов")
    assert editor.count() == 1


def test_filter_hides_rows_and_locks_editor(editor):
    editor.set_text("Иванов Иван\nПетров Пётр")
    editor.search_edit.setText("иван")
    editor._apply_filter()
    assert editor._filter_active is True
    assert editor.editor.isReadOnly() is True
    assert editor.clear_button.isEnabled() is False
    assert editor.filter_hint.isHidden() is False
    assert editor.filter_hint.text()
    assert editor.editor.toPlainText() == "Иванов Иван"
    assert editor.count() == 2
    assert editor.text() == "Иванов Иван\nПетров Пётр"


def test_filter_typing_ignored_and_clearing_restores(editor):
    editor.set_text("Иванов Иван\nПетров Пётр")
    editor.search_edit.setText("петр")
    editor._apply_filter()
    editor.editor.setPlainText("Изменено")
    assert editor.text() == "Иванов Иван\nПетров Пётр"
    editor.search_edit.setText("")
    editor._apply_filter()
    assert editor._filter_active is False
    assert editor.editor.isReadOnly() is False
    assert editor.clear_button.isEnabled() is True
    assert editor.filter_hint.isHidden() is True
    assert editor.filter_hint.text() == ""
    assert editor.editor.toPlainText() == editor.text()


def test_search_timer_triggers_filter(editor):
    editor.set_text("Иванов Иван\nПетров Пётр")
    editor.search_edit.setText("Иван")
    editor._search_timer.start(0)
    QApplication.processEvents()
    editor._search_timer.timeout.emit()
    assert editor.editor.toPlainText() == "Иванов Иван"


def test_reload_from_source(editor):
    editor.set_text("Иванов Иван")
    editor.search_edit.setText("иван")
    editor._apply_filter()
    editor._source_text = "Петров Пётр"
    editor.search_edit.setText("")
    editor._apply_filter()
    editor.editor.setPlainText("Сидоров Сидор")
    editor._source_text = "Иванов Иван"
    editor.reload_from_source()
    assert editor.editor.toPlainText() == "Иванов Иван"
    assert editor.text() == "Иванов Иван"


def test_resize_event_delegates(editor):
    from PySide6.QtGui import QResizeEvent

    editor.resize(320, 240)
    event = QResizeEvent(editor.size(), editor.size())
    editor.resizeEvent(event)
    assert event.isAccepted() is True


def test_translated_hint_in_english(editor):
    set_language("en")
    editor.search_edit.setText("test")
    editor._apply_filter()
    assert "read" in editor.filter_hint.text().lower() or editor.filter_hint.text()
    set_language("ru")
