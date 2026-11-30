"""Отрисовка текста: запасные метрики и пустые входные данные."""

from __future__ import annotations

from PIL import ImageFont

from core.text_render import (
    BlockLayout,
    _font_metrics,
    check_text_bounds,
    measure_block,
    text_width,
)


class BrokenFont:
    def getmetrics(self):
        raise RuntimeError("нет метрик")

    def getlength(self, text):
        raise RuntimeError("нет длины")


def test_broken_font_metrics_and_width():
    font = BrokenFont()
    assert _font_metrics(font) == (0, 0)
    assert text_width("", font) == 0.0
    assert text_width("abc", font) == 0.0


def test_line_top_right_and_bottom(any_ttf):
    font = ImageFont.truetype(any_ttf, 16)
    metrics = measure_block(["a", "bb"], font, letter_spacing=1, line_spacing=5)
    layout = BlockLayout(metrics=metrics, left=10, top=20, align="center")
    assert layout.line_top(1) == 20 + metrics.line_heights[0] + 5
    assert layout.right == 10 + metrics.width
    assert layout.bottom == 20 + metrics.height
    assert layout.line_left(0) >= layout.left


def test_check_text_bounds_empty_lines(any_ttf):
    font = ImageFont.truetype(any_ttf, 16)
    assert check_text_bounds([], font, 0, "left", 0, 100, 10) == []
