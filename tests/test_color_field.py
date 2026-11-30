"""Поле цвета: три формата ввода, альфа и открытие пикера."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import QWidget

import ui.color_field as cf
import ui.color_picker as cp


@pytest.fixture(autouse=True)
def reset_color_format():
    yield
    cp.set_color_format("Hex")


@pytest.fixture
def field(qapp):
    widget = cf.ColorField((10, 20, 30, 128))
    yield widget
    widget.close()
    widget.deleteLater()


def test_clamp_rgba_clamps_and_pads():
    assert cf.clamp_rgba((1, 2, 3)) == (1, 2, 3, 255)
    assert cf.clamp_rgba((-5, 300, 7, 8, 400)) == (0, 255, 7, 8)
    assert cf.clamp_rgba([]) == (0, 0, 0, 255)


def test_initial_state(field):
    assert field.rgba() == (10, 20, 30, 128)
    assert field.stack.currentIndex() == 0
    assert field.hex_edit.text() == "0A141E"
    assert field.alpha_label.text() == "50 %"
    assert field.width() == 160
    assert field.chip.toolTip()
    assert field.alpha_label.toolTip()


def test_set_rgba_updates_without_signal(field):
    signals = []
    field.changed.connect(signals.append)
    field.set_rgba((255, 0, 0, 255))
    assert field.rgba() == (255, 0, 0, 255)
    assert field.hex_edit.text() == "FF0000"
    assert field.alpha_label.text() == "100 %"
    assert signals == []


def test_match_height(field):
    reference = QWidget()
    reference.setFixedHeight(40)
    field.match_height(reference)
    assert field.height() == max(28, reference.sizeHint().height())
    field.match_height(QWidget())
    assert field.height() >= 28
    reference.deleteLater()


def test_refresh_format_rebuilds_pages(field):
    cp.set_color_format("RGB")
    field.refresh_format()
    assert field.stack.currentIndex() == 1
    assert field.width() == 200
    assert [spin.value() for spin in field.rgb_spins] == [10, 20, 30]
    cp.set_color_format("HSL")
    field.refresh_format()
    assert field.stack.currentIndex() == 2
    color = QColor(10, 20, 30)
    hue, sat, light, _ = color.getHslF()
    assert field.hsl_spins[0].value() == round(hue * 360) if hue >= 0 else 0
    cp.set_color_format("Hex")
    field.refresh_format()
    assert field.stack.currentIndex() == 0
    assert field.width() == 160


def test_format_change_listener_notified(qapp):
    field = cf.ColorField((1, 2, 3, 255))
    cp.set_color_format("RGB")
    assert field.stack.currentIndex() == 1
    cp._remove_format_listener(field.refresh_format)
    cp.set_color_format("Hex")
    assert field.stack.currentIndex() == 1
    field.deleteLater()


def test_open_picker_applies_selection(field, monkeypatch):
    selected = []
    monkeypatch.setattr(
        cf, "open_color_picker",
        lambda parent, theme, title, rgba: selected.append((theme, title, rgba)) or (5, 6, 7, 200),
    )
    field.setProperty("theme", "light")
    field.chip.click()
    assert field.rgba() == (5, 6, 7, 200)
    assert selected == [("light", "Цвет", (10, 20, 30, 128))]


def test_open_picker_cancel_keeps_color(field, monkeypatch):
    signals = []
    field.changed.connect(signals.append)
    monkeypatch.setattr(cf, "open_color_picker", lambda *args: None)
    field._open_picker()
    assert field.rgba() == (10, 20, 30, 128)
    assert signals == []


def test_open_picker_uses_window_theme(field, monkeypatch):
    window = QWidget()
    window.setProperty("theme", "dark")
    field.setParent(window)
    seen = []
    monkeypatch.setattr(cf, "open_color_picker", lambda parent, theme, title, rgba: seen.append(theme) or None)
    field._open_picker()
    assert seen == ["dark"]
    window.deleteLater()


def test_hex_edited_valid_keeps_alpha(field):
    signals = []
    field.changed.connect(signals.append)
    field.hex_edit.setText("#AABBCC")
    field.hex_edit.editingFinished.emit()
    assert field.rgba() == (170, 187, 204, 128)
    assert signals == [(170, 187, 204, 128)]


def test_hex_edited_with_alpha(field):
    field.hex_edit.setText("AABBCC7F")
    field.hex_edit.editingFinished.emit()
    assert field.rgba() == (170, 187, 204, 127)


def test_hex_edited_invalid_restores(field):
    signals = []
    field.changed.connect(signals.append)
    field.hex_edit.setText("ZZZZZZ")
    field.hex_edit.editingFinished.emit()
    assert field.rgba() == (10, 20, 30, 128)
    assert field.hex_edit.text() == "0A141E"
    assert signals == []


def test_hex_edited_while_loading_ignored(field):
    field._loading = True
    field.hex_edit.setText("FFFFFF")
    field.hex_edit.editingFinished.emit()
    assert field.rgba() == (10, 20, 30, 128)
    field._loading = False


def test_rgb_component_change(field):
    cp.set_color_format("RGB")
    field.refresh_format()
    signals = []
    field.changed.connect(signals.append)
    field.rgb_spins[0].setValue(200)
    assert field.rgba() == (200, 20, 30, 128)
    assert signals == [(200, 20, 30, 128)]


def test_hsl_component_change(field):
    cp.set_color_format("HSL")
    field.refresh_format()
    signals = []
    field.changed.connect(signals.append)
    field.hsl_spins[0].setValue(180)
    assert field.rgba()[3] == 128
    assert signals and signals[-1] == field.rgba()


def test_component_change_while_loading_ignored(field):
    cp.set_color_format("RGB")
    field.refresh_format()
    field._loading = True
    field.rgb_spins[0].setValue(99)
    assert field.rgba() == (10, 20, 30, 128)
    field._loading = False


def test_keyboard_opens_picker(field, monkeypatch):
    opened = []
    monkeypatch.setattr(field, "_open_picker", lambda: opened.append(True))
    for key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_F2):
        event = QKeyEvent(QKeyEvent.KeyPress, key, Qt.NoModifier)
        field.keyPressEvent(event)
        assert event.isAccepted() is True
    assert len(opened) == 3
    event = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_A, Qt.NoModifier)
    field.keyPressEvent(event)
    assert event.isAccepted() is False
    assert len(opened) == 3


def test_double_click_opens_picker(field, monkeypatch):
    opened = []
    monkeypatch.setattr(field, "_open_picker", lambda: opened.append(True))
    event = SimpleNamespace(accept=lambda: setattr(event, "accepted", True))
    field.mouseDoubleClickEvent(event)
    assert opened == [True]
    assert event.accepted is True
