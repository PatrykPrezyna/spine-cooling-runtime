"""ADS1115 differential pressure reader (bar).

Each clinical sensor uses one differential pair (two analog inputs), so one
chip serves two sensors, all on I2C bus 1:

    channel 0 → address[0] (i2c-1 0x4A, pump), P0-P1
    channel 1 → address[0] (i2c-1 0x4A, pump), P2-P3
    channel 2 → address[1] (i2c-1 0x4B, catheter), P0-P1
    channel 3 → address[1] (i2c-1 0x4B, catheter), P2-P3

Channels 4 and 5 are the animal-study pressure sensors. They are not part
of the clinical device. Both use the spare ADS1115 on I2C bus 3 at 0x48:
channel 4 is P0-P1 (Animal Pressure 1) and channel 5 is P2-P3 (Animal
Pressure 2). Bus 3 address 0x49 is flow, and 0x4A/0x4B are thermistors.
Bus 3 is GPIO 22/23 on a Pi 5.

These chips are not the thermistor converters. Temperatures use i2c-1
0x48/0x49 and i2c-3 0x4A/0x4B. A missing chip does not drop the others;
each address is opened on its own.

Conversion matches the simple example: linear mV → bar.
The calibration anchors are the original sensor points (-11.5 psi / 75.0 psi).
"""

from __future__ import annotations

import threading
from typing import Dict, Optional

from ads1115_thermistor_reader import _open_i2c_bus
from config_sections import pressure_cfg

# 1 psi = 6894.757293168 Pa; 1 bar = 1e5 Pa.
PSI_TO_BAR = 0.06894757293168

# Default calibration (same millivolt anchors as examples/ads1115_pressure.py).
_MV_LO, _PSI_LO = -14.858, -11.5
_MV_HI, _PSI_HI = 96.9, 75.0
_BAR_LO = _PSI_LO * PSI_TO_BAR
_BAR_HI = _PSI_HI * PSI_TO_BAR

# Differential pin pairs on one ADS1115.
_DIFF_PAIRS = (
    (0, 1),  # P0 - P1
    (2, 3),  # P2 - P3
)

# Fast enough for ~100 Hz × 4 single-shot channels (~400 conv/s).
_DEFAULT_DATA_RATE = 860

# Animal-study pressure. Not part of the clinical device.
# Both pairs are the spare ADS1115 on I2C bus 3 at 0x48.
ANIMAL_STUDY_CSF_CHANNEL = 4
ANIMAL_STUDY_PRESSURE_CHANNELS = (4, 5)
_ANIMAL_STUDY_BUS = 3
_ANIMAL_STUDY_ADDRESS = 0x48
_ANIMAL_STUDY_PAIRS = {4: 0, 5: 1}


def mv_to_bar(
    mv: float,
    mv_lo: float = _MV_LO,
    bar_lo: float = _BAR_LO,
    mv_hi: float = _MV_HI,
    bar_hi: float = _BAR_HI,
) -> float:
    """Linear convert millivolts to bar between two calibration points."""
    return bar_lo + (mv - mv_lo) * (bar_hi - bar_lo) / (mv_hi - mv_lo)


