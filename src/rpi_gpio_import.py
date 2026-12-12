"""Tell a Pi 5 install of the old RPi.GPIO library from rpi-lgpio.

Both packages are imported as ``RPi.GPIO``. The old one reads the Pi 4
peripheral address and raises ``Cannot determine SOC peripheral base address``
on a Pi 5. Raspberry Pi OS installs rpi-lgpio as ``RPi/GPIO/__init__.py``
and that file imports ``lgpio``.
"""

from pathlib import Path

LEGACY_RPI_GPIO_HELP = (
    "The installed RPi.GPIO is the old Pi 4 library. On a Pi 5 it stops with "
    "'Cannot determine SOC peripheral base address'. Replace it, then start again:\n"
    "  sudo apt install -y python3-lgpio python3-rpi-lgpio\n"
    "  pip uninstall -y RPi.GPIO lgpio rpi-lgpio"
)


def is_legacy_rpi_gpio(module: object) -> bool:
    """True when ``module`` is the C extension that does not run on a Pi 5."""
    path = str(getattr(module, "__file__", "") or "").replace("\\", "/")
    name = path.rsplit("/", 1)[-1]
    if name.startswith("_GPIO"):
        return True
    if name.startswith("GPIO") and name.endswith(".so"):
        return True
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")[:8000]
    except OSError:
        return False
    if "import lgpio" in text:
        return False
    return "_GPIO" in text or "peripheral base address" in text


def reject_legacy_rpi_gpio(module: object) -> None:
    if module is not None and is_legacy_rpi_gpio(module):
        raise RuntimeError(LEGACY_RPI_GPIO_HELP)
