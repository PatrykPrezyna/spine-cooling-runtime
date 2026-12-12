"""The Pi 5 image must not keep the old RPi.GPIO extension."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from rpi_gpio_import import is_legacy_rpi_gpio, reject_legacy_rpi_gpio  # noqa: E402


class _Module:
    def __init__(self, path: str):
        self.__file__ = path


class RpiGpioImportTests(unittest.TestCase):
    def test_rpi_lgpio_file_is_accepted(self) -> None:
        module = _Module("/home/spine/venv/lib/python3.13/site-packages/RPi/GPIO.py")
        self.assertFalse(is_legacy_rpi_gpio(module))
        reject_legacy_rpi_gpio(module)

    def test_old_extension_is_rejected(self) -> None:
        paths = (
            "/usr/lib/python3/dist-packages/RPi/_GPIO.cpython-313-aarch64-linux-gnu.so",
            "/usr/lib/python3/dist-packages/RPi/GPIO.so",
            "/usr/lib/python3/dist-packages/RPi/GPIO/__init__.py",
        )
        for path in paths:
            with self.subTest(path=path):
                self.assertTrue(is_legacy_rpi_gpio(_Module(path)))
                with self.assertRaises(RuntimeError):
                    reject_legacy_rpi_gpio(_Module(path))
