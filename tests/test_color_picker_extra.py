"""Пикер цвета: события мыши, поля ввода и открытие диалога."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPaintEvent, QPixmap
from PySide6.QtWidgets import QDialog, QWidget

import core.settings as settings_module
import ui.color_picker as cp
from core.i18n import set_language


@pytest.fixture(autouse=True)
def reset_format():
    yield
    cp.set_color_format("Hex")
    set_language("ru")


def mouse_event(kind, x, y, pressed=False):
    buttons = Qt.MouseButton.LeftButton if pressed else Qt.MouseButton.NoButton
    pos = QPointF(x, y)
    return QMouseEvent(kind, pos, pos, Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)


def test_format_listeners_and_persistence(tmp_path, monkeypatch):
    from core.settings import SettingsStore

    calls = []
    cp.on_color_format_changed(lambda: calls.append(1))
    cp.on_color_format_changed(lambda: calls.append(1))
    cp.set_color_format("RGB")
    assert len(calls) == 2
    cp._remove_format_listener(lambda: None)

    monkeypatch.setattr(
        settings_module, "SettingsStore",
        lambda *args, **kwargs: SettingsStore(tmp_path / "settings.json"),
    )
    cp._persist_color_format("HSL")
    settings = SettingsStore(tmp_path / "settings.json").load()
    assert settings.color_input_format == "HSL"
    cp._persist_color_format("HSL")

    def boom():
        raise OSError("нет доступа")

    monkeypatch.setattr(settings_module, "SettingsStore", boom)
    cp._persist_color_format("RGB")

    cp.set_color_format("Нет")
    assert cp.color_format() == "Hex"


def test_checker_pixmap(qapp):
    pixmap = cp._checker_pixmap(12)
    assert isinstance(pixmap, QPixmap)
    assert pixmap.size().width() == 24
    image = pixmap.toImage()
    assert image.pixelColor(0, 0) != image.pixelColor(12, 0)
    assert image.pixelColor(0, 0) != image.pixelColor(0, 12)


def test_gradient_strip_pick_and_events(qapp):
    strip = cp._GradientStrip(horizontal=True, fixed_size=16)
    strip.resize(200, 16)
    positions = []
    strip.changed.connect(positions.append)

    strip.refresh_gradient()
    assert strip._pixmap is None
    strip.set_position(1.5)
    assert strip.position() == 1.0
    strip.set_position(-1.0)
    assert strip.position() == 0.0

    strip.mousePressEvent(mouse_event(QEvent.MouseButtonPress, 50, 8))
    assert strip.position() == pytest.approx(0.25)
    strip.mouseMoveEvent(mouse_event(QEvent.MouseMove, 100, 8))
    strip.mouseMoveEvent(mouse_event(QEvent.MouseMove, 150, 8, pressed=True))
    assert strip.position() == pytest.approx(0.75)

    strip.set_gradient(lambda width, height: QPixmap(width, height))
    strip.resize(220, 16)
    strip.paintEvent(QPaintEvent(QRect(0, 0, 220, 16)))

    vertical = cp._GradientStrip(horizontal=False, fixed_size=16)
    vertical.resize(16, 200)
    vertical.mousePressEvent(mouse_event(QEvent.MouseButtonPress, 8, 50))
    assert vertical.position() == pytest.approx(0.75)
    vertical.set_gradient(lambda width, height: QPixmap(width, height))
    vertical.paintEvent(QPaintEvent(QRect(0, 0, 16, 200)))


def test_sv_square_events(qapp):
    square = cp._SvSquare()
    square.resize(200, 160)
    values = []
    square.changed.connect(lambda s, v: values.append((s, v)))

    square.mousePressEvent(mouse_event(QEvent.MouseButtonPress, 100, 80))
    assert values[-1] == pytest.approx((0.5, 0.5))
    square.mouseMoveEvent(mouse_event(QEvent.MouseMove, 0, 0, pressed=True))
    assert values[-1] == pytest.approx((0.0, 1.0))
    square.mouseMoveEvent(mouse_event(QEvent.MouseMove, 200, 160))
    assert values[-1] == pytest.approx((0.0, 1.0))

    square.paintEvent(QPaintEvent(QRect(0, 0, 200, 160)))
    square.set_color(0.5, 0.5, 0.5)
    square.paintEvent(QPaintEvent(QRect(0, 0, 200, 160)))


def test_dialog_builds_rgb_hsl_fields(qapp):
    dialog = cp.ColorPickerDialog(None, "Цвет", (10, 20, 30, 128))
    assert dialog.windowTitle() == "Цвет"
    assert dialog.alpha_spin.value() == 50
    cp.set_color_format("RGB")
    dialog = cp.ColorPickerDialog(None, "", (10, 20, 30, 128))
    assert dialog.value_stack.currentIndex() == 1
    assert [spin.value() for spin in dialog.rgb_spins] == [10, 20, 30]
    cp.set_color_format("HSL")
    dialog = cp.ColorPickerDialog(None, "", (10, 20, 30, 128))
    assert dialog.value_stack.currentIndex() == 2
    dialog.close()


def test_dialog_negative_hue(qapp, monkeypatch):
    real_color = cp.QColor

    class GrayColor(real_color):
        def getHsvF(self):
            return -1.0, 0.0, 0.5, 255

    monkeypatch.setattr(cp, "QColor", GrayColor)
    dialog = cp.ColorPickerDialog(None, "", (128, 128, 128, 255))
    assert dialog._hue == 0.0
    dialog.close()


def test_dialog_sync_fields_formats(qapp):
    dialog = cp.ColorPickerDialog(None, "", (200, 100, 50, 200))
    dialog.format_combo.setCurrentText("RGB")
    dialog._sync_fields()
    assert [spin.value() for spin in dialog.rgb_spins] == [200, 100, 50]
    dialog.format_combo.setCurrentText("HSL")
    dialog._sync_fields()
    assert dialog.hsl_spins[0].value() >= 0
    dialog.close()


def test_dialog_apply_and_handlers(qapp):
    dialog = cp.ColorPickerDialog(None, "", (200, 100, 50, 255))
    original = dialog.selected_rgba()
    dialog._on_hue(0.5)
    assert dialog._hue == 0.5
    dialog._on_sv(0.4, 0.6)
    assert (dialog._current_s, dialog._current_v) == (0.4, 0.6)
    dialog._on_alpha(0.25)
    assert dialog._alpha == 0.25
    dialog._on_alpha_percent(75)
    assert dialog._alpha == 0.75
    assert dialog.alpha_strip.position() == 0.75
    dialog._apply_rgb_color(QColor(0, 0, 255))
    assert dialog.selected_rgba()[3] == round(0.75 * 255)
    dialog._apply_rgb_color(QColor(128, 128, 128))
    assert dialog._hue == 0.0
    assert original != dialog.selected_rgba()
    dialog.close()


def test_dialog_format_changed(qapp, tmp_path, monkeypatch):
    from core.settings import SettingsStore

    monkeypatch.setattr(
        settings_module, "SettingsStore",
        lambda *args, **kwargs: SettingsStore(tmp_path / "settings.json"),
    )
    dialog = cp.ColorPickerDialog(None, "", (200, 100, 50, 255))
    dialog.format_combo.setCurrentText("RGB")
    assert cp.color_format() == "RGB"
    assert dialog.value_stack.currentIndex() == 1
    assert SettingsStore(tmp_path / "settings.json").load().color_input_format == "RGB"
    dialog.close()


def test_dialog_hex_edited(qapp):
    dialog = cp.ColorPickerDialog(None, "", (0, 0, 0, 255))
    dialog.hex_edit.setText("AABBCC")
    dialog.hex_edit.editingFinished.emit()
    assert dialog.selected_rgba()[:3] == (170, 187, 204)
    assert dialog.selected_rgba()[3] == 255

    dialog.hex_edit.setText("1122337F")
    dialog.hex_edit.editingFinished.emit()
    assert dialog.selected_rgba() == (17, 34, 51, 127)

    dialog.hex_edit.setText("ZZZZZZ")
    dialog.hex_edit.editingFinished.emit()
    assert dialog.selected_rgba() == (17, 34, 51, 127)

    dialog._loading_fields = True
    dialog.hex_edit.setText("FFFFFF")
    dialog.hex_edit.editingFinished.emit()
    assert dialog.selected_rgba() == (17, 34, 51, 127)
    dialog.close()


def test_dialog_rgb_and_hsl_changed(qapp):
    cp.set_color_format("RGB")
    dialog = cp.ColorPickerDialog(None, "", (10, 20, 30, 255))
    dialog.rgb_spins[0].setValue(250)
    assert dialog.selected_rgba()[0] == 250

    dialog._loading_fields = True
    dialog.rgb_spins[0].setValue(1)
    assert dialog.selected_rgba()[0] == 250
    dialog._loading_fields = False

    dialog.format_combo.setCurrentText("HSL")
    before = dialog.selected_rgba()
    dialog.hsl_spins[0].setValue(120)
    assert dialog.selected_rgba() != before
    dialog._loading_fields = True
    dialog.hsl_spins[0].setValue(240)
    assert dialog.hsl_spins[0].value() == 240
    dialog.close()


def test_open_color_picker_with_parent_theme(qapp, monkeypatch):
    seen = []
    parent = QWidget()
    parent.apply_theme_to_dialog = lambda dialog, theme: seen.append(theme)
    monkeypatch.setattr(cp.ColorPickerDialog, "exec", lambda self: int(QDialog.Accepted))
    result = cp.open_color_picker(parent, "light", "Цвет", (10, 20, 30, 128))
    assert result == (10, 20, 30, 128)
    assert seen == ["light"]
    parent.deleteLater()


def test_open_color_picker_without_parent_hook(qapp, monkeypatch):
    monkeypatch.setattr(cp.ColorPickerDialog, "exec", lambda self: int(QDialog.Rejected))
    assert cp.open_color_picker(None, "dark", "Цвет", (10, 20, 30, 255)) is None
