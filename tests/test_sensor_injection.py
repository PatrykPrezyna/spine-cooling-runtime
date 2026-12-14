"""Unit tests for runtime sensor injection."""

import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from hardware_factory import build_hardware  # noqa: E402
from sensor_injection import (  # noqa: E402
    InjectablePressureReader,
    InjectableThermistorReader,
    SensorInjectionController,
    split_temperature_pages,
)


_TEST_CONFIG = {
    "alarms": {
        "csf_label": "CSF 2",
        "csf_low_temp_c": 28.0,
        "heat_ex_label": "Heat Ex",
        "heat_ex_min_c": -10.0,
        "leak_pressure_delta_min": 5.0,
    },
    "sensors": [
        {"name": "Level Low"},
        {"name": "Level Critical"},
        {"name": "Cartridge In Place"},
    ],
    "thermistor_sensors": {
        "labels": {0: "CSF 2", 1: "Heat Ex"},
    },
    "pressure_sensors": {
        "enabled": True,
        "i2c_addresses": [74, 75],
        "channels": [0, 1],
        "labels": {
            0: "Cartridge Input",
            1: "Cartridge Output",
        },
    },
    "simulation": {
        "csf_label": "CSF 2",
        "csf_initial_c": 37.0,
        "heat_ex_label": "Heat Ex",
        "heat_ex_initial_c": 22.0,
        "sensors": {
            "Cartridge In Place": True,
            "Level Low": True,
            "Level Critical": True,
        },
        "pressures": {"Cartridge Input": 20.0, "Cartridge Output": 15.0},
        "thermistors": {"CSF 2": 25.0, "Heat Ex": 22.0},
    },
}


class SensorInjectionTests(unittest.TestCase):
    def test_passthrough_when_not_simulated(self) -> None:
        controller = SensorInjectionController(_TEST_CONFIG)
        bundle = build_hardware(_TEST_CONFIG, simulation=True)
        wrapped = controller.wrap_bundle(bundle)

        states = wrapped.sensor_reader.read_all()
        self.assertTrue(states["Level Low"])

    def test_digital_override_when_simulated(self) -> None:
        controller = SensorInjectionController(_TEST_CONFIG)
        bundle = build_hardware(_TEST_CONFIG, simulation=True)
        wrapped = controller.wrap_bundle(bundle)

        controller.set_digital("Level Low", False)
        states = wrapped.sensor_reader.read_all()
        self.assertFalse(states["Level Low"])

    def test_temperature_override_when_simulated(self) -> None:
        controller = SensorInjectionController(_TEST_CONFIG)
        bundle = build_hardware(_TEST_CONFIG, simulation=True)
        wrapped = controller.wrap_bundle(bundle)

        controller.set_thermistor_raw("CSF 2", 30.0)
        controller._sync_thermistor_inner()
        temps = wrapped.thermistor_reader.read_temperatures()
        self.assertAlmostEqual(temps["CSF 2"], 30.0)

    def test_pressure_override_when_simulated(self) -> None:
        controller = SensorInjectionController(_TEST_CONFIG)
        bundle = build_hardware(_TEST_CONFIG, simulation=True)
        wrapped = controller.wrap_bundle(bundle)

        controller.set_pressure("Cartridge Input", 50.0)
        pressures = wrapped.pressure_reader.read_pressures()
        self.assertAlmostEqual(pressures["Cartridge Input"], 50.0)

    def test_override_keeps_adc_voltage(self) -> None:
        class _Thermistor:
            def read_temperature_sample(self) -> tuple[dict, dict]:
                return {"CSF 2": 25.0}, {"CSF 2": 1.234567}

        class _Pressure:
            def read_pressure_sample(self) -> tuple[dict, dict]:
                return {"Cartridge Input": 20.0}, {"Cartridge Input": 0.0125}

        controller = SensorInjectionController(_TEST_CONFIG)
        thermistor = InjectableThermistorReader(_Thermistor(), controller)
        pressure = InjectablePressureReader(_Pressure(), controller)
        controller.set_thermistor_raw("CSF 2", 30.0)
        controller.set_pressure("Cartridge Input", 50.0)

        temps, temp_volts = thermistor.read_temperature_sample()
        bars, pressure_volts = pressure.read_pressure_sample()
        self.assertAlmostEqual(temps["CSF 2"], 30.0)
        self.assertAlmostEqual(temp_volts["CSF 2"], 1.234567)
        self.assertAlmostEqual(bars["Cartridge Input"], 50.0)
        self.assertAlmostEqual(pressure_volts["Cartridge Input"], 0.0125)

    def test_clear_override_restores_passthrough(self) -> None:
        controller = SensorInjectionController(_TEST_CONFIG)
        bundle = build_hardware(_TEST_CONFIG, simulation=True)
        wrapped = controller.wrap_bundle(bundle)

        controller.set_digital("Level Low", False)
        controller.clear_override("digital", "Level Low")
        states = wrapped.sensor_reader.read_all()
        self.assertTrue(states["Level Low"])

    def test_simulated_temp_stays_frozen_during_physics(self) -> None:
        controller = SensorInjectionController(_TEST_CONFIG)
        bundle = build_hardware(_TEST_CONFIG, simulation=True)
        wrapped = controller.wrap_bundle(bundle)
        controller.set_thermistor_raw("CSF 2", 30.0)
        controller._sync_thermistor_inner()

        notify = getattr(wrapped.thermistor_reader, "notify_setpoint", None)
        self.assertIsNotNone(notify)
        notify(32.0, 1, True)
        temps = wrapped.thermistor_reader.read_temperatures()
        self.assertAlmostEqual(temps["CSF 2"], 30.0)


class TemperaturePageSplitTests(unittest.TestCase):
    def test_tip_through_coolplate_1_then_animals_and_status(self) -> None:
        page1, page2, status = split_temperature_pages(
            [
                "Tip",
                "Cartrige Out",
                "Catheter In",
                "Catheter Out",
                "Cartrige In",
                "Coolplate 2",
                "Coolplate 1",
                "Animal 1",
                "Animal 2",
                "Animal 3",
                "Animal 4",
                "Reserve",
            ]
        )
        self.assertEqual(
            page1,
            [
                "Tip",
                "Cartrige Out",
                "Catheter In",
                "Catheter Out",
                "Cartrige In",
                "Coolplate 1",
            ],
        )
        self.assertEqual(
            page2, ["Animal 1", "Animal 2", "Animal 3", "Animal 4", "Reserve"]
        )
        self.assertEqual(status, ["Coolplate 2", "Room Temp"])


if __name__ == "__main__":
    unittest.main()
