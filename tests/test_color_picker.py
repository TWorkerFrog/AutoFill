"""Пикер цвета: градиенты кэшируются и не пересчитываются на каждый кадр.

Раньше SV-квадрат и обе полосы пересоздавались построчно в Python на каждое
событие мыши. Это давало примерно 15 FPS при перетаскивании. Теперь очень
дешёвые ``QPainter`` + ``QLinearGradient`` собираются один раз и переиспользуются.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtWidgets import QAbstractSpinBox, QApplication  # noqa: E402

import resources_rc  # noqa: E402, F401
from ui.color_picker import (  # noqa: E402
    ColorPickerDialog,
    _alpha_percent,
    _GradientStrip,
    _SvSquare,
)


class ColorPickerCacheTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_no_nested_pixel_loops(self) -> None:
        source = (ROOT / "ui" / "color_picker.py").read_text(encoding="utf-8")
        self.assertNotIn("for y in range", source)
        self.assertEqual(source.count("setPixelColor("), 1)

    def test_sv_square_reuses_gradient_when_hue_unchanged(self) -> None:
        square = _SvSquare()
        square.resize(200, 160)
        square.set_color(0.25, 0.5, 0.5)
        cached = square._gradient
        self.assertIsInstance(cached, QPixmap)
        self.assertEqual((cached.width(), cached.height()), (200, 160))

        original = square._build_gradient
        calls: list[int] = []

        def counting_build() -> None:
            calls.append(1)
            original()

        square._build_gradient = counting_build
        square.set_color(0.25, 0.9, 0.2)
        self.assertEqual(calls, [])
        self.assertIs(square._gradient, cached)

        square.set_color(0.75, 0.9, 0.2)
        self.assertEqual(calls, [1])
        self.assertIsNot(square._gradient, cached)

    def test_gradient_strip_caches_builder_and_pixmap(self) -> None:
        strip = _GradientStrip(horizontal=True, fixed_size=16)
        strip.resize(300, 16)
        built: list[int] = []

        def builder(width: int, height: int) -> QPixmap:
            built.append(1)
            return QPixmap(width, height)

        self.assertFalse(strip.has_gradient())
        strip.set_gradient(builder)
        self.assertTrue(strip.has_gradient())
        self.assertEqual(len(built), 1)
        first = strip._pixmap
        self.assertIsInstance(first, QPixmap)

        strip.refresh_gradient()
        self.assertEqual(len(built), 2)
        self.assertIsNot(strip._pixmap, first)

    def test_alpha_spin_has_no_buttons_and_is_centered(self) -> None:
        dialog = ColorPickerDialog(None, "", (200, 100, 50, 255))
        spin = dialog.alpha_spin
        self.assertEqual(spin.buttonSymbols(), QAbstractSpinBox.NoButtons)
        self.assertEqual(spin.alignment() & Qt.AlignHorizontal_Mask, Qt.AlignHCenter)
        self.assertEqual(spin.suffix(), " %")
        self.assertEqual(spin.value(), 100)
        dialog.close()

    def test_alpha_percent_round_trip_is_stable(self) -> None:
        for alpha in range(256):
            percent = _alpha_percent(alpha)
            restored = round(percent * 255 / 100)
            self.assertEqual(_alpha_percent(restored), percent)

    def test_alpha_gradient_has_clean_monotonic_pixels(self) -> None:
        dialog = ColorPickerDialog(None, "", (200, 100, 50, 255))
        dialog.resize(404, 500)
        dialog.show()
        self.app.processEvents()
        image = dialog.alpha_strip._pixmap.toImage()
        width, height = image.width(), image.height()
        self.assertGreater(width, 100)

        first = image.pixelColor(0, height // 2)
        last = image.pixelColor(width - 1, height // 2)
        self.assertEqual(first.alpha(), 0)
        self.assertEqual(last.alpha(), 255)

        base = (last.red(), last.green(), last.blue())
        previous = -1
        for x in range(width):
            color = image.pixelColor(x, height // 2)
            self.assertGreaterEqual(color.alpha(), previous)
            previous = color.alpha()
            if color.alpha() >= 32:
                for actual, expected in zip(
                    (color.red(), color.green(), color.blue()), base, strict=True
                ):
                    self.assertLessEqual(abs(actual - expected), 6)
        dialog.close()

    def test_dialog_hue_strip_not_rebuilt_on_color_changes(self) -> None:
        dialog = ColorPickerDialog(None, "", (200, 100, 50, 255))
        dialog.resize(404, 500)
        hue_pixmap = dialog.hue_strip._pixmap
        alpha_pixmap = dialog.alpha_strip._pixmap
        self.assertIsInstance(hue_pixmap, QPixmap)
        self.assertIsInstance(alpha_pixmap, QPixmap)

        dialog._on_sv(0.3, 0.7)
        self.assertIs(dialog.hue_strip._pixmap, hue_pixmap)
        self.assertIsNot(dialog.alpha_strip._pixmap, alpha_pixmap)

        alpha_pixmap = dialog.alpha_strip._pixmap
        dialog._on_hue(0.6)
        self.assertIs(dialog.hue_strip._pixmap, hue_pixmap)
        self.assertIsNot(dialog.alpha_strip._pixmap, alpha_pixmap)
        dialog.close()


if __name__ == "__main__":
    unittest.main()
