"""SessionRecorder opens the three session CSVs under one stamp."""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from session_recorder import SessionRecorder  # noqa: E402


class _PressureReader:
    is_initialized = True

    def read_pressures(self) -> dict:
        return {}


class SessionRecorderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.config = {
            "logging": {
                "directory": self._tmpdir.name,
                "usb": {"enabled": False},
            },
            "thermistor_sensors": {"labels": {0: "CSF"}},
            "pressure_sensors": {
                "enabled": True,
                "channels": [0],
                "labels": {0: "Cartridge Input"},
            },
        }
        self.session_start = datetime(2026, 8, 19, 12, 58, 0)
        self.recorder = SessionRecorder(
            self.config,
            self.session_start,
            simulation=True,
        )

    def tearDown(self) -> None:
        self.recorder.stop()
        self._tmpdir.cleanup()

    def test_one_stamp_and_one_sensor_row(self) -> None:
        self.recorder.start_status_log()
        self.assertTrue(self.recorder.start_sensor_log())
        accumulator = self.recorder.pressure_accumulator
        accumulator.window_s = 10.0
        accumulator.add(
            {"Cartridge Input": 1.0},
            {"Cartridge Input": -0.02},
        )
        accumulator.add(
            {"Cartridge Input": 1.5},
            {"Cartridge Input": -0.01},
        )
        accumulator.window_s = 0.0
        accumulator.add({}, {})
        self.recorder.record_sensors(
            {},
            {"CSF": 36.5},
            peristaltic_pump_set_speed_rpm=10,
            set_temperature_c=32.0,
            compressor_cooling=1,
            flow_sensor_ml_per_min=None,
            temperature_voltages={"CSF": 1.25},
        )
        self.recorder.start_pressure_sampling(_PressureReader(), lambda: 0)
        folder = Path(self._tmpdir.name)
        self.assertFalse(any(path.name.startswith("20260819_125800_pressure") for path in folder.glob("*.csv")))
        self.assertTrue(self.recorder.set_fast_pressure_log(True))
        self.recorder.start_usb_mirror()
        self.recorder.stop()

        folder = Path(self._tmpdir.name)
        names = sorted(path.name for path in folder.glob("*.csv"))
        self.assertEqual(
            names,
            [
                "20260819_125800_pressure_100Hz.csv",
                "20260819_125800_sensors.csv",
                "20260819_125800_status_and_errors.csv",
            ],
        )

        with (folder / "20260819_125800_sensors.csv").open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["csf_c"], "36.500")
        self.assertEqual(rows[0]["csf_v"], "1.250000")
        self.assertEqual(rows[0]["set_temperature_c"], "32.000")
        self.assertEqual(rows[0]["cartridge_input_bar_mean"], "1.25")
        self.assertEqual(rows[0]["cartridge_input_bar_max"], "1.50")
        self.assertEqual(rows[0]["cartridge_input_bar_min"], "1.00")
        self.assertEqual(rows[0]["cartridge_input_v_mean"], "-0.015000")
        self.assertEqual(rows[0]["cartridge_input_v_max"], "-0.010000")
        self.assertEqual(rows[0]["cartridge_input_v_min"], "-0.020000")

    def test_log_pressure_false_skips_pressure_file(self) -> None:
        self.config["logging"]["log_pressure"] = False
        recorder = SessionRecorder(
            self.config,
            self.session_start,
            simulation=True,
        )
        self.addCleanup(recorder.stop)
        self.assertTrue(recorder.start_sensor_log())
        recorder.record_sensors({}, {"CSF": 36.5})
        recorder.start_pressure_sampling(_PressureReader(), lambda: 0)
        folder = Path(self._tmpdir.name)
        self.assertEqual(
            sorted(path.name for path in folder.glob("*.csv")),
            ["20260819_125800_sensors.csv"],
        )
        self.assertTrue(recorder.set_fast_pressure_log(True))
        recorder.stop()

        names = sorted(path.name for path in folder.glob("*.csv"))
        self.assertEqual(
            names,
            [
                "20260819_125800_pressure_100Hz.csv",
                "20260819_125800_sensors.csv",
            ],
        )
        with (folder / "20260819_125800_sensors.csv").open(newline="") as handle:
            header = next(csv.reader(handle))
        self.assertNotIn("cartridge_input_bar_mean", header)
        self.assertNotIn("cartridge_input_v_mean", header)
        self.assertIn("csf_v", header)
