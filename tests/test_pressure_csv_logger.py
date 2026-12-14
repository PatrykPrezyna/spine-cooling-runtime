"""Tests for always-on high-rate pressure CSV capture."""

from __future__ import annotations

import csv
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from pressure_csv_logger import PressureCSVLogger, PressureCaptureLoop  # noqa: E402


_CONFIG = {
    "logging": {
        "directory": "unused",
        "pressure_filename_format": "%Y%m%d_%H%M%S_pressure_100Hz.csv",
    },
    "pressure_sensors": {
        "enabled": True,
        "sample_rate_hz": 10,
        "capture_rate_hz": 100,
        "channels": [0, 1, 2, 3],
        "labels": {
            0: "Cartridge Input",
            1: "Cartridge Output",
            2: "Pump Input",
            3: "Pump Output",
        },
    },
}


class PressureCsvLoggerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.config = dict(_CONFIG)
        self.config["logging"] = {
            **_CONFIG["logging"],
            "directory": self._tmpdir.name,
        }
        self.logger = PressureCSVLogger(self.config)

    def tearDown(self) -> None:
        if self.logger.is_logging:
            self.logger.stop_logging()
        self._tmpdir.cleanup()

    def test_header_includes_pump_set_speed(self) -> None:
        self.assertEqual(
            self.logger.header,
            [
                "timestamp",
                "peristaltic_pump_set_speed_rpm",
                "cartridge_input_bar",
                "cartridge_input_v",
                "cartridge_output_bar",
                "cartridge_output_v",
                "pump_input_bar",
                "pump_input_v",
                "pump_output_bar",
                "pump_output_v",
            ],
        )

    def test_log_is_noop_until_started(self) -> None:
        self.logger.log({"Cartridge Input": 1.0})
        self.assertEqual(list(Path(self._tmpdir.name).iterdir()), [])

    def test_start_creates_file_and_writes_rows(self) -> None:
        self.assertTrue(self.logger.start_logging())
        path = Path(self.logger.get_log_file_path() or "")
        self.assertTrue(path.exists())
        self.assertTrue(path.name.endswith("_pressure_100Hz.csv"))
        self.assertNotIn("_run", path.name)

        self.logger.log(
            {
                "Cartridge Input": -11.5,
                "Cartridge Output": 75.0,
                "Pump Input": 12.34,
                "Pump Output": 45.67,
            },
            peristaltic_pump_set_speed_rpm=60,
            voltages={
                "Cartridge Input": -0.014858,
                "Cartridge Output": 0.0969,
                "Pump Input": 0.0,
                "Pump Output": float("nan"),
            },
        )
        self.logger.stop_logging()

        with path.open(newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0], self.logger.header)
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            rows[1][1:],
            [
                "60.00",
                "-11.50",
                "-0.014858",
                "75.00",
                "0.096900",
                "12.34",
                "0.000000",
                "45.67",
                "",
            ],
        )

    def test_each_start_creates_a_new_file(self) -> None:
        self.assertTrue(self.logger.start_logging())
        first = Path(self.logger.get_log_file_path() or "")
        self.logger.log({"Cartridge Input": 1.0})
        self.logger.stop_logging()

        self.assertTrue(self.logger.start_logging())
        second = Path(self.logger.get_log_file_path() or "")
        self.logger.log({"Cartridge Input": 2.0})
        self.logger.stop_logging()

        self.assertNotEqual(first, second)
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())
        files = sorted(Path(self._tmpdir.name).glob("*_pressure_100Hz*.csv"))
        self.assertEqual(len(files), 2)

    def test_start_while_active_closes_previous_and_opens_new(self) -> None:
        self.assertTrue(self.logger.start_logging())
        first = Path(self.logger.get_log_file_path() or "")
        self.logger.log({"Cartridge Input": 1.0})

        self.assertTrue(self.logger.start_logging())
        second = Path(self.logger.get_log_file_path() or "")
        self.assertNotEqual(first, second)
        self.logger.stop_logging()

        with first.open(newline="") as handle:
            first_rows = list(csv.reader(handle))
        self.assertEqual(len(first_rows), 2)

    def test_capture_rate_hz_defaults_to_100(self) -> None:
        self.assertEqual(self.logger.capture_rate_hz, 100.0)

    def test_runs_are_numbered_within_one_session(self) -> None:
        names = []
        for _ in range(3):
            self.assertTrue(self.logger.start_logging())
            names.append(Path(self.logger.get_log_file_path() or "").name)
            self.logger.stop_logging()

        stamp = self.logger.session_start.strftime("%Y%m%d_%H%M%S")
        self.assertEqual(
            names,
            [
                f"{stamp}_pressure_100Hz.csv",
                f"{stamp}_pressure_100Hz_run02.csv",
                f"{stamp}_pressure_100Hz_run03.csv",
            ],
        )

    def test_filename_uses_session_start(self) -> None:
        session_start = datetime(2026, 8, 17, 16, 30, 45)
        logger = PressureCSVLogger(self.config, session_start=session_start)
        self.assertTrue(logger.start_logging())
        name = Path(logger.get_log_file_path() or "").name
        logger.stop_logging()
        self.assertEqual(name, "20260817_163045_pressure_100Hz.csv")

    def test_session_and_pressure_files_share_one_stamp(self) -> None:
        from csv_logger import CSVLogger
        from status_event_logger import StatusEventLogger

        session_start = datetime(2026, 8, 17, 16, 30, 45)
        config = {
            **self.config,
            "logging": {
                **self.config["logging"],
                "directory": self._tmpdir.name,
            },
        }
        session_logger = CSVLogger(config, session_start=session_start)
        pressure_logger = PressureCSVLogger(config, session_start=session_start)
        status_logger = StatusEventLogger(config, session_start=session_start)
        self.assertTrue(session_logger.start_logging())
        self.assertTrue(pressure_logger.start_logging())
        self.assertTrue(status_logger.start_logging())
        session_name = Path(session_logger.get_log_file_path() or "").name
        pressure_name = Path(pressure_logger.get_log_file_path() or "").name
        status_name = Path(status_logger.get_log_file_path() or "").name
        session_logger.stop_logging()
        pressure_logger.stop_logging()
        status_logger.stop_logging()

        stamp = "20260817_163045"
        self.assertEqual(session_name, f"{stamp}_sensors.csv")
        self.assertEqual(pressure_name, f"{stamp}_pressure_100Hz.csv")
        self.assertEqual(status_name, f"{stamp}_status_and_errors.csv")


class PressureCaptureLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.config = dict(_CONFIG)
        self.config["logging"] = {
            **_CONFIG["logging"],
            "directory": self._tmpdir.name,
        }
        self.logger = PressureCSVLogger(self.config)
        self.reads = 0

        def _read_pressure_sample() -> tuple[dict, dict]:
            self.reads += 1
            pressures = {
                "Cartridge Input": float(self.reads),
                "Cartridge Output": 0.0,
                "Pump Input": 0.0,
                "Pump Output": 0.0,
            }
            voltages = {
                "Cartridge Input": 0.012345,
                "Cartridge Output": 0.0,
                "Pump Input": 0.0,
                "Pump Output": 0.0,
            }
            return pressures, voltages

        self.reader = SimpleNamespace(read_pressure_sample=_read_pressure_sample)

    def tearDown(self) -> None:
        if self.logger.is_logging:
            self.logger.stop_logging()
        self._tmpdir.cleanup()

    def test_loop_runs_near_configured_rate(self) -> None:
        self.assertTrue(self.logger.start_logging())
        loop = PressureCaptureLoop(
            self.reader,
            self.logger,
            rate_hz=100.0,
            pump_set_speed_rpm_getter=lambda: 45,
        )
        loop.start()
        time.sleep(0.25)
        loop.stop()
        self.logger.stop_logging()

        # Allow some scheduling jitter; expect roughly 100 Hz over 0.25 s.
        self.assertGreaterEqual(self.reads, 15)
        self.assertLessEqual(self.reads, 40)

        path = Path(self.logger.get_log_file_path() or "")
        with path.open(newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0][1], "peristaltic_pump_set_speed_rpm")
        self.assertEqual(rows[0][3], "cartridge_input_v")
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual(rows[1][1], "45.00")
        self.assertEqual(rows[1][3], "0.012345")

    def test_accumulator_pops_one_finished_second(self) -> None:
        from pressure_csv_logger import PressureSecondAccumulator

        accumulator = PressureSecondAccumulator(window_s=10.0)
        accumulator.add(
            {"Pump In": 1.0, "Pump Out": float("nan")},
            {"Pump In": 0.01},
        )
        accumulator.add({"Pump In": 3.0}, {"Pump In": 0.03})
        self.assertIsNone(accumulator.pop())
        accumulator.window_s = 0.0
        accumulator.add({}, {})
        bars, volts = accumulator.pop()
        self.assertIsNone(accumulator.pop())
        self.assertAlmostEqual(bars["Pump In"]["mean"], 2.0)
        self.assertAlmostEqual(bars["Pump In"]["max"], 3.0)
        self.assertAlmostEqual(bars["Pump In"]["min"], 1.0)
        self.assertNotIn("Pump Out", bars)
        self.assertAlmostEqual(volts["Pump In"]["mean"], 0.02)
        self.assertAlmostEqual(volts["Pump In"]["max"], 0.03)
        self.assertAlmostEqual(volts["Pump In"]["min"], 0.01)


if __name__ == "__main__":
    unittest.main()
