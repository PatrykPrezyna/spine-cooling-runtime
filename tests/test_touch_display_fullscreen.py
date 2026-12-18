"""Fullscreen must cover Touch Display 2, not stay an 800x480 window."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


class _Screen:
    def __init__(self, name: str, width: int, height: int):
        self._name = name
        self._width = width
        self._height = height

    def name(self) -> str:
        return self._name

    def size(self):
        return self

    def width(self) -> int:
        return self._width

    def height(self) -> int:
        return self._height


class TouchDisplaySelectionTests(unittest.TestCase):
    def test_dsi_panel_wins_over_the_primary_hdmi_output(self) -> None:
        from gui import preferred_fullscreen_screen

        hdmi = _Screen("HDMI-A-1", 1920, 1080)
        touch = _Screen("DSI-1", 720, 1280)
        chosen = preferred_fullscreen_screen([hdmi, touch], primary=hdmi)
        self.assertIs(chosen, touch)

    def test_rotated_touch_display_is_recognized_without_a_dsi_name(self) -> None:
        from gui import is_touch_display_2, preferred_fullscreen_screen

        panel = _Screen("Unknown-1", 1280, 720)
        desktop = _Screen("HDMI-A-1", 1920, 1080)
        self.assertTrue(is_touch_display_2(panel))
        self.assertIs(
            preferred_fullscreen_screen([desktop, panel], primary=desktop),
            panel,
        )

    def test_original_800x480_panel_is_not_scaled(self) -> None:
        from gui import is_touch_display_2

        self.assertFalse(is_touch_display_2(_Screen("DSI-1", 800, 480)))

    def test_landscape_panel_fills_the_short_edge(self) -> None:
        from PyQt6.QtCore import QRectF

        from gui import fit_transform

        mapped = fit_transform(1280, 720).mapRect(QRectF(0, 0, 800, 480))
        self.assertAlmostEqual(mapped.height(), 720, delta=1)
        self.assertAlmostEqual(mapped.width(), 1200, delta=1)
        self.assertAlmostEqual(mapped.center().x(), 640, delta=1)
        self.assertAlmostEqual(mapped.center().y(), 360, delta=1)

    def test_portrait_panel_fits_the_width(self) -> None:
        from PyQt6.QtCore import QRectF

        from gui import fit_transform

        mapped = fit_transform(720, 1280).mapRect(QRectF(0, 0, 800, 480))
        self.assertAlmostEqual(mapped.width(), 720, delta=1)
        self.assertAlmostEqual(mapped.height(), 432, delta=1)
        self.assertAlmostEqual(mapped.center().x(), 360, delta=1)
        self.assertAlmostEqual(mapped.center().y(), 640, delta=1)


class FittedViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except Exception as exc:
            raise unittest.SkipTest(f"PyQt6 unavailable on this host: {exc}") from exc
        cls._app = QApplication.instance() or QApplication([])

    def test_portrait_window_can_be_narrower_than_800(self) -> None:
        from PyQt6.QtWidgets import QMainWindow, QWidget

        from gui import SCREEN_HEIGHT, SCREEN_WIDTH, _FittedContentView

        content = QWidget()
        content.setFixedSize(SCREEN_WIDTH, SCREEN_HEIGHT)
        window = QMainWindow()
        window.setCentralWidget(_FittedContentView(content))
        window.setMinimumSize(720, 1280)
        window.setMaximumSize(720, 1280)
        window.show()
        self._app.processEvents()
        self.assertEqual(window.size().width(), 720)
        self.assertEqual(window.size().height(), 1280)
        window.close()

    def test_scaled_click_hits_the_widget_under_the_finger(self) -> None:
        from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QPushButton, QWidget

        from gui import SCREEN_HEIGHT, SCREEN_WIDTH, _FittedContentView

        content = QWidget()
        content.setFixedSize(SCREEN_WIDTH, SCREEN_HEIGHT)
        button = QPushButton("go", content)
        button.setGeometry(100, 80, 120, 60)
        hits: list[int] = []
        button.clicked.connect(lambda: hits.append(1))

        view = _FittedContentView(content)
        view.resize(1280, 720)
        view.show()
        self._app.processEvents()

        center = button.geometry().center()
        mapped = view.mapFromScene(QPointF(center.x(), center.y()))
        QTest.mouseClick(
            view.viewport(),
            Qt.MouseButton.LeftButton,
            pos=QPoint(int(mapped.x()), int(mapped.y())),
        )
        self._app.processEvents()
        self.assertEqual(hits, [1])

        mapped_rect = view.transform().mapRect(
            QRectF(0, 0, SCREEN_WIDTH, SCREEN_HEIGHT)
        )
        self.assertAlmostEqual(mapped_rect.height(), 720, delta=1)
        self.assertAlmostEqual(mapped_rect.x(), 40, delta=1)
        view.close()

    def test_fullscreen_toggle_does_not_drop_the_pages(self) -> None:
        import yaml

        from gui import SCREEN_HEIGHT, SCREEN_WIDTH, AppWindow

        config = yaml.safe_load((PROJECT_ROOT / "config.yaml").read_text(encoding="utf-8"))
        config["ui"]["fullscreen"] = True
        window = AppWindow(config)
        window._set_content_host(True)
        self.assertIsNotNone(window._fit_view)
        window._set_fullscreen_mode(False)
        self._app.processEvents()
        self.assertIsNone(window._fit_view)
        self.assertEqual(window.size().width(), SCREEN_WIDTH)
        self.assertEqual(window.size().height(), SCREEN_HEIGHT)
        window.state_label.setText("Ready")
        self.assertEqual(window.state_label.text(), "Ready")
        window.close()
