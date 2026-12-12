"""Tell a Pi 5 install of the old RPi.GPIO library from rpi-lgpio.

Both packages are imported as ``RPi.GPIO``. The old one reads the Pi 4
peripheral address and raises ``Cannot determine SOC peripheral base address``
on a Pi 5. ``rpi-lgpio`` is a single ``GPIO.py`` file.
"""

LEGACY_RPI_GPIO_HELP = (
    "The installed RPi.GPIO is the old Pi 4 library. On a Pi 5 it stops with "
    "'Cannot determine SOC peripheral base address'. Replace it, then start again:\n"
    "  sudo apt remove -y python3-rpi.gpio\n"
    "  pip uninstall -y RPi.GPIO\n"
    "  pip install 'rpi-lgpio>=0.6' 'lgpio>=0.2.2.0'"
)


def is_legacy_rpi_gpio(module: object) -> bool:
    """True when ``module`` is the C extension that does not run on a Pi 5."""
    path = str(getattr(module, "__file__", "") or "").replace("\\", "/")
    name = path.rsplit("/", 1)[-1]
    if name.startswith("_GPIO"):
        return True
    if name.startswith("GPIO") and name.endswith(".so"):
        return True
    return path.endswith("/GPIO/__init__.py")


def reject_legacy_rpi_gpio(module: object) -> None:
    if module is not None and is_legacy_rpi_gpio(module):
        raise RuntimeError(LEGACY_RPI_GPIO_HELP)
