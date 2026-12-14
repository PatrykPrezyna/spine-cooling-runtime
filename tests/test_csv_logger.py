"""Tests for CSV logging including pressure columns at the 10 Hz tick rate."""

from __future__ import annotations

import csv
import sys
import tempfile
import time
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from csv_logger import CSVLogger  # noqa: E402


_CONFIG = {
    "logging": {
        "directory": "unused",
        "sensors_filename_format": "%Y%m%d_%H%M%S_sensors.csv",
    },
    "thermistor_sensors": {
        "labels": {0: "CSF", 1: "Heat Ex"},
    },
    "pressure_sensors": {
        "enabled": True,
        "sample_rate_hz": 10,
        "channels": [0, 1, 2, 3],
        "labels": {
            0: "Cartridge Input",
            1: "Cartridge Output",
            2: "Pump Input",
            3: "Pump Output",
        },
    },
}


class CsvPressureLoggingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.config = dict(_CONFIG)
        self.config["logging"] = {
            **_CONFIG["logging"],
            "directory": self._tmpdir.name,
        }
        self.logger = CSVLogger(self.config)

    def tearDown(self) -> None:
        if self.logger.is_logging:
            self.logger.stop_logging()
        self._tmpdir.cleanup()

    def test_header_includes_pressure_bar_columns(self) -> None:
        self.assertIn("cartridge_input_bar_mean", self.logger.header)
        self.assertIn("cartridge_input_bar_max", self.logger.header)
        self.assertIn("cartridge_input_bar_min", self.logger.header)
        self.assertEqual(
            self.logger.header.index("cartridge_input_v_mean"),
            self.logger.header.index("cartridge_input_bar_min") + 1,
        )
        # Existing columns still present.
        self.assertIn("csf_c", self.logger.header)
        self.assertEqual(
            self.logger.header.index("csf_v"),
            self.logger.header.index("csf_c") + 1,
        )
        self.assertIn("compressor_cooling", self.logger.header)
        self.assertIn("flow_sensor_ml_per_min", self.logger.header)
        self.assertEqual(
            self.logger.header.index("flow_sensor_ml_per_min"),
            self.logger.header.index("pump_flow_ml_per_s") + 1,
        )

    def test_filename_uses_session_stamp_suffix(self) -> None:
        from datetime import datetime

        logger = CSVLogger(self.config, session_start=datetime(2026, 8, 19, 12, 58, 0))
        self.assertTrue(logger.start_logging())
        name = Path(logger.get_log_file_path() or "").name
        logger.stop_logging()
        self.assertEqual(name, "20260819_125800_sensors.csv")

    def test_log_writes_pressure_values_two_decimals(self) -> None:
        self.assertTrue(self.logger.start_logging())
        self.logger.log(
            sensor_states={},
            temperatures={"CSF": 37.0, "Heat Ex": 22.5},
            peristaltic_pump_set_speed_rpm=60,
            set_temperature_c=33.0,
            compressor_cooling=1,
            flow_sensor_ml_per_min=37.5,
            temperature_voltages={"CSF": 1.234567, "Heat Ex": float("nan")},
            pressure_stats={
                "Cartridge Input": {"mean": -11.5, "max": -10.0, "min": -12.0},
                "Cartridge Output": {"mean": 75.0, "max": 76.0, "min": 74.0},
                "Pump Input": {"mean": 12.345, "max": 13.0, "min": 12.0},
                "Pump Output": {
                    "mean": float("nan"),
                    "max": float("nan"),
                    "min": float("nan"),
                },
            },
            pressure_voltage_stats={
                "Cartridge Input": {"mean": -0.014858, "max": -0.01, "min": -0.02},
                "Cartridge Output": {"mean": 0.0969, "max": 0.1, "min": 0.09},
                "Pump Input": {"mean": 0.0, "max": 0.001, "min": -0.001},
            },
        )
        self.logger.stop_logging()

        path = Path(self.logger.get_log_file_path())
        self.assertTrue(path.exists())
        with path.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(len(rows), 2)  # header + one sample
        header, row = rows[0], rows[1]
        by_name = dict(zip(header, row))
        self.assertEqual(by_name["cartridge_input_bar_mean"], "-11.50")
        self.assertEqual(by_name["cartridge_input_bar_max"], "-10.00")
        self.assertEqual(by_name["cartridge_input_bar_min"], "-12.00")
        self.assertEqual(by_name["cartridge_output_bar_mean"], "75.00")
        self.assertEqual(by_name["pump_input_bar_mean"], "12.35")
        self.assertEqual(by_name["pump_output_bar_mean"], "")  # nan → blank
        self.assertEqual(by_name["cartridge_input_v_mean"], "-0.014858")
        self.assertEqual(by_name["cartridge_input_v_max"], "-0.010000")
        self.assertEqual(by_name["cartridge_input_v_min"], "-0.020000")
        self.assertEqual(by_name["csf_c"], "37.000")
        self.assertEqual(by_name["csf_v"], "1.234567")
        self.assertEqual(by_name["heat_ex_v"], "")  # nan → blank
        self.assertEqual(by_name["flow_sensor_ml_per_min"], "37.50")

    def test_ten_hz_burst_writes_expected_row_count(self) -> None:
        """Simulate ~10 Hz logging for 0.5 s → about 5 rows (+ header)."""
        self.assertTrue(self.logger.start_logging())
        interval_s = 0.1  # 10 Hz
        samples = 5
        t0 = time.perf_counter()
        for i in range(samples):
            self.logger.log(
                sensor_states={},
                temperatures={"CSF": 37.0 + i * 0.01, "Heat Ex": 22.0},
                peristaltic_pump_set_speed_rpm=30,
                set_temperature_c=33.0,
                compressor_cooling=0,
                pressure_stats={
                    "Cartridge Input": {
                        "mean": 10.0 + i,
                        "max": 10.5 + i,
                        "min": 9.5 + i,
                    },
                    "Pump Output": {"mean": 13.0 + i, "max": 13.0 + i, "min": 13.0 + i},
                },
            )
            time.sleep(interval_s)
        elapsed = time.perf_counter() - t0
        self.logger.stop_logging()

        path = Path(self.logger.get_log_file_path())
        with path.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(len(rows), samples + 1)
        # Timing sanity: 5 × 100 ms should be near 0.5 s (allow slack).
        self.assertGreaterEqual(elapsed, 0.45)
        self.assertLess(elapsed, 1.5)

        header = rows[0]
        last = dict(zip(header, rows[-1]))
        self.assertEqual(last["cartridge_input_bar_mean"], "14.00")
        self.assertEqual(last["cartridge_input_bar_max"], "14.50")
        self.assertEqual(last["pump_output_bar_mean"], "17.00")

    def test_log_without_pressures_still_writes_temp_row(self) -> None:
        self.assertTrue(self.logger.start_logging())
        self.logger.log(
            sensor_states={},
            temperatures={"CSF": 36.5, "Heat Ex": 21.0},
            peristaltic_pump_set_speed_rpm=0,
            set_temperature_c=33.0,
            compressor_cooling=0,
        )
        self.logger.stop_logging()

        path = Path(self.logger.get_log_file_path())
        with path.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        by_name = dict(zip(rows[0], rows[1]))
        self.assertEqual(by_name["csf_c"], "36.500")
        self.assertEqual(by_name["csf_v"], "")
        self.assertEqual(by_name["cartridge_input_bar_mean"], "")
        self.assertEqual(by_name["cartridge_input_bar_max"], "")
        self.assertEqual(by_name["cartridge_input_v_mean"], "")


class CsvOptionalColumnTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _config(self, **logging_flags: bool) -> dict:
        return {
            "logging": {
                "directory": self._tmpdir.name,
                "sensors_filename_format": "%Y%m%d_%H%M%S_sensors.csv",
                **logging_flags,
            },
            "thermistor_sensors": {
                "labels": {
                    0: "Tip",
                    1: "Animal 1",
                    2: "Reserve 1",
                    3: "Reserve 2",
                },
            },
            "pressure_sensors": {
                "enabled": True,
                "channels": [0, 1],
                "labels": {0: "Pump In", 1: "Pump Out"},
            },
        }

    def test_log_pressure_false_omits_pressure_columns(self) -> None:
        logger = CSVLogger(self._config(log_pressure=False))
        self.assertNotIn("pump_in_bar_mean", logger.header)
        self.assertNotIn("pump_in_v_mean", logger.header)
        self.assertNotIn("pump_out_bar_mean", logger.header)
        self.assertIn("tip_c", logger.header)
        self.assertIn("tip_v", logger.header)
        self.assertTrue(logger.start_logging())
        logger.log(
            sensor_states={},
            temperatures={"Tip": 36.5, "Reserve 1": 25.0},
            pressure_stats={
                "Pump In": {"mean": 1.5, "max": 1.6, "min": 1.4},
                "Pump Out": {"mean": 2.0, "max": 2.1, "min": 1.9},
            },
        )
        logger.stop_logging()
        path = Path(logger.get_log_file_path())
        with path.open(newline="", encoding="utf-8") as fh:
            header = next(csv.reader(fh))
        self.assertFalse(any(column.endswith("_bar_mean") for column in header))

    def test_log_reserve_temperatures_false_omits_reserve_columns(self) -> None:
        logger = CSVLogger(self._config(log_reserve_temperatures=False))
        self.assertIn("tip_c", logger.header)
        self.assertIn("tip_v", logger.header)
        self.assertIn("animal_1_c", logger.header)
        self.assertNotIn("reserve_1_c", logger.header)
        self.assertNotIn("reserve_1_v", logger.header)
        self.assertNotIn("reserve_2_c", logger.header)
        self.assertIn("pump_in_bar_mean", logger.header)
        self.assertTrue(logger.start_logging())
        logger.log(
            sensor_states={},
            temperatures={
                "Tip": 36.5,
                "Animal 1": 37.0,
                "Reserve 1": 25.0,
                "Reserve 2": 24.0,
            },
        )
        logger.stop_logging()
        path = Path(logger.get_log_file_path())
        with path.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        by_name = dict(zip(rows[0], rows[1]))
        self.assertEqual(by_name["tip_c"], "36.500")
        self.assertEqual(by_name["animal_1_c"], "37.000")
        self.assertNotIn("reserve_1_c", by_name)


if __name__ == "__main__":
    unittest.main()
