"""Редактор грамоты: текст, положение, поля и работа с мышью.

Диалог живой: он открывает картинку шаблона, строит сцену и рисует
предпросмотр настоящим PIL.  Тесты гоняют его в offscreen-режиме на
маленьком шаблоне и подставном словаре шрифтов.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPixmap

import ui.point_picker as pp
from core.generator import RenderConfig
from ui.point_picker import PointPickerDialog


@pytest.fixture
def template(tmp_path):
    path = tmp_path / "template.png"
    Image.new("RGB", (800, 600), (255, 255, 255)).save(path)
    return str(path)


@pytest.fixture
def big_template(tmp_path):
    path = tmp_path / "big.png"
    Image.new("RGB", (4000, 1000), (240, 240, 240)).save(path)
    return str(path)


@pytest.fixture
def config(any_ttf):
    return RenderConfig(
        font_path=any_ttf,
        font_size=48,
        text_color=(10, 20, 30, 255),
        x=100,
        y=200,
        x_offset=5,
        y_offset=7,
        align="left",
        line_spacing=3,
        letter_spacing=2,
        margin=36,
    )


@pytest.fixture
def picker(qapp, template, any_ttf, config):
    dialogs: list[PointPickerDialog] = []

    fonts = {"Arial": {"Regular": any_ttf, "Bold": any_ttf}}

    def make(image=template, render_config=config, **kwargs):
        kwargs.setdefault("fonts_data", fonts)
        kwargs.setdefault("preview_parts", ["Иванов Иван"])
        dialog = PointPickerDialog(image, render_config=render_config, **kwargs)
        dialogs.append(dialog)
        return dialog

    yield make
    for dialog in dialogs:
        dialog.close()
        dialog.deleteLater()
    qapp.processEvents()


def mouse_event(kind, pos, *, button=Qt.NoButton, buttons=Qt.NoButton, modifiers=Qt.NoModifier):
    point = QPointF(*pos)
    return QMouseEvent(kind, point, point, button, buttons, modifiers)


# ----------------------------------------------------------------------
# Инициализация
# ----------------------------------------------------------------------
def test_defaults_and_marker_center(picker):
    dialog = picker()
    assert dialog.windowTitle() == "Редактор грамоты"
    assert dialog.get_point() == (400, 300)
    assert dialog.get_align() == "left"
    assert dialog.get_font_path()
    assert dialog.get_font_size() == 48
    assert dialog.get_letter_spacing() == 2
    assert dialog.get_margin() == 36
    assert dialog.get_text_color() == (10, 20, 30, 255)
    assert dialog.safe_check.isChecked() is True
    assert dialog.auto_x_check.isChecked() is False
    assert dialog.auto_y_check.isChecked() is False


def test_initial_point_is_used_and_clamped(picker):
    assert picker(initial_x=120, initial_y=130).get_point() == (120, 130)
    assert picker(initial_x=-40, initial_y=99999).get_point() == (0, 599)


def test_without_render_config_controls_are_disabled(qapp, template):
    dialog = PointPickerDialog(template, render_config=None, fonts_data={})
    try:
        assert dialog.get_font_path() == ""
        assert dialog.get_font_size() == 100
        assert dialog.get_margin() == 0
        assert dialog.font_combo.isEnabled() is False
        assert dialog.style_combo.isEnabled() is False
        assert dialog.font_file_btn.isEnabled() is False
        assert dialog.text_color_field.isEnabled() is False
        assert dialog.preview_config is None
        assert dialog.preview_font is None
    finally:
        dialog.close()
        dialog.deleteLater()


def test_large_image_is_scaled_for_preview(picker, big_template):
    dialog = picker(big_template)
    assert dialog.display_scale < 1.0
    assert dialog.preview_base_image.size == (3000, 750)
    assert dialog.pixmap_item.scale() > 1.0
    dialog._render_preview()


def test_safe_margin_from_argument_wins(picker):
    dialog = picker(safe_margin=12)
    assert dialog.get_margin() == 12
    assert dialog.safe_check.isChecked() is True


def test_initial_auto_modes_move_marker(picker):
    dialog = picker(auto_x=True, auto_y=True)
    assert dialog.get_auto_x() is True
    assert dialog.get_auto_y() is True
    assert dialog.marker_x == dialog.safe_margin
    assert dialog.marker_y == dialog.img_height // 2


# ----------------------------------------------------------------------
# Выравнивание и авто-режимы
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("align", "anchor"),
    [("left", 36), ("right", 800 - 36), ("center", 400)],
)
def test_auto_x_anchor_depends_on_align(picker, align, anchor):
    dialog = picker()
    dialog.auto_x_check.setChecked(True)
    dialog.on_align_changed(align)
    assert dialog.marker_x == anchor
    assert dialog.get_align() == align


def test_on_align_changed_without_argument_uses_checked_button(picker):
    dialog = picker()
    dialog.align_buttons["right"].setChecked(True)
    dialog.on_align_changed()
    assert dialog.get_align() == "right"


def test_on_align_changed_ignores_unknown(picker):
    dialog = picker()
    dialog.on_align_changed("diagonal")
    assert dialog.get_align() == "left"


@pytest.mark.parametrize(
    "align", ["left", "right", "center"]
)
def test_align_hint_text_per_mode(picker, align):
    dialog = picker()
    dialog.on_align_changed(align)
    hint = dialog._align_hint()
    assert "ПКМ" in hint


def test_auto_y_centers_marker(picker):
    dialog = picker()
    dialog.auto_y_check.setChecked(True)
    assert dialog.marker_y == 300
    assert dialog.get_auto_y() is True


def test_auto_flags_report_checkbox_state(picker):
    dialog = picker()
    dialog.auto_x_check.setChecked(True)
    dialog.auto_y_check.setChecked(True)
    assert dialog.get_auto_x() is True
    assert dialog.get_auto_y() is True


# ----------------------------------------------------------------------
# Координаты, поля и предпросмотр
# ----------------------------------------------------------------------
def test_coord_spins_move_marker_and_disable_auto(picker):
    dialog = picker()
    dialog.auto_x_check.setChecked(True)
    dialog.coord_x_spin.setValue(222)
    dialog.coord_y_spin.setValue(111)
    assert dialog.get_point() == (222, 111)
    assert dialog.get_auto_x() is False
    assert dialog.point_changed is True


def test_coord_changes_ignored_while_loading(picker):
    dialog = picker()
    dialog._loading_coords = True
    dialog._on_coord_x_changed(10)
    dialog._on_coord_y_changed(10)
    assert dialog.get_point() == (400, 300)


def test_margin_change_moves_auto_anchor_and_keeps_safe_area(picker):
    dialog = picker()
    dialog.auto_x_check.setChecked(True)
    old_items = list(dialog.safe_area_items)
    dialog.margin_spin.setValue(80)
    assert dialog.get_margin() == 80
    assert dialog.marker_x == 80
    assert dialog.safe_area_items != old_items


def test_safe_area_checkbox_toggle(picker):
    dialog = picker()
    dialog.safe_check.setChecked(False)
    assert all(not item.isVisible() for item in dialog.safe_area_items)
    dialog.safe_check.setChecked(True)
    assert all(item.isVisible() for item in dialog.safe_area_items)


def test_font_size_and_spacing_update_render_config(picker):
    dialog = picker()
    dialog.font_size_spin.setValue(72)
    dialog.letter_spacing_spin.setValue(9)
    assert dialog.get_font_size() == 72
    assert dialog.get_letter_spacing() == 9
    assert dialog.render_config.font_size == 72
    assert dialog.render_config.letter_spacing == 9


def test_text_color_signal_updates_config(picker):
    dialog = picker()
    dialog.text_color_field.changed.emit((1, 2, 3, 128))
    assert dialog.get_text_color() == (1, 2, 3, 128)
    assert dialog.render_config.text_color == (1, 2, 3, 128)


def test_marker_color_signal_updates_pen(picker):
    dialog = picker()
    dialog.marker_color_field.changed.emit((200, 10, 20, 255))
    assert dialog.get_marker_color() == (200, 10, 20, 255)
    assert dialog.marker_pen.color().getRgb()[:3] == (200, 10, 20)


def test_safe_color_signal_rebuilds_items(picker):
    dialog = picker()
    old_items = list(dialog.safe_area_items)
    dialog.safe_color_field.changed.emit((5, 6, 7, 255))
    assert dialog.get_safe_area_color() == (5, 6, 7, 255)
    assert dialog.safe_area_items != old_items


def test_reset_style_restores_defaults(picker):
    dialog = picker()
    dialog.font_size_spin.setValue(120)
    dialog.letter_spacing_spin.setValue(15)
    dialog.margin_spin.setValue(90)
    dialog.reset_style()
    assert dialog.get_font_size() == 100
    assert dialog.get_letter_spacing() == 0
    assert dialog.get_margin() == 36
    assert dialog.get_text_color() == (0, 0, 0, 255)


def test_reset_style_without_config_is_noop(qapp, template):
    dialog = PointPickerDialog(template, render_config=None, fonts_data={})
    try:
        dialog.reset_style()
        assert dialog.get_font_size() == 100
    finally:
        dialog.close()
        dialog.deleteLater()


def test_preview_refresh_without_parts_keeps_base(picker):
    dialog = picker(preview_parts=[])
    assert dialog.preview_font is None
    dialog._render_preview()


def test_preview_falls_back_when_render_fails(picker, monkeypatch):
    dialog = picker()

    def boom(*args, **kwargs):
        raise RuntimeError("нет шрифта")

    monkeypatch.setattr(pp, "render_page", boom)
    dialog._render_preview()
    assert dialog.pixmap_item.pixmap().width() == 800


def test_scaled_render_config(picker):
    dialog = picker()
    scaled = dialog._scaled_render_config(dialog.render_config, 0.5)
    assert scaled.font_size == 24
    assert scaled.x == 50
    assert scaled.y == 100
    assert scaled.margin == 18
    assert dialog._scaled_render_config(None, 0.5) is None
    assert dialog._scaled_render_config(dialog.render_config, 1.0) is dialog.render_config


def test_load_preview_font_variants(picker, tmp_path):
    dialog = picker()
    assert dialog._load_preview_font(None) is None
    broken = RenderConfig(font_path=str(tmp_path / "nope.ttf"), font_size=10)
    assert dialog._load_preview_font(broken) is None


def test_pil_to_pixmap(picker):
    dialog = picker()
    pixmap = dialog._pil_to_pixmap(Image.new("RGB", (13, 7), (1, 2, 3)))
    assert isinstance(pixmap, QPixmap)
    assert pixmap.width() == 13
    assert pixmap.height() == 7


# ----------------------------------------------------------------------
# Масштаб и центрирование
# ----------------------------------------------------------------------
def test_zoom_and_fit(picker):
    dialog = picker()
    dialog.fit_to_view()
    base = dialog.scale_factor
    dialog.zoom_in()
    assert dialog.scale_factor > base
    dialog.zoom_out()
    assert dialog.scale_factor == pytest.approx(base)
    dialog.center_marker()
    assert dialog.get_point() == (400, 300)
    assert dialog.point_changed is True


def test_wheel_zooms(picker):
    dialog = picker()

    class Wheel:
        def __init__(self, delta):
            self._delta = delta
            self.accepted = False

        def angleDelta(self):
            return QPoint(0, self._delta)

        def accept(self):
            self.accepted = True

    up = Wheel(120)
    dialog.on_wheel(up)
    assert up.accepted is True
    scale = dialog.scale_factor
    down = Wheel(-120)
    dialog.on_wheel(down)
    assert dialog.scale_factor < scale


def test_show_event_fits_view(picker, qapp):
    dialog = picker()
    dialog.show()
    qapp.processEvents()
    assert dialog.scale_factor > 0


# ----------------------------------------------------------------------
# Клавиатура и мышь
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("key", "start", "delta"),
    [
        (Qt.Key_Left, (400, 300), (-1, 0)),
        (Qt.Key_Right, (400, 300), (1, 0)),
        (Qt.Key_Up, (400, 300), (0, -1)),
        (Qt.Key_Down, (400, 300), (0, 1)),
    ],
)
def test_arrow_keys_move_by_one(picker, key, start, delta):
    dialog = picker()
    assert dialog.get_point() == start
    event = QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier)
    dialog.on_key_press(event)
    assert dialog.get_point() == (start[0] + delta[0], start[1] + delta[1])


@pytest.mark.parametrize(
    ("modifier", "step"), [(Qt.ShiftModifier, 10), (Qt.ControlModifier, 50)]
)
def test_arrow_keys_step_with_modifiers(picker, modifier, step):
    dialog = picker()
    event = QKeyEvent(QEvent.KeyPress, Qt.Key_Right, modifier)
    dialog.on_key_press(event)
    assert dialog.get_point() == (400 + step, 300)


def test_arrow_key_clamps_at_edges(picker):
    dialog = picker(initial_x=0, initial_y=0)
    dialog.on_key_press(QKeyEvent(QEvent.KeyPress, Qt.Key_Left, Qt.NoModifier))
    dialog.on_key_press(QKeyEvent(QEvent.KeyPress, Qt.Key_Up, Qt.NoModifier))
    assert dialog.get_point() == (0, 0)

    dialog._on_coord_x_changed(799)
    dialog._on_coord_y_changed(599)
    dialog.on_key_press(QKeyEvent(QEvent.KeyPress, Qt.Key_Right, Qt.NoModifier))
    dialog.on_key_press(QKeyEvent(QEvent.KeyPress, Qt.Key_Down, Qt.NoModifier))
    assert dialog.get_point() == (799, 599)


def test_other_key_is_forwarded(picker):
    dialog = picker()
    event = QKeyEvent(QEvent.KeyPress, Qt.Key_A, Qt.NoModifier)
    dialog.on_key_press(event)
    assert dialog.get_point() == (400, 300)


def test_right_click_sets_point(picker):
    dialog = picker()
    event = mouse_event(
        QEvent.MouseButtonPress, (0, 0), button=Qt.RightButton, buttons=Qt.RightButton
    )
    dialog.on_mouse_press(event)
    assert dialog.get_point() == (0, 0)
    assert dialog.point_changed is True


def test_left_click_is_forwarded(picker):
    dialog = picker()
    event = mouse_event(
        QEvent.MouseButtonPress, (5, 5), button=Qt.LeftButton, buttons=Qt.LeftButton
    )
    dialog.on_mouse_press(event)
    assert dialog.get_point() == (400, 300)


def test_right_drag_moves_marker(picker):
    dialog = picker()
    event = mouse_event(
        QEvent.MouseMove, (10, 10), button=Qt.RightButton, buttons=Qt.RightButton
    )
    dialog.on_mouse_move(event)
    assert dialog.get_point() != (400, 300)
    assert dialog.point_changed is True


def test_alt_hover_shows_distance(picker):
    dialog = picker()
    event = mouse_event(QEvent.MouseMove, (10, 10), modifiers=Qt.AltModifier)
    dialog.on_mouse_move(event)
    assert "Дистанция" in dialog.info_label.text()


def test_plain_hover_is_forwarded(picker):
    dialog = picker()
    event = mouse_event(QEvent.MouseMove, (10, 10))
    dialog.on_mouse_move(event)
    assert dialog.get_point() == (400, 300)


# ----------------------------------------------------------------------
# Шрифты
# ----------------------------------------------------------------------
def test_font_combo_lists_families(picker):
    dialog = picker()
    assert dialog.font_combo.count() == 1
    assert dialog.font_combo.itemText(0) == "Arial"
    assert dialog.font_family == "Arial"
    assert dialog._selected_style == "Regular"


def test_style_changed_updates_path_and_tooltip(picker):
    dialog = picker()
    dialog.style_combo.setCurrentIndex(dialog.style_combo.findText("Bold"))
    assert dialog._selected_style == "Bold"
    assert dialog.font_combo.toolTip() == "Arial (Bold)"


def test_style_changed_ignores_empty_values(picker):
    dialog = picker()
    dialog._on_style_changed(-1)
    assert dialog._selected_style == "Regular"


def test_style_changed_ignores_loading(picker):
    dialog = picker()
    dialog._loading_font = True
    dialog._on_style_changed(0)
    assert dialog._selected_style == "Regular"


def test_style_changed_without_family(picker):
    dialog = picker()
    dialog.font_family = None
    dialog._on_style_changed(0)
    assert dialog._selected_style == "Regular"


def test_apply_font_text_selects_family(picker):
    dialog = picker()
    dialog._apply_font_text("Arial")
    assert dialog.font_family == "Arial"
    dialog._apply_font_text("arial")
    assert dialog.font_family == "Arial"


def test_apply_font_text_ignores_empty_and_unknown(picker):
    dialog = picker()
    dialog._apply_font_text("")
    dialog._apply_font_text("Нет такого шрифта")
    assert dialog.font_family == "Arial"


def test_apply_font_text_uses_file(picker, any_ttf):
    dialog = picker()
    dialog._apply_font_text(any_ttf)
    assert dialog.font_family is None
    assert dialog.font_combo.currentText().startswith("Файл:")
    assert dialog.get_font_path() == any_ttf


def test_normalize_font_text_exact_and_prefix(picker):
    dialog = picker()
    dialog.font_combo.setCurrentText("aria")
    dialog._normalize_font_text()
    assert dialog.font_family == "Arial"

    dialog.font_combo.setCurrentText("Ar")
    dialog._normalize_font_text()
    assert dialog.font_family == "Arial"


def test_normalize_font_text_empty_and_loading(picker):
    dialog = picker()
    dialog._loading_font = True
    dialog._normalize_font_text()
    dialog._loading_font = False
    dialog.font_combo.setCurrentText("")
    dialog._normalize_font_text()
    assert dialog.font_family == "Arial"


def test_font_changed_signal_selects_family(picker):
    dialog = picker()
    dialog._on_font_changed(-1)
    dialog._on_font_changed(0)
    assert dialog.font_family == "Arial"


def test_font_changed_ignores_loading_and_empty_data(picker):
    dialog = picker()
    dialog._loading_font = True
    dialog._on_font_changed(0)
    dialog._loading_font = False
    dialog.font_combo.insertItem(0, "Файл: fake.ttf", None)
    dialog._on_font_changed(0)
    assert dialog.font_family == "Arial"


def test_font_text_changed_ignored_while_loading(picker):
    dialog = picker()
    dialog._loading_font = True
    dialog._on_font_text_changed("Bold")
    assert dialog.font_family == "Arial"


def test_select_family_unknown_is_noop(picker):
    dialog = picker()
    dialog._select_family("Нет")
    assert dialog.font_family == "Arial"


def test_select_file_font_replaces_old_file_item(picker, any_ttf):
    dialog = picker()
    dialog._select_file_font(any_ttf)
    assert dialog.font_combo.count() == 2
    dialog._select_file_font(any_ttf)
    assert dialog.font_combo.count() == 2
    assert dialog.font_combo.currentText().startswith("Файл:")


def test_choose_font_file_uses_dialog(picker, any_ttf, monkeypatch):
    dialog = picker()
    monkeypatch.setattr(pp, "get_open_file_name", lambda *args: any_ttf)
    dialog.choose_font_file()
    assert dialog.get_font_path() == any_ttf


def test_choose_font_file_cancel(picker, monkeypatch):
    dialog = picker()
    monkeypatch.setattr(pp, "get_open_file_name", lambda *args: "")
    before = dialog.get_font_path()
    dialog.choose_font_file()
    assert dialog.get_font_path() == before


def test_choose_font_file_without_config(qapp, template, monkeypatch):
    dialog = PointPickerDialog(template, render_config=None, fonts_data={})
    called: list[bool] = []
    monkeypatch.setattr(pp, "get_open_file_name", lambda *args: called.append(True))
    try:
        dialog.choose_font_file()
        assert called == []
    finally:
        dialog.close()
        dialog.deleteLater()


def test_same_path(picker, any_ttf):
    dialog = picker()
    assert dialog._same_path(any_ttf, any_ttf) is True
    assert dialog._same_path(any_ttf, any_ttf + ".nope") is False


def test_populate_font_combo_without_matching_path_uses_file_item(picker, any_ttf, tmp_path):
    other = tmp_path / "other.ttf"
    other.write_bytes(Path(any_ttf).read_bytes())
    config = RenderConfig(font_path=str(other), font_size=20)
    dialog = picker(render_config=config)
    assert dialog.font_combo.itemText(0).startswith("Файл:")
    assert dialog.font_family is None


# ----------------------------------------------------------------------
# Мелочи API
# ----------------------------------------------------------------------
def test_getters_return_tuples(picker):
    dialog = picker()
    assert isinstance(dialog.get_text_color(), tuple)
    assert isinstance(dialog.get_marker_color(), tuple)
    assert isinstance(dialog.get_safe_area_color(), tuple)
    assert isinstance(dialog.get_font_path(), str)
    assert isinstance(dialog.get_margin(), int)


def test_draw_marker_updates_info_for_each_align(picker):
    dialog = picker()
    for align in ("left", "right", "center"):
        dialog.on_align_changed(align)
        assert "X=400" in dialog.info_label.text()
        assert len(dialog.marker_lines) == 3


def test_heading_and_field_row_helpers(picker):
    dialog = picker()
    heading = dialog._heading("Текст")
    assert heading.text() == "ТЕКСТ"
    row = dialog._field_row("Метка", dialog.font_size_spin, stretch=False)
    assert row.count() == 2


def test_no_render_config_still_populates_families(qapp, template, any_ttf):
    dialog = PointPickerDialog(
        template,
        render_config=None,
        fonts_data={"Arial": {"Regular": any_ttf}},
    )
    try:
        assert dialog.font_combo.count() == 1
        assert dialog.font_family == "Arial"
        dialog._refresh_render_config()
        assert dialog.render_config is None
    finally:
        dialog.close()
        dialog.deleteLater()


def test_unknown_align_falls_back_to_center(picker):
    dialog = picker(align="diagonal")
    assert dialog.get_align() == "center"
    assert dialog.align_buttons["center"].isChecked() is True


def test_theme_is_applied_when_property_set(picker):
    dialog = picker()
    dialog.setProperty("theme", "dark")
    dialog._apply_theme_to_children()


def test_style_changed_with_empty_or_missing_path(picker):
    dialog = picker()
    dialog.style_combo.addItem("Пусто", None)
    dialog._on_style_changed(dialog.style_combo.count() - 1)
    assert dialog._selected_style == "Regular"

    dialog.font_family = "Arial"
    dialog.style_combo.addItem("Призрак", "Призрак")
    dialog._on_style_changed(dialog.style_combo.count() - 1)
    assert dialog._selected_style == "Regular"


def test_same_path_falls_back_on_oserror(picker, monkeypatch):
    dialog = picker()

    def boom(self, *args, **kwargs):
        raise OSError("битый путь")

    monkeypatch.setattr(Path, "resolve", boom)
    assert dialog._same_path("одинаково", "одинаково") is True
    assert dialog._same_path("a", "b") is False


def test_scaled_render_config_keeps_non_numeric_fields(picker):
    dialog = picker()
    config = RenderConfig(font_path=dialog.get_font_path(), font_size=20, x="center", y=10)
    scaled = dialog._scaled_render_config(config, 0.5)
    assert scaled.x == "center"
    assert scaled.y == 5


def test_font_text_changed_matches_scanned_family(picker):
    dialog = picker()
    font_path = dialog.fonts_data["Arial"]["Regular"]
    dialog.fonts_data["Запасной"] = {"Regular": font_path}
    dialog._on_font_text_changed("запасной")
    assert dialog.font_family == "Запасной"
