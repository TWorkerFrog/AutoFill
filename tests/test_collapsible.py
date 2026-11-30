"""Сворачиваемая секция: вёрстка, переключение, заголовок."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from ui.collapsible import CollapsibleSection


def make_section(qapp, title="Основные"):
    content = QLabel("содержимое")
    return CollapsibleSection(title, content), content


def test_starts_expanded_with_down_arrow(qapp):
    section, content = make_section(qapp)
    assert section.is_expanded() is True
    assert section.toggle_button.isChecked() is True
    assert section.toggle_button.arrowType() == Qt.DownArrow
    assert section.toggle_button.text() == "Основные"
    section.deleteLater()


def test_content_starts_visible_when_shown(qapp):
    section, content = make_section(qapp)
    section.show()
    qapp.processEvents()
    assert content.isVisible() is True
    section.close()
    section.deleteLater()


def test_click_collapses_and_emits(qapp):
    section, content = make_section(qapp)
    section.show()
    qapp.processEvents()
    events: list[bool] = []
    section.toggled.connect(events.append)

    section.toggle_button.click()
    qapp.processEvents()

    assert events == [False]
    assert section.is_expanded() is False
    assert section.toggle_button.arrowType() == Qt.RightArrow
    assert content.isVisible() is False
    section.close()
    section.deleteLater()


def test_second_click_expands_again(qapp):
    section, content = make_section(qapp)
    section.show()
    qapp.processEvents()
    events: list[bool] = []
    section.toggled.connect(events.append)

    section.toggle_button.click()
    section.toggle_button.click()
    qapp.processEvents()

    assert events == [False, True]
    assert section.is_expanded() is True
    assert content.isVisible() is True
    section.close()
    section.deleteLater()


def test_set_title_updates_button(qapp):
    section, _ = make_section(qapp)
    section.set_title("Позиция")
    assert section._title == "Позиция"
    assert section.toggle_button.text() == "Позиция"
    section.deleteLater()


def test_set_expanded_to_current_state_emits_again(qapp):
    section, content = make_section(qapp)
    section.show()
    qapp.processEvents()
    events: list[bool] = []
    section.toggled.connect(events.append)

    # Кнопка уже нажата: ветка «состояние совпало» всё равно применяет его.
    section.set_expanded(True)
    qapp.processEvents()

    assert events == [True]
    assert section.is_expanded() is True
    assert content.isVisible() is True
    section.close()
    section.deleteLater()


def test_set_expanded_to_new_state_switches_checkbox(qapp):
    section, content = make_section(qapp)
    section.show()
    qapp.processEvents()
    events: list[bool] = []
    section.toggled.connect(events.append)

    section.set_expanded(False)
    qapp.processEvents()

    assert events == [False]
    assert section.toggle_button.isChecked() is False
    assert content.isVisible() is False

    section.set_expanded(True)
    qapp.processEvents()

    assert events == [False, True]
    assert section.toggle_button.isChecked() is True
    assert content.isVisible() is True
    section.close()
    section.deleteLater()
