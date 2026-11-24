"""ADS1115 differential pressure reader (bar).

Each sensor uses one differential pair (two analog inputs), so one chip
serves two sensors:

    channel 0 → address[0] (i2c-1 0x4A, pump), P0-P1
    channel 1 → address[0] (i2c-1 0x4A, pump), P2-P3
    channel 2 → address[1] (i2c-1 0x4B, catheter), P0-P1
    channel 3 → address[1] (i2c-1 0x4B, catheter), P2-P3

These chips are not the thermistor converters. Temperatures use i2c-1
0x48/0x49 and i2c-6 0x4A/0x4B. A missing catheter chip does not drop the
pump chip; each address is opened on its own.

Conversion matches the simple example: linear mV → bar.
The calibration anchors are the original sensor points (-11.5 psi / 75.0 psi).
"""

from __future__ import annotations

import threading
from typing import Dict, List, Optional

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


def mv_to_bar(
    mv: float,
    mv_lo: float = _MV_LO,
    bar_lo: float = _BAR_LO,
    mv_hi: float = _MV_HI,
    bar_hi: float = _BAR_HI,
) -> float:
    """Linear convert millivolts to bar between two calibration points."""
    return bar_lo + (mv - mv_lo) * (bar_hi - bar_lo) / (mv_hi - mv_lo)


class ADS1115PressureReader:
    """Read up to four differential pressure channels as bar."""

    def __init__(self, config: dict):
        ps_cfg = pressure_cfg(config)
        self.enabled = bool(ps_cfg.get("enabled", False))
        self.i2c_addresses = self._parse_addresses(ps_cfg)
        self.channels = [int(ch) for ch in ps_cfg.get("channels", [0, 1, 2, 3])]
        self.channel_labels = self._parse_labels(ps_cfg)
        self.gain = int(ps_cfg.get("gain", 16))
        self.data_rate = int(ps_cfg.get("data_rate", _DEFAULT_DATA_RATE))
        self.last_error: Optional[str] = None
        self.is_initialized = False

        cal = ps_cfg.get("calibration", {}) or {}
        self._mv_lo = float(cal.get("mv_lo", _MV_LO))
        self._bar_lo = self._calibration_bar(cal, "bar_lo", "psi_lo", _BAR_LO)
        self._mv_hi = float(cal.get("mv_hi", _MV_HI))
        self._bar_hi = self._calibration_bar(cal, "bar_hi", "psi_hi", _BAR_HI)

        self._i2c = None
        self._analog_inputs: Dict[int, object] = {}
        # Protects concurrent UI-tick + high-rate capture-thread reads.
        self._read_lock = threading.Lock()

        if not self.enabled:
            self.last_error = "ADS1115 pressure reader disabled by config"
            return

        try:
            import board  # type: ignore
            import busio  # type: ignore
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

            self._i2c = busio.I2C(board.SCL, board.SDA)
            ads_by_address: Dict[int, object] = {}
            errors: list[str] = []

            for address in self.i2c_addresses:
                try:
                    ads = ADS.ADS1115(self._i2c, address=address)
                    ads.gain = self.gain
                    ads.mode = Mode.SINGLE
                    try:
                        ads.data_rate = self.data_rate
                    except Exception:
                        pass
                    ads_by_address[address] = ads
                except Exception as exc:
                    errors.append(f"0x{address:X}: {exc}")

            for channel in self.channels:
                if channel < 0 or channel >= 4:
                    continue
                address = self._address_for_channel(channel)
                ads = ads_by_address.get(address)
                if ads is None:
                    continue
                pos_idx, neg_idx = _DIFF_PAIRS[channel % 2]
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

    @staticmethod
    def _parse_addresses(ps_cfg: dict) -> List[int]:
        raw = ps_cfg.get("i2c_addresses")
        if raw is None:
            single = ps_cfg.get("i2c_address")
            raw = [single] if single is not None else [0x4A, 0x4B]
        addresses: List[int] = []
        for item in raw:
            try:
                addresses.append(int(item))
            except (TypeError, ValueError):
                continue
        return addresses or [0x4A, 0x4B]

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

    def _address_for_channel(self, channel: int) -> int:
        chip_index = channel // 2
        if chip_index >= len(self.i2c_addresses):
            return self.i2c_addresses[-1]
        return self.i2c_addresses[chip_index]

    def _channel_label(self, channel: int) -> str:
        return self.channel_labels.get(channel, f"Pressure {channel + 1}")

    def read_pressures(self) -> Dict[str, float]:
        if not self.is_initialized:
            return {}
        with self._read_lock:
            values: Dict[str, float] = {}
            for channel, analog in self._analog_inputs.items():
                label = self._channel_label(channel)
                try:
                    mv = float(analog.voltage) * 1000.0
                    values[label] = mv_to_bar(
                        mv, self._mv_lo, self._bar_lo, self._mv_hi, self._bar_hi
                    )
                except Exception as exc:
                    self.last_error = f"Pressure read failed on channel {channel}: {exc}"
                    values[label] = float("nan")
            return values

    def cleanup(self) -> None:
        with self._read_lock:
            self._analog_inputs = {}
            self._i2c = None
            self.is_initialized = False
