"""The Pi 5 image must not keep the old RPi.GPIO extension."""

from __future__ import annotations

import sys
import tempfile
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
    def test_debian_rpi_lgpio_package_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            init = Path(tmp) / "GPIO" / "__init__.py"
            init.parent.mkdir()
            init.write_text("import lgpio\nVERSION = '0.7.2'\n", encoding="utf-8")
            module = _Module(str(init))
            self.assertFalse(is_legacy_rpi_gpio(module))
            reject_legacy_rpi_gpio(module)

    def test_old_extension_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            extension = root / "_GPIO.cpython-313-aarch64-linux-gnu.so"
            extension.write_bytes(b"")
            old_init = root / "GPIO" / "__init__.py"
            old_init.parent.mkdir()
            old_init.write_text("from RPi._GPIO import *\n", encoding="utf-8")
            for path in (extension, old_init):
                with self.subTest(path=path.name):
                    self.assertTrue(is_legacy_rpi_gpio(_Module(str(path))))
                    with self.assertRaises(RuntimeError):
                        reject_legacy_rpi_gpio(_Module(str(path)))
