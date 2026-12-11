"""Scan both I2C buses for a differential pressure sensor.

Opens every ADS1115 at 0x48-0x4B on bus 1 and bus 6 and reads both
differential pairs (P0-P1 and P2-P3). A missing chip is printed once and
skipped. A channel that moves while you pump is highlighted, so a sensor
on the wrong bus, chip, or pair still shows up.

Expected clinical wiring (the scan does not require it):

    i2c-1 0x4A P0-P1  Pump In
    i2c-1 0x4A P2-P3  Pump Out
    i2c-1 0x4B P0-P1  Catheter In
    i2c-1 0x4B P2-P3  Catheter Out

Hit ENTER to stop. Pass a bus number to read only that bus:

    python examples/ads1115_pressure_scan.py
    python examples/ads1115_pressure_scan.py 1
    python examples/ads1115_pressure_scan.py 6
"""

from __future__ import annotations

import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import adafruit_ads1x15.ads1115 as ADS  # pyright: ignore[reportMissingImports]
from adafruit_ads1x15.analog_in import AnalogIn  # pyright: ignore[reportMissingImports]

try:
    from adafruit_ads1x15.ads1x15 import Mode  # pyright: ignore[reportMissingImports]
except Exception:
    from adafruit_ads1x15.ads1115 import Mode  # pyright: ignore[reportMissingImports]

BUSES = (1, 6)
ADDRESSES = (0x48, 0x49, 0x4A, 0x4B)
CHIPS = tuple((bus_id, address) for bus_id in BUSES for address in ADDRESSES)
PAIRS = ((0, 1, "P0-P1"), (2, 3, "P2-P3"))
GAIN = 16  # ±0.256 V, same as the runtime pressure reader
SAMPLE_INTERVAL_S = 0.5
# About 0.05 bar. Rest noise on a live sensor is well under this.
MOVE_MV = 1.0
RAIL_RAW = 32760

# Linear calibration: mV -> bar (same anchors as examples/ads1115_pressure.py).
MV_LO, PSI_LO = -14.858, -11.5
MV_HI, PSI_HI = 96.9, 75.0
PSI_TO_BAR = 0.06894757293168
BAR_LO, BAR_HI = PSI_LO * PSI_TO_BAR, PSI_HI * PSI_TO_BAR

_MARK_ON = "\033[1;30;103m"
_MARK_OFF = "\033[0m"

keep_going = True


def mv_to_bar(mv: float) -> float:
    return BAR_LO + (mv - MV_LO) * (BAR_HI - BAR_LO) / (MV_HI - MV_LO)


def key_capture_thread() -> None:
    global keep_going
    input()
    keep_going = False


def open_i2c(bus_id: int):
    """Open Blinka I2C for ``/dev/i2c-<bus_id>``. Bus 1 uses the default pins."""
    if int(bus_id) == 1:
        import board  # pyright: ignore[reportMissingImports]
        import busio  # pyright: ignore[reportMissingImports]

        return busio.I2C(board.SCL, board.SDA)
    from adafruit_extended_bus import ExtendedI2C  # pyright: ignore[reportMissingImports]

    return ExtendedI2C(int(bus_id))


def parse_buses(argv: list[str]) -> set[int] | None:
    """None means both buses. Otherwise a set of bus numbers from argv."""
    if not argv:
        return None
    buses: set[int] = set()
    for arg in argv:
        try:
            buses.add(int(arg))
        except ValueError:
            raise SystemExit(f"Usage: {Path(__file__).name} [bus ...]") from None
    return buses


