"""ADS1115 thermistor reader.

Hardware is fixed (not config):

- 12 single-ended channels on three chips, plus four reserve channels
- 0–3:  i2c-3 0x4B  (Tip is AIN0)
- 4–7:  i2c-3 0x4A  (Cartrige In is AIN0)
- 8–11: i2c-1 0x48  (Animal 1 is AIN0)
- 12–15: i2c-1 0x49  (Reserve 1 is AIN0)
- gain 1 (±4.096 V), 128 SPS, single-shot

PCB silkscreen TH1–TH16, in the same order as the UI:
Tip, Cartrige Out, Catheter In, Catheter Out, Cartrige In,
Coolplate 1, Coolplate 2, Room Temp, Animal 1–4, Reserve 1–4.
AIN0 is the first pin of each group of four.

- TH1–TH4   Tip, Cartrige Out, Catheter In, Catheter Out — i2c-3 0x4B AIN0–AIN3
- TH5–TH8   Cartrige In, Coolplate 1, Coolplate 2, Room Temp — i2c-3 0x4A AIN0–AIN3
- TH9–TH12  Animal 1, Animal 2, Animal 3, Animal 4 — i2c-1 0x48 AIN0–AIN3
- TH13–TH16 Reserve 1, Reserve 2, Reserve 3, Reserve 4 — i2c-1 0x49 AIN0–AIN3

Conversion is fixed: 2.5 V / 100 kΩ divider. MA300TA103C by default;
channel 0 (Tip) uses AB6N2; channels 5–6 (Coolplate 1 / Coolplate 2) use
NTCASCWE3103F ``Rnom``.

Only ``sensors.thermistors.labels`` is read from config (channel → name).
Older configs may still use top-level ``thermistor_sensors.labels``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple

from config_sections import thermistor_cfg
from thermistor_conversion import (
    DEFAULT_RS_OHM,
    DEFAULT_VREF_V,
    load_rt_table,
    millivolts_to_celsius,
)

ChipKey = Tuple[int, int]
RtPoint = Tuple[float, float]

# GPIO 22/23 on a Pi 5 is /dev/i2c-3 (dtoverlay=i2c3-pi5,pins_22_23).
_CHIPS: Tuple[ChipKey, ...] = (
    (3, 0x4B),
    (3, 0x4A),
    (1, 0x48),
    (1, 0x49),
)
_CHANNEL_COUNT = 16
_GAIN = 1
_DATA_RATE = 128
_TIP_CHANNEL = 0
_TIP_TABLE_CSV = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "calibration"
    / "Thermistor_AB6N2-GC14KA143E_37C.csv"
)
_TIP_R_COL = "Resistance_Ohm"
_PLATE_CHANNELS = frozenset((5, 6))
_PLATE_TABLE_CSV = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "calibration"
    / "Thermistor_NTCASCWE3103F.csv"
)
_PLATE_R_COL = "Rnom [ohms]"


def chip_key_for_channel(channel: int) -> ChipKey:
    return _CHIPS[int(channel) // 4]


def labels_from_config(config: dict) -> Dict[int, str]:
    raw = thermistor_cfg(config).get("labels") or {}
    labels: Dict[int, str] = {}
    for key, value in raw.items():
        try:
            labels[int(key)] = str(value)
        except (TypeError, ValueError):
            continue
    return labels


def _open_i2c_bus(bus_id: int):
    """Open Blinka I2C for ``/dev/i2c-<bus_id>``. Bus 1 uses the default pins."""
    bus_id = int(bus_id)
    if bus_id == 1:
        import board  # type: ignore
        import busio  # type: ignore

        return busio.I2C(board.SCL, board.SDA)
    from adafruit_extended_bus import ExtendedI2C  # type: ignore

    return ExtendedI2C(bus_id)


class ADS1115ThermistorReader:
    """Read the 12 thermistor channels and convert voltage to °C."""

    def __init__(self, config: dict):
        self.channel_labels = labels_from_config(config)
        self.rt_table: Sequence[RtPoint] = load_rt_table()
        self._tip_table: Sequence[RtPoint] = load_rt_table(
            _TIP_TABLE_CSV, r_col=_TIP_R_COL
        )
        self._plate_table: Sequence[RtPoint] = load_rt_table(
            _PLATE_TABLE_CSV, r_col=_PLATE_R_COL
        )
        self.last_error: Optional[str] = None
        self.is_initialized = False
        self._i2c_by_bus: Dict[int, object] = {}
        self._ads_by_chip: Dict[ChipKey, object] = {}
        self._analog_inputs: Dict[int, object] = {}

        try:
            import adafruit_ads1x15.ads1115 as ADS  # type: ignore
            from adafruit_ads1x15.analog_in import AnalogIn  # type: ignore

            try:
                from adafruit_ads1x15.ads1x15 import Mode  # type: ignore
            except Exception:  # pragma: no cover
                from adafruit_ads1x15.ads1115 import Mode  # type: ignore
        except Exception as exc:
            self.last_error = f"ADS1115 thermistor initialization failed: {exc}"
            return

        pins = (
            getattr(ADS, "P0", 0),
            getattr(ADS, "P1", 1),
            getattr(ADS, "P2", 2),
            getattr(ADS, "P3", 3),
        )
        errors: list[str] = []
        for bus_id, address in _CHIPS:
            try:
                ads = ADS.ADS1115(self._i2c_for(bus_id), address=address)
                ads.gain = _GAIN
                ads.data_rate = _DATA_RATE
                ads.mode = Mode.SINGLE
                self._ads_by_chip[(bus_id, address)] = ads
            except Exception as exc:
                errors.append(f"0x{address:X} on i2c-{bus_id}: {exc}")

        for channel in range(_CHANNEL_COUNT):
            ads = self._ads_by_chip.get(chip_key_for_channel(channel))
            if ads is None:
                continue
            self._analog_inputs[channel] = AnalogIn(ads, pins[channel % 4])

        self.is_initialized = bool(self._analog_inputs)
        if errors:
            self.last_error = "; ".join(errors)
        if not self.is_initialized:
            self.last_error = (
                self.last_error or "No ADS1115 thermistor channels opened"
            )

    def _i2c_for(self, bus_id: int):
        if bus_id not in self._i2c_by_bus:
            self._i2c_by_bus[bus_id] = _open_i2c_bus(bus_id)
        return self._i2c_by_bus[bus_id]

    def _label(self, channel: int) -> str:
        return self.channel_labels.get(channel, f"Therm {channel + 1}")

    def _table_for(self, channel: int) -> Sequence[RtPoint]:
        channel = int(channel)
        if channel == _TIP_CHANNEL:
            return self._tip_table
        if channel in _PLATE_CHANNELS:
            return self._plate_table
        return self.rt_table

    def read_temperatures(self) -> Dict[str, float]:
        temperatures, _voltages = self.read_temperature_sample()
        return temperatures

    def read_temperature_sample(self) -> Tuple[Dict[str, float], Dict[str, float]]:
        """Return ``(label → °C, label → ADC volts)`` from one conversion each.

        The voltage is ``AnalogIn.voltage`` before the divider is turned into °C.
        """
        if not self.is_initialized:
            return {}, {}
        temperatures: Dict[str, float] = {}
        voltages: Dict[str, float] = {}
        for channel, analog in self._analog_inputs.items():
            label = self._label(channel)
            try:
                voltage_v = float(analog.voltage)
            except Exception as exc:
                self.last_error = f"Thermistor read failed on channel {channel}: {exc}"
                temperatures[label] = float("nan")
                voltages[label] = float("nan")
                continue
            voltages[label] = voltage_v
            try:
                temperatures[label] = millivolts_to_celsius(
                    voltage_v * 1000.0,
                    self._table_for(channel),
                    vref_v=DEFAULT_VREF_V,
                    rs_ohm=DEFAULT_RS_OHM,
                )
            except Exception as exc:
                self.last_error = f"Thermistor read failed on channel {channel}: {exc}"
                temperatures[label] = float("nan")
        return temperatures, voltages

    def cleanup(self) -> None:
        self._analog_inputs = {}
        self._ads_by_chip = {}
        self._i2c_by_bus = {}
        self.is_initialized = False
