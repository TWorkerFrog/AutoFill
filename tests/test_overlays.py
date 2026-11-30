from __future__ import annotations

import unittest

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGraphicsRectItem, QGraphicsScene

from ui.overlays import SAFE_AREA_COLOR, add_safe_area, safe_area_rect, set_safe_area_visible


class SafeAreaRectTests(unittest.TestCase):
    def test_zero_and_negative_margin_disable_guide(self):
        self.assertIsNone(safe_area_rect(900, 650, 0))
        self.assertIsNone(safe_area_rect(900, 650, -10))

    def test_rect_is_inset_by_margin(self):
        rect = safe_area_rect(900, 650, 36)
        self.assertIsNotNone(rect)
        assert rect is not None
        self.assertEqual(rect.x(), 36)
        self.assertEqual(rect.y(), 36)
        self.assertEqual(rect.width(), 827)
        self.assertEqual(rect.height(), 577)
        self.assertEqual(rect.right(), 863)
        self.assertEqual(rect.bottom(), 613)

    def test_large_margin_is_clamped_to_half_size(self):
        rect = safe_area_rect(1000, 800, 399)
        self.assertIsNotNone(rect)
        assert rect is not None
        self.assertEqual(rect.x(), 399)
        self.assertEqual(rect.y(), 399)
        self.assertEqual(rect.right(), 600)
        self.assertEqual(rect.bottom(), 400)

    def test_margin_equal_to_half_size_has_no_area(self):
        self.assertIsNone(safe_area_rect(900, 650, 325))
        self.assertIsNone(safe_area_rect(1000, 800, 400))

    def test_high_resolution_template(self):
        rect = safe_area_rect(6000, 4000, 100)
        self.assertIsNotNone(rect)
        assert rect is not None
        self.assertEqual(rect.x(), 100)
        self.assertEqual(rect.y(), 100)
        self.assertEqual(rect.right(), 5899)
        self.assertEqual(rect.bottom(), 3899)

    def test_too_small_image(self):
        self.assertIsNone(safe_area_rect(1, 100, 5))
        self.assertIsNone(safe_area_rect(100, 1, 5))


class SafeAreaItemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_add_safe_area_creates_cosmetic_item(self):
        scene = QGraphicsScene()
        items = add_safe_area(scene, 900, 650, 36)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertIsInstance(item, QGraphicsRectItem)
        self.assertTrue(item.pen().isCosmetic())
        self.assertEqual(item.pen().style().value if hasattr(item.pen().style(), "value") else item.pen().style(), 1)
        self.assertEqual(item.pen().widthF(), 0.9)
        self.assertEqual(item.zValue(), 10.0)
        self.assertEqual(item.rect(), safe_area_rect(900, 650, 36))
        self.assertIn(item, scene.items())

    def test_add_safe_area_custom_color_and_z(self):
        scene = QGraphicsScene()
        items = add_safe_area(scene, 900, 650, 36, z=42.0, color=QColor("#00FF00"))
        self.assertEqual(items[0].zValue(), 42.0)
        self.assertEqual(items[0].pen().color().name().upper(), "#00FF00")

    def test_add_safe_area_no_rect(self):
        scene = QGraphicsScene()
        self.assertEqual(add_safe_area(scene, 900, 650, 0), [])
        self.assertEqual(scene.items(), [])

    def test_set_safe_area_visible(self):
        scene = QGraphicsScene()
        items = add_safe_area(scene, 900, 650, 36)
        set_safe_area_visible(items, False)
        self.assertFalse(items[0].isVisible())
        set_safe_area_visible(items, True)
        self.assertTrue(items[0].isVisible())
        self.assertEqual(SAFE_AREA_COLOR.name().upper(), "#FA0909")


if __name__ == "__main__":
    unittest.main()