def open_chips(
    wanted_buses: set[int] | None = None,
) -> tuple[list[tuple[int, int, list[tuple[str, AnalogIn]]]], list[str]]:
    """Open each chip. Failed buses and chips are reported, not fatal."""
    pins = [getattr(ADS, f"P{i}", i) for i in range(4)]
    i2c_by_bus: dict[int, object] = {}
    opened: list[tuple[int, int, list[tuple[str, AnalogIn]]]] = []
    errors: list[str] = []

    for bus_id, address in CHIPS:
        if wanted_buses is not None and bus_id not in wanted_buses:
            continue
        try:
            if bus_id not in i2c_by_bus:
                i2c_by_bus[bus_id] = open_i2c(bus_id)
            ads = ADS.ADS1115(i2c_by_bus[bus_id], address=address)
            ads.gain = GAIN
            ads.mode = Mode.SINGLE
            pairs = [
                (name, AnalogIn(ads, pins[pos], pins[neg]))
                for pos, neg, name in PAIRS
            ]
            opened.append((bus_id, address, pairs))
        except Exception as exc:
            errors.append(f"i2c-{bus_id} 0x{address:X}: {exc}")
    return opened, errors


def mark(text: str) -> str:
    """Yellow highlight on a terminal; asterisks if color is not available."""
    if sys.stdout.isatty():
        return f"{_MARK_ON} {text} {_MARK_OFF}"
    return f"** {text} **"


def read_pair(sensor: AnalogIn) -> tuple[float, float, int] | None:
    try:
        raw = int(sensor.value)
        mv = float(sensor.voltage) * 1000.0
    except Exception:
        return None
    return mv, mv_to_bar(mv), raw


def format_pair(
    name: str,
    reading: tuple[float, float, int] | None,
    baseline_mv: float | None,
) -> tuple[str, str | None]:
    if reading is None:
        return f"{name}=ERR", None
    mv, bar, raw = reading
    railed = abs(raw) >= RAIL_RAW
    moved = baseline_mv is not None and abs(mv - baseline_mv) >= MOVE_MV
    delta = "" if baseline_mv is None else f" d={mv - baseline_mv:+.1f}mV"
    flag = " SAT" if railed else ""
    text = f"{name} {mv:+7.1f}mV {bar:+6.2f}bar raw={raw:+6d}{delta}{flag}"
    if moved:
        text = mark(text)
    note = None
    if moved and baseline_mv is not None:
        note = f"{mv - baseline_mv:+.1f}mV ({bar - mv_to_bar(baseline_mv):+.2f} bar)"
    return text, note


def main() -> None:
    wanted = parse_buses(sys.argv[1:])
    opened, errors = open_chips(wanted)
    for message in errors:
        print(message)
    if not opened:
        raise SystemExit("No ADS1115 chips opened.")

    n_pairs = sum(len(pairs) for _, _, pairs in opened)
    buses = sorted({bus_id for bus_id, _, _ in opened})
    bus_text = "bus " + ", ".join(str(bus_id) for bus_id in buses)
    print(
        f"Reading {n_pairs} differential pairs on {len(opened)} ADS1115s "
        f"({bus_text}, gain={GAIN}). "
        f"A move of {MOVE_MV:.0f} mV or more is highlighted. Hit ENTER to exit."
    )
    print("Pump with the sensor on the pipe. The pair that moves is the one connected.")
    threading.Thread(
        target=key_capture_thread, name="key_capture_thread", daemon=True
    ).start()

    baseline: dict[tuple[int, int, str], float] = {}
    while keep_going:
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        lines = [now]
        moved: list[str] = []
        for bus_id, address, pairs in opened:
            parts: list[str] = []
            for name, sensor in pairs:
                key = (bus_id, address, name)
                reading = read_pair(sensor)
                if reading is not None and key not in baseline:
                    baseline[key] = reading[0]
                text, note = format_pair(name, reading, baseline.get(key))
                parts.append(text)
                if note is not None:
                    moved.append(f"i2c-{bus_id} 0x{address:X} {name} {note}")
            lines.append(f"  i2c-{bus_id} 0x{address:X}  " + "   ".join(parts))
        if moved:
            lines.append("  " + mark("moved: " + " | ".join(moved)))
        print("\n".join(lines))
        print()
        time.sleep(SAMPLE_INTERVAL_S)

    print()


if __name__ == "__main__":
    main()
