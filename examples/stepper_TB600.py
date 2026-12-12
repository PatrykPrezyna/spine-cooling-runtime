"""Move the TB6600 pump motor for 10 seconds. Raspberry Pi 5, lgpio pulses."""

import argparse
import sys
import time
from pathlib import Path

import lgpio

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
from stepper_driver import open_header_gpiochip, step_half_period_us  # noqa: E402

# TB6600 pin mapping (BCM)
PUL = 5
DIR = 25
ENA = 24

# Motor config
FULL_STEPS_PER_REV = 200
DEFAULT_MICROSTEPS = 4
MOVE_DURATION_SECONDS = 10.0


def _frequency_from_rpm(rpm: float, pulses_per_rev: int) -> float:
    """Convert RPM to pulse frequency in Hz."""
    return (rpm / 60.0) * pulses_per_rev


def _wait_until_idle(chip: int, step_pin: int, timeout_s: float) -> None:
    kind = getattr(lgpio, "TX_PWM", 0)
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        busy = lgpio.tx_busy(chip, step_pin, kind)
        if busy == 0:
            return
        time.sleep(0.001)


def _send_pulses(chip: int, step_pin: int, frequency_hz: float, pulse_count: int) -> None:
    """Send an exact number of step pulses using lgpio microsecond timing."""
    if pulse_count <= 0:
        return

    half = step_half_period_us(frequency_hz)
    # lgpio applies one pulse setting at a time when the cycle count is finite.
    # Keep each call modest so a stop or a ramp block can follow promptly.
    remaining = pulse_count
    max_chunk_pulses = 20000
    while remaining > 0:
        chunk = min(max_chunk_pulses, remaining)
        rc = lgpio.tx_pulse(chip, step_pin, half, half, 0, chunk)
        if isinstance(rc, int) and rc < 0:
            raise RuntimeError(
                f"lgpio tx_pulse failed ({lgpio.error_text(rc)})"
            )
        period_s = (2 * half) / 1_000_000.0
        _wait_until_idle(chip, step_pin, chunk * period_s + 1.0)
        remaining -= chunk


def move_fixed_time(speed_rpm: float, ramp_seconds: float, start_rpm: float, microsteps: int):
    """
    Move the motor for a fixed duration in one direction at the given speed.
    """
    pulses_per_rev = FULL_STEPS_PER_REV * microsteps
    target_frequency_hz = _frequency_from_rpm(speed_rpm, pulses_per_rev)
    total_pulses = int(round(MOVE_DURATION_SECONDS * target_frequency_hz))

    ramp_pulses = int(max(0, min(total_pulses, round(ramp_seconds * target_frequency_hz))))
    cruise_pulses = total_pulses - ramp_pulses

    chip = open_header_gpiochip()
    for pin, level in ((PUL, 0), (DIR, 0), (ENA, 0)):
        rc = lgpio.gpio_claim_output(chip, pin, level=level)
        if isinstance(rc, int) and rc < 0:
            raise RuntimeError(
                f"Could not claim GPIO {pin} ({lgpio.error_text(rc)})"
            )

    try:
        # Enable driver (active-low, same polarity as config.yaml).
        lgpio.gpio_write(chip, ENA, 0)
        lgpio.gpio_write(chip, DIR, 0)  # One fixed direction

        print(f"Speed: {speed_rpm:.1f} RPM")
        print(f"Ramp: {ramp_seconds:.2f} seconds")
        print(f"Ramp start speed: {start_rpm:.1f} RPM")
        print(f"Microsteps per full step: {microsteps}")
        print(f"Pulses/rev: {pulses_per_rev}")
        print(f"Target frequency: {target_frequency_hz:.2f} Hz")
        print(f"Move duration: {MOVE_DURATION_SECONDS:.2f} s")
        print(f"Total pulses: {total_pulses}")

        # Linear ramp split into small constant-frequency blocks.
        if ramp_pulses > 0:
            ramp_blocks = min(50, ramp_pulses)
            for block in range(ramp_blocks):
                start_idx = (block * ramp_pulses) // ramp_blocks
                end_idx = ((block + 1) * ramp_pulses) // ramp_blocks
                block_pulses = end_idx - start_idx
                if block_pulses <= 0:
                    continue
                alpha = (block + 1) / float(ramp_blocks)
                block_rpm = start_rpm + (speed_rpm - start_rpm) * alpha
                block_freq = _frequency_from_rpm(block_rpm, pulses_per_rev)
                _send_pulses(chip, PUL, block_freq, block_pulses)

        if cruise_pulses > 0:
            cruise_freq = _frequency_from_rpm(speed_rpm, pulses_per_rev)
            _send_pulses(chip, PUL, cruise_freq, cruise_pulses)

        lgpio.tx_pulse(chip, PUL, 0, 0, 0, 0)
        lgpio.gpio_write(chip, PUL, 0)
        lgpio.gpio_write(chip, ENA, 1)  # Disable driver
        print("Done: moved for 10 seconds.")
    finally:
        try:
            lgpio.tx_pulse(chip, PUL, 0, 0, 0, 0)
        except Exception:
            pass
        for pin in (PUL, DIR, ENA):
            try:
                lgpio.gpio_free(chip, pin)
            except Exception:
                pass
        try:
            lgpio.gpiochip_close(chip)
        except Exception:
            pass


def main():
    parser = argparse.ArgumentParser(
        description="Move TB6600 stepper for 10 seconds in one direction."
    )
    parser.add_argument(
        "--speed-rpm",
        "--speed_rpm",
        "--rpm",
        "--speed",
        dest="speed_rpm",
        type=float,
        default=60.0,
        help="Motor speed in RPM (default: 60).",
    )
    parser.add_argument(
        "--ramp-seconds",
        type=float,
        default=1.0,
        help="How many initial seconds to use for speed ramp-up (default: 1.0).",
    )
    parser.add_argument(
        "--start-rpm",
        type=float,
        default=10.0,
        help="Starting RPM for ramp-up phase (default: 10).",
    )
    parser.add_argument(
        "--microsteps",
        type=int,
        default=DEFAULT_MICROSTEPS,
        help="Microsteps per full step (default: 4).",
    )
    args = parser.parse_args()

    if args.speed_rpm <= 0:
        raise ValueError("speed-rpm must be > 0")
    if args.start_rpm <= 0:
        raise ValueError("start-rpm must be > 0")
    if args.start_rpm > args.speed_rpm:
        raise ValueError("start-rpm must be <= speed-rpm")
    if args.ramp_seconds < 0:
        raise ValueError("ramp-seconds must be >= 0")
    if args.microsteps <= 0:
        raise ValueError("microsteps must be > 0")
    if args.microsteps > 256:
        raise ValueError("microsteps looks too high; expected a driver setting like 1, 2, 4, 8, 16, 32...")

    move_fixed_time(
        args.speed_rpm,
        args.ramp_seconds,
        args.start_rpm,
        args.microsteps,
    )


if __name__ == "__main__":
    main()