def channel_endpoints(ps_cfg: dict) -> dict[int, tuple[int, int, int]]:
    """Map each configured channel to ``(i2c_bus, address, diff_pair)``.

    Channels 0–3 stay on ``i2c_bus`` (default 1), two differential pairs per
    chip in ``i2c_addresses``. Channels 4 and 5 are the animal-study sensors
    and are fixed to I2C bus 3 address 0x48 (P0-P1, then P2-P3) unless
    ``channel_configs`` overrides the bus, address, or pair.
    """
    raw_channels = ps_cfg.get("channels", [0, 1, 2, 3])
    addresses = _address_list(ps_cfg)
    default_bus = int(ps_cfg.get("i2c_bus", 1))
    overrides = ps_cfg.get("channel_configs", {}) or {}
    endpoints: dict[int, tuple[int, int, int]] = {}

    for item in raw_channels:
        try:
            channel = int(item)
        except (TypeError, ValueError):
            continue
        cfg = overrides.get(channel)
        if cfg is None:
            cfg = overrides.get(str(channel))
        if not isinstance(cfg, dict):
            cfg = {}

        # Animal study only. Not a clinical pressure channel.
        if channel in _ANIMAL_STUDY_PAIRS:
            endpoints[channel] = (
                int(cfg.get("i2c_bus", _ANIMAL_STUDY_BUS)),
                int(cfg.get("i2c_address", _ANIMAL_STUDY_ADDRESS)),
                int(cfg.get("diff_pair", _ANIMAL_STUDY_PAIRS[channel])),
            )
            continue

        if channel < 0 or channel >= 4 or not addresses:
            continue
        chip_index = channel // 2
        if chip_index >= len(addresses):
            address = addresses[-1]
        else:
            address = addresses[chip_index]
        bus = int(cfg.get("i2c_bus", default_bus))
        if cfg.get("i2c_address") is not None:
            address = int(cfg["i2c_address"])
        pair = int(cfg.get("diff_pair", channel % 2))
        endpoints[channel] = (bus, address, pair)
    return endpoints


def _address_list(ps_cfg: dict) -> list[int]:
    raw = ps_cfg.get("i2c_addresses")
    if raw is None:
        single = ps_cfg.get("i2c_address")
        raw = [single] if single is not None else [0x4A, 0x4B]
    addresses: list[int] = []
    for item in raw:
        try:
            addresses.append(int(item))
        except (TypeError, ValueError):
            continue
    return addresses or [0x4A, 0x4B]


