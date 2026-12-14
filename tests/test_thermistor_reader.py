"""Unit tests for ADS1115 thermistor voltage → °C conversion."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ads1115_thermistor_reader import (  # noqa: E402
    ADS1115ThermistorReader,
    _PLATE_TABLE_CSV,
    chip_key_for_channel,
)
from config_sections import thermistor_cfg
from hardware_factory import build_hardware  # noqa: E402
from sensor_injection import (  # noqa: E402
    temperature_labels_from_config,
    thermistor_labels_from_config,
)
from thermistor_conversion import (  # noqa: E402
    DEFAULT_TABLE_CSV,
    load_rt_table,
    millivolts_to_celsius,
    voltage_to_celsius,
    voltage_to_r,
)


_CONFIG = {
    "sensors": [{"name": "Level Low"}],
    "thermistor_sensors": {
        "labels": {0: "CSF", 1: "Heat Ex"},
    },
    "pressure_sensors": {
        "enabled": True,
        "i2c_addresses": [74, 75],
        "channels": [0, 1, 2, 3],
        "labels": {
            0: "Cartridge Input",
            1: "Cartridge Output",
            2: "Pump Input",
            3: "Pump Output",
        },
    },
    "stepper_motor": {"max_speed_rpm": 120},
    "simulation": {
        "csf_label": "CSF",
        "csf_initial_c": 37.0,
        "thermistors": {"CSF": 36.5, "Heat Ex": 22.0},
        "pressures": {
            "Cartridge Input": 20.0,
            "Cartridge Output": 15.0,
            "Pump Input": 25.0,
            "Pump Output": 30.0,
        },
        "sensors": {"Level Low": True},
    },
}


class ThermistorConversionTests(unittest.TestCase):
    def test_table_file_exists(self) -> None:
        self.assertTrue(DEFAULT_TABLE_CSV.is_file(), str(DEFAULT_TABLE_CSV))

    def test_calibration_points(self) -> None:
        # Divider voltages implied by the 10kΩ column at 0 / 37 / 50 °C.
        for r_ohm, expected_c in ((32739.8, 0.0), (6014.23, 37.0), (3603.46, 50.0)):
            mv = 1000.0 * 2.5 * r_ohm / (100000.0 + r_ohm)
            self.assertAlmostEqual(millivolts_to_celsius(mv), expected_c, places=5)

    def test_25c_nominal(self) -> None:
        # At 25 °C, R = 10 kΩ → V = 2.5 * 10k / 110k.
        v = 2.5 * 10000.0 / 110000.0
        self.assertAlmostEqual(voltage_to_celsius(v), 25.0, places=5)

    def test_sample_returns_adc_voltage_with_temperature(self) -> None:
        # Channel 1 uses the default R–T table (channel 0 is the tip table).
        v = 2.5 * 10000.0 / 110000.0
        reader = ADS1115ThermistorReader(
            {"thermistor_sensors": {"labels": {1: "Heat Ex"}}}
        )
        reader._analog_inputs = {1: SimpleNamespace(voltage=v)}
        reader.is_initialized = True

        temperatures, voltages = reader.read_temperature_sample()
        self.assertAlmostEqual(voltages["Heat Ex"], v, places=6)
        self.assertAlmostEqual(temperatures["Heat Ex"], 25.0, places=5)
        self.assertAlmostEqual(reader.read_temperatures()["Heat Ex"], 25.0, places=5)

    def test_adjacent_interpolation(self) -> None:
        r_24 = 10450.1
        r_25 = 10000.0
        r_mid = (r_24 + r_25) / 2.0
        v = 2.5 * r_mid / (100000.0 + r_mid)
        self.assertAlmostEqual(voltage_to_celsius(v), 24.5, places=3)

    def test_voltage_to_r_roundtrip(self) -> None:
        r = 10000.0
        v = 2.5 * r / (100000.0 + r)
        self.assertAlmostEqual(voltage_to_r(v), r, places=6)

    def test_reader_loads_ma300_table(self) -> None:
        reader = ADS1115ThermistorReader({"thermistor_sensors": {"labels": {0: "CSF"}}})
        self.assertGreaterEqual(len(reader.rt_table), 2)
        self.assertAlmostEqual(reader.rt_table[0][1], 0.0)  # coldest first (highest R)
        self.assertAlmostEqual(reader.rt_table[-1][1], 50.0)

    def test_vishay_ntcascwe3103f_uses_rnom_column(self) -> None:
        table = load_rt_table(_PLATE_TABLE_CSV, r_col="Rnom [ohms]")
        r_25 = next(r for r, t in table if t == 25.0)
        self.assertAlmostEqual(r_25, 10000.0, places=2)
        self.assertAlmostEqual(
            millivolts_to_celsius(
                1000.0 * 2.5 * 10000.0 / (100000.0 + 10000.0),
                table,
            ),
            25.0,
            places=5,
        )

    def test_plate_channels_use_ntcascwe3103f_rnom(self) -> None:
        reader = ADS1115ThermistorReader(
            {"thermistor_sensors": {"labels": {5: "Plate 1", 6: "Plate 2"}}}
        )
        default_table = reader.rt_table
        plate_table = reader._table_for(5)
        self.assertIs(reader._table_for(6), plate_table)
        self.assertIsNot(plate_table, default_table)
        self.assertIsNot(plate_table, reader._table_for(0))
        self.assertIs(reader._table_for(1), default_table)
        r_25 = next(r for r, t in plate_table if t == 25.0)
        self.assertAlmostEqual(r_25, 10000.0, places=2)

    def test_tip_channel_uses_ab6n2_table(self) -> None:
        reader = ADS1115ThermistorReader({"thermistor_sensors": {"labels": {0: "Tip"}}})
        default_table = reader.rt_table
        tip_table = reader._table_for(0)
        other_table = reader._table_for(1)
        self.assertIs(other_table, default_table)
        self.assertIsNot(tip_table, default_table)
        # AB6N2: 14004 Ω at 37 °C (body-temp rating)
        r_37 = next(r for r, t in tip_table if t == 37.0)
        self.assertAlmostEqual(r_37, 14004.0, places=1)
        self.assertAlmostEqual(
            millivolts_to_celsius(
                1000.0 * 2.5 * 14004.0 / (100000.0 + 14004.0),
                tip_table,
            ),
            37.0,
            places=5,
        )


class ThermistorHardwareTests(unittest.TestCase):
    def test_temperature_labels_follow_thermistor_order(self) -> None:
        self.assertEqual(temperature_labels_from_config(_CONFIG), ["CSF", "Heat Ex"])
        self.assertEqual(thermistor_labels_from_config(_CONFIG), ["CSF", "Heat Ex"])

    def test_select_temperatures_uses_thermistor_labels(self) -> None:
        from sensor_injection import select_temperatures

        cfg = {
            **_CONFIG,
            "thermistor_sensors": {
                "labels": {
                    0: "CSF",
                    1: "Cart In",
                    2: "Heat Ex",
                    3: "Room Temp",
                },
            },
        }
        self.assertEqual(
            temperature_labels_from_config(cfg),
            ["CSF", "Cart In", "Heat Ex", "Room Temp"],
        )
        selected = select_temperatures(
            {"CSF": 30.0, "Cart In": 22.0, "Heat Ex": 18.0, "Room Temp": 21.5},
            cfg,
        )
        self.assertAlmostEqual(selected["CSF"], 30.0)
        self.assertAlmostEqual(selected["Cart In"], 22.0)
        self.assertAlmostEqual(selected["Heat Ex"], 18.0)
        self.assertAlmostEqual(selected["Room Temp"], 21.5)
        self.assertEqual(list(selected.keys()), ["CSF", "Cart In", "Heat Ex", "Room Temp"])

    def test_missing_thermistor_reading_is_nan(self) -> None:
        from sensor_injection import select_temperatures
        import math

        cfg = {
            "thermistor_sensors": {"labels": {0: "CSF", 1: "Room Temp"}},
        }
        selected = select_temperatures({"CSF": 37.0}, cfg)
        self.assertAlmostEqual(selected["CSF"], 37.0)
        self.assertTrue(math.isnan(selected["Room Temp"]))

    def test_sim_reads_thermistors_and_pressure_separately(self) -> None:
        bundle = build_hardware(_CONFIG, simulation=True)
        therms = bundle.thermistor_reader.read_temperatures()
        self.assertAlmostEqual(therms["CSF"], 36.5)
        self.assertAlmostEqual(therms["Heat Ex"], 22.0)

        pressures = bundle.pressure_reader.read_pressures()
        self.assertAlmostEqual(pressures["Cartridge Input"], 20.0)
        self.assertEqual(len(pressures), 4)

        bundle.thermistor_reader.cleanup()
        bundle.pressure_reader.cleanup()


class ExtraBusThermistorTests(unittest.TestCase):
    def test_channel_chips_use_i2c3_for_gpio22_23(self) -> None:
        self.assertEqual(chip_key_for_channel(0), (3, 0x4B))
        self.assertEqual(chip_key_for_channel(4), (3, 0x4A))
        self.assertEqual(chip_key_for_channel(8), (1, 0x48))
        self.assertEqual(chip_key_for_channel(11), (1, 0x48))
        self.assertEqual(chip_key_for_channel(12), (1, 0x49))
        self.assertEqual(chip_key_for_channel(15), (1, 0x49))

    def test_config_yaml_temperature_labels_follow_channels(self) -> None:
        import yaml

        with (PROJECT_ROOT / "config.yaml").open(encoding="utf-8") as fh:
            config = yaml.safe_load(fh)
        self.assertNotIn("temperature_sources", config)
        ts = thermistor_cfg(config)
        self.assertNotIn("i2c_addresses", ts)
        self.assertEqual(
            [ts["labels"][i] for i in range(8, 12)],
            ["Animal 1", "Animal 2", "Animal 3", "Animal 4"],
        )
        self.assertEqual(
            [ts["labels"][i] for i in range(12, 16)],
            ["Reserve 1", "Reserve 2", "Reserve 3", "Reserve 4"],
        )
        expected_ui = [ts["labels"][i] for i in sorted(ts["labels"])]
        self.assertEqual(temperature_labels_from_config(config), expected_ui)


if __name__ == "__main__":
    unittest.main()
