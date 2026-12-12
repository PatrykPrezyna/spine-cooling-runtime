"""Interactive BCM GPIO switch for a Raspberry Pi 5.

Uses lgpio on the 40-pin header. Stop the main spine-cooling app first —
it owns the pump, compressor, and sensor pins.

Run:
  python examples/gpio_control.py

Then type pin + on/off, for example:
  19on
  16off
  q to quit
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

from stepper_driver import LGPIO_INSTALL_HELP, open_header_gpiochip  # noqa: E402

import lgpio  # noqa: E402

_CMD = re.compile(r"^(\d+)(on|off|high|low|hi|lo)$")


def _level_from_word(word: str) -> int:
    return 0 if word in ("off", "low", "lo") else 1


def _pinctrl_drive(pin: int, level: int) -> bool:
    """Drive the pin with the Pi 5 pinctrl tool when lgpio cannot claim it."""
    pinctrl = shutil.which("pinctrl")
    if pinctrl is None:
        return False
    drive = "dh" if level else "dl"
    result = subprocess.run(
        [pinctrl, "set", str(pin), "op", "pn", drive],
        check=False,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _error_text(rc: int) -> str:
    try:
        return str(lgpio.error_text(rc))
    except Exception:
        return str(rc)


def _set_pin(chip: int, claimed: set[int], pin: int, level: int) -> None:
    if pin < 0 or pin > 27:
        print(f"GPIO {pin} is out of range (0-27)")
        return
    if pin not in claimed:
        rc = lgpio.gpio_claim_output(chip, pin, level=level)
        if isinstance(rc, int) and rc < 0:
            print(f"GPIO {pin}: claim failed ({_error_text(rc)})")
            if _pinctrl_drive(pin, level):
                print(f"GPIO {pin}: pinctrl drove it {'HIGH' if level else 'LOW'}")
            else:
                print(
                    f"GPIO {pin} did not change. Stop the main app if it already "
                    "owns this pin."
                )
            return
        claimed.add(pin)
    else:
        rc = lgpio.gpio_write(chip, pin, level)
        if isinstance(rc, int) and rc < 0:
            print(f"GPIO {pin}: write failed ({_error_text(rc)})")
            return
    got = lgpio.gpio_read(chip, pin)
    word = "HIGH" if got else "LOW"
    print(f"GPIO {pin}: wrote {level}  read {got} {word}")


def main() -> int:
    try:
        chip = open_header_gpiochip()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        print(LGPIO_INSTALL_HELP, file=sys.stderr)
        return 1

    claimed: set[int] = set()
    try:
        print("Stop the cooling app first. It owns the pump and compressor pins.")
        print("type 19on / 16off (BCM pin + on|off), q to quit")
        while True:
            try:
                line = input("> ").strip().lower()
            except EOFError:
                print()
                break
            if not line:
                continue
            if line in ("q", "quit", "exit"):
                break
            match = _CMD.fullmatch(line.replace(" ", ""))
            if match is None:
                print("use e.g. 19on or 16off")
                continue
            pin = int(match.group(1))
            level = _level_from_word(match.group(2))
            _set_pin(chip, claimed, pin, level)
        return 0
    except KeyboardInterrupt:
        print()
        return 0
    finally:
        for pin in claimed:
            try:
                lgpio.gpio_free(chip, pin)
            except Exception:
                pass
        try:
            lgpio.gpiochip_close(chip)
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