class ADS1115PressureReader:
    """Read differential pressure channels as bar.

    Channels 4 and 5 are animal-study pressure and are not clinical channels.
    """

    def __init__(self, config: dict):
        ps_cfg = pressure_cfg(config)
        self.enabled = bool(ps_cfg.get("enabled", False))
        self.i2c_addresses = _address_list(ps_cfg)
        self.channels = [int(ch) for ch in ps_cfg.get("channels", [0, 1, 2, 3])]
        self.channel_labels = self._parse_labels(ps_cfg)
        self.channel_endpoints = channel_endpoints(ps_cfg)
        # Channels 4 and 5 are animal-study only. The clinical channels are not.
        self.animal_study_only_channels = {
            channel
            for channel in self.channel_endpoints
            if channel in _ANIMAL_STUDY_PAIRS
        }
        self.gain = int(ps_cfg.get("gain", 16))
        self.data_rate = int(ps_cfg.get("data_rate", _DEFAULT_DATA_RATE))
        self.last_error: Optional[str] = None
        self.is_initialized = False

        cal = ps_cfg.get("calibration", {}) or {}
        self._mv_lo = float(cal.get("mv_lo", _MV_LO))
        self._bar_lo = self._calibration_bar(cal, "bar_lo", "psi_lo", _BAR_LO)
        self._mv_hi = float(cal.get("mv_hi", _MV_HI))
        self._bar_hi = self._calibration_bar(cal, "bar_hi", "psi_hi", _BAR_HI)

        self._i2c_by_bus: Dict[int, object] = {}
        self._analog_inputs: Dict[int, object] = {}
        # Protects concurrent UI-tick + high-rate capture-thread reads.
        self._read_lock = threading.Lock()

        if not self.enabled:
            self.last_error = "ADS1115 pressure reader disabled by config"
            return

        try:
            import adafruit_ads1x15.ads1115 as ADS  # type: ignore
            from adafruit_ads1x15.analog_in import AnalogIn  # type: ignore

            try:
                from adafruit_ads1x15.ads1x15 import Mode  # type: ignore
            except Exception:  # pragma: no cover
                from adafruit_ads1x15.ads1115 import Mode  # type: ignore

            pins = (
                getattr(ADS, "P0", 0),
                getattr(ADS, "P1", 1),
                getattr(ADS, "P2", 2),
                getattr(ADS, "P3", 3),
            )

            ads_by_chip: Dict[tuple, object] = {}
            failed_chips: set[tuple] = set()
            errors: list[str] = []

            for channel, (bus_id, address, pair) in self.channel_endpoints.items():
                chip_key = (int(bus_id), int(address))
                if chip_key in failed_chips:
                    continue
                ads = ads_by_chip.get(chip_key)
                if ads is None:
                    try:
                        ads = ADS.ADS1115(self._i2c_for(bus_id), address=address)
                        ads.gain = self.gain
                        ads.mode = Mode.SINGLE
                        try:
                            ads.data_rate = self.data_rate
                        except Exception:
                            pass
                        ads_by_chip[chip_key] = ads
                    except Exception as exc:
                        failed_chips.add(chip_key)
                        errors.append(
                            f"0x{address:X} on i2c-{int(bus_id)}: {exc}"
                        )
                        continue
                if pair not in (0, 1):
                    continue
                pos_idx, neg_idx = _DIFF_PAIRS[pair]
                self._analog_inputs[channel] = AnalogIn(
                    ads, pins[pos_idx], pins[neg_idx]
                )

            self.is_initialized = bool(self._analog_inputs)
            if errors:
                self.last_error = "; ".join(errors)
            if not self.is_initialized:
                self.last_error = (
                    self.last_error
                    or "No valid ADS1115 differential pressure channels configured"
                )
        except Exception as exc:
            self.last_error = f"ADS1115 pressure initialization failed: {exc}"

    @staticmethod
    def _calibration_bar(
        cal: dict, bar_key: str, psi_key: str, default: float
    ) -> float:
        if bar_key in cal:
            return float(cal[bar_key])
        if psi_key in cal:
            return float(cal[psi_key]) * PSI_TO_BAR
        return default

    def _i2c_for(self, bus_id: int):
        bus_id = int(bus_id)
        if bus_id not in self._i2c_by_bus:
            self._i2c_by_bus[bus_id] = _open_i2c_bus(bus_id)
        return self._i2c_by_bus[bus_id]

    @staticmethod
    def _parse_labels(ps_cfg: dict) -> Dict[int, str]:
        raw = ps_cfg.get("labels", {}) or {}
        labels: Dict[int, str] = {}
        for key, value in raw.items():
            try:
                labels[int(key)] = str(value)
            except (TypeError, ValueError):
                continue
        channel_configs = ps_cfg.get("channel_configs", {}) or {}
        for key, cfg in channel_configs.items():
            if not isinstance(cfg, dict) or not cfg.get("label"):
                continue
            try:
                labels[int(key)] = str(cfg["label"])
            except (TypeError, ValueError):
                continue
        return labels

    def _channel_label(self, channel: int) -> str:
        return self.channel_labels.get(channel, f"Pressure {channel + 1}")

    def read_pressures(self) -> Dict[str, float]:
        pressures, _voltages = self.read_pressure_sample()
        return pressures

    def read_pressure_sample(self) -> tuple[Dict[str, float], Dict[str, float]]:
        """Return ``(label → bar, label → ADC volts)`` from one conversion each.

        The voltage is ``AnalogIn.voltage`` before the linear mV → bar conversion.
        """
        if not self.is_initialized:
            return {}, {}
        with self._read_lock:
            pressures: Dict[str, float] = {}
            voltages: Dict[str, float] = {}
            for channel, analog in self._analog_inputs.items():
                label = self._channel_label(channel)
                try:
                    voltage_v = float(analog.voltage)
                except Exception as exc:
                    self.last_error = (
                        f"Pressure read failed on channel {channel}: {exc}"
                    )
                    pressures[label] = float("nan")
                    voltages[label] = float("nan")
                    continue
                voltages[label] = voltage_v
                try:
                    pressures[label] = mv_to_bar(
                        voltage_v * 1000.0,
                        self._mv_lo,
                        self._bar_lo,
                        self._mv_hi,
                        self._bar_hi,
                    )
                except Exception as exc:
                    self.last_error = (
                        f"Pressure read failed on channel {channel}: {exc}"
                    )
                    pressures[label] = float("nan")
            return pressures, voltages

    def cleanup(self) -> None:
        with self._read_lock:
            self._analog_inputs = {}
            self._i2c_by_bus = {}
            self.is_initialized = False
