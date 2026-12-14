"""Standalone differential pressure readout for every sensor in config.yaml.

Follows ``sensors.pressure``: channels, labels, I2C bus, address, pin pair,
and calibration. One chip serves two sensors. Hit ENTER to stop.

    python examples/ads1115_pressure.py

Configured clinical sensors are on I2C bus 1. Channels 4 and 5 (Animal
Pressure 1 and Animal Pressure 2) are the animal-study sensors on I2C bus 3.
"""

from __future__ import annotations

import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import adafruit_ads1x15.ads1115 as ADS  # pyright: ignore[reportMissingImports]
import yaml  # pyright: ignore[reportMissingImports]
from adafruit_ads1x15.analog_in import AnalogIn  # pyright: ignore[reportMissingImports]

try:
    from adafruit_ads1x15.ads1x15 import Mode  # pyright: ignore[reportMissingImports]
except Exception:
    from adafruit_ads1x15.ads1115 import Mode  # pyright: ignore[reportMissingImports]

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
from ads1115_pressure_reader import (  # noqa: E402
    ADS1115PressureReader,
    PSI_TO_BAR,
    channel_endpoints,
    mv_to_bar,
)
from config_sections import pressure_cfg  # noqa: E402

SAMPLE_INTERVAL_S = 0.5  # 2 Hz print loop
_DIFF_PAIRS = ((0, 1), (2, 3))
_PAIR_NAMES = ("P0-P1", "P2-P3")

keep_going = True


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


def load_pressure_config() -> dict:
    config_path = _ROOT / "config.yaml"
    with config_path.open(encoding="utf-8") as handle:
        config = yaml.safe_load(handle)
    return pressure_cfg(config)


def calibration_kwargs(ps_cfg: dict) -> dict:
    """Calibration anchors from config. Missing keys keep the runtime defaults."""
    cal = ps_cfg.get("calibration") or {}
    kwargs: dict[str, float] = {}
    if "mv_lo" in cal:
        kwargs["mv_lo"] = float(cal["mv_lo"])
    if "mv_hi" in cal:
        kwargs["mv_hi"] = float(cal["mv_hi"])
    for bar_key, psi_key in (("bar_lo", "psi_lo"), ("bar_hi", "psi_hi")):
        if bar_key in cal:
            kwargs[bar_key] = float(cal[bar_key])
        elif psi_key in cal:
            kwargs[bar_key] = float(cal[psi_key]) * PSI_TO_BAR
    return kwargs


def open_sensors(
    ps_cfg: dict,
) -> tuple[list[tuple[int, str, int, int, str, AnalogIn]], list[str]]:
    """Open each configured channel. A missing chip does not drop the others."""
    endpoints = channel_endpoints(ps_cfg)
    labels = ADS1115PressureReader._parse_labels(ps_cfg)
    gain = int(ps_cfg.get("gain", 16))
    pins = [getattr(ADS, f"P{index}", index) for index in range(4)]
    i2c_by_bus: dict[int, object] = {}
    ads_by_chip: dict[tuple[int, int], object] = {}
    failed_chips: set[tuple[int, int]] = set()
    opened: list[tuple[int, str, int, int, str, AnalogIn]] = []
    errors: list[str] = []

    for item in ps_cfg.get("channels", [0, 1, 2, 3]):
        try:
            channel = int(item)
        except (TypeError, ValueError):
            errors.append(f"channel {item!r}: not an integer")
            continue
        endpoint = endpoints.get(channel)
        if endpoint is None:
            errors.append(f"channel {channel}: no I2C endpoint in config")
            continue
        bus_id, address, pair = endpoint
        if pair not in (0, 1):
            errors.append(f"channel {channel}: diff pair {pair} is not 0 or 1")
            continue
        chip_key = (int(bus_id), int(address))
        label = labels.get(channel, f"Pressure {channel + 1}")
        if chip_key in failed_chips:
            errors.append(
                f"{label}: skipped, i2c-{bus_id} 0x{address:X} did not open"
            )
            continue
        ads = ads_by_chip.get(chip_key)
        if ads is None:
            try:
                if bus_id not in i2c_by_bus:
                    i2c_by_bus[bus_id] = open_i2c(bus_id)
                ads = ADS.ADS1115(i2c_by_bus[bus_id], address=address)
                ads.gain = gain
                ads.mode = Mode.SINGLE
                ads_by_chip[chip_key] = ads
            except Exception as exc:
                failed_chips.add(chip_key)
                errors.append(f"i2c-{bus_id} 0x{address:X}: {exc}")
                continue
        pos, neg = _DIFF_PAIRS[pair]
        opened.append(
            (
                channel,
                label,
                int(bus_id),
                int(address),
                _PAIR_NAMES[pair],
                AnalogIn(ads, pins[pos], pins[neg]),
            )
        )
    return opened, errors


def main() -> None:
    ps_cfg = load_pressure_config()
    convert = calibration_kwargs(ps_cfg)
    sensors, errors = open_sensors(ps_cfg)
    for message in errors:
        print(message)
    if not sensors:
        raise SystemExit("No pressure sensors opened.")

    names = ", ".join(label for _channel, label, *_rest in sensors)
    print(
        f"Reading {len(sensors)} pressure sensors from config.yaml "
        f"({names}). Hit ENTER to exit."
    )
    threading.Thread(
        target=key_capture_thread, name="key_capture_thread", daemon=True
    ).start()

    label_width = max(len(label) for _channel, label, *_rest in sensors)
    while keep_going:
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        lines = [now]
        for _channel, label, bus_id, address, pair_name, sensor in sensors:
            where = f"i2c-{bus_id} 0x{address:X} {pair_name}"
            try:
                mv = float(sensor.voltage) * 1000.0
                bar = mv_to_bar(mv, **convert)
                lines.append(
                    f"  {label:<{label_width}}  {where}  "
                    f"{mv:8.2f} mV  {bar:7.2f} bar  raw={sensor.value}"
                )
            except Exception as exc:
                lines.append(f"  {label:<{label_width}}  {where}  ERR ({exc})")
        print("\n".join(lines))
        print()
        time.sleep(SAMPLE_INTERVAL_S)

    print()


if __name__ == "__main__":
    main()
