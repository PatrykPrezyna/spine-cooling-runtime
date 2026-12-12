"""STEP pulse widths used by the Pi 5 lgpio driver."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from stepper_driver import (  # noqa: E402
    GpioUnavailableError,
    PigpioUnavailableError,
    step_half_period_us,
)


class StepPulseWidthTests(unittest.TestCase):
    def test_top_pump_speed_is_above_the_tx_pwm_cap(self) -> None:
        # config.yaml max is 390 RPM, 200 full steps, 16 microsteps = 20800 Hz.
        # lgpio tx_pwm rejects anything above 10 kHz, so this width must stay
        # short enough that the driver keeps using tx_pulse.
        half = step_half_period_us((390.0 / 60.0) * 200 * 16)
        self.assertEqual(half, 24)
        self.assertGreater(1_000_000.0 / (2 * half), 10_000.0)

    def test_widths_stay_inside_lgpio_limits(self) -> None:
        self.assertEqual(step_half_period_us(1.0), 500_000)
        self.assertEqual(step_half_period_us(1_000_000.0), 2)
        self.assertEqual(step_half_period_us(0.001), 500_000)

    def test_old_exception_name_still_matches(self) -> None:
        self.assertIs(PigpioUnavailableError, GpioUnavailableError)
