"""Pulse/dir/enable stepper driver (TB6600/TB600 style) for a Raspberry Pi 5.

STEP timing uses ``lgpio`` software pulses on the RP1 40-pin header. No GPIO
daemon is required. ``lgpio.tx_pwm`` stops at 10 kHz, and the pump's top
speed is about 20.8 kHz, so continuous motion uses ``tx_pulse`` widths.
"""

import time
from threading import Event, RLock, Thread
from typing import Optional

try:
    import lgpio  # type: ignore

    _LGPIO_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dep at runtime
    lgpio = None  # type: ignore
    _LGPIO_AVAILABLE = False

LGPIO_INSTALL_HELP = (
    "The Raspberry Pi 5 GPIO library is not available. On the Pi:\n"
    "  sudo apt install -y python3-lgpio liblgpio-dev\n"
    "  pip install lgpio rpi-lgpio\n"
    "The desktop user must be in the gpio group, then log out and back in:\n"
    "  sudo usermod -aG gpio \"$USER\""
)


def step_half_period_us(frequency_hz: float) -> int:
    """High and low time, in microseconds, for a 50% STEP square wave.

    Pulse times are integer microseconds in the range lgpio accepts
    (1 .. 999999). Two microseconds is the floor the TB6600 will still see.
    """
    freq = max(1.0, float(frequency_hz))
    half = int(round(1_000_000.0 / freq / 2.0))
    if half < 2:
        return 2
    if half > 999_999:
        return 999_999
    return half


def _chip_info(handle: int):
    if lgpio is None:
        return None
    try:
        return lgpio.gpio_get_chip_info(handle)
    except Exception:
        return None


def _chip_text(handle: int) -> str:
    info = _chip_info(handle)
    if isinstance(info, (list, tuple)):
        return " ".join(
            str(part) for part in info if not isinstance(part, (int, float))
        )
    if isinstance(info, str):
        return info
    return ""


def _chip_lines(handle: int) -> int:
    info = _chip_info(handle)
    if isinstance(info, (list, tuple)):
        counts = [part for part in info if isinstance(part, int) and part > 1]
        if counts:
            return int(counts[0])
    return 0


def open_header_gpiochip() -> int:
    """Open the gpiochip for the 40-pin header.

    Current Pi 5 kernels expose the RP1 header as a chip whose name contains
    ``rp1`` (usually ``/dev/gpiochip0``). Older Pi 5 images used gpiochip4.
    """
    if not _LGPIO_AVAILABLE or lgpio is None:
        raise GpioUnavailableError(LGPIO_INSTALL_HELP)

    fallback: Optional[int] = None
    for index in range(10):
        try:
            handle = lgpio.gpiochip_open(index)
        except Exception:
            continue
        if not isinstance(handle, int) or handle < 0:
            continue
        if "rp1" in _chip_text(handle).lower():
            if fallback is not None:
                try:
                    lgpio.gpiochip_close(fallback)
                except Exception:
                    pass
            return handle
        if fallback is None and _chip_lines(handle) >= 28:
            fallback = handle
            continue
        try:
            lgpio.gpiochip_close(handle)
        except Exception:
            pass
    if fallback is not None:
        return fallback
    raise GpioUnavailableError(
        "Could not open the 40-pin header gpiochip.\n\n" + LGPIO_INSTALL_HELP
    )


class GpioUnavailableError(RuntimeError):
    """Raised when lgpio or the 40-pin header is not available."""


# Existing startup code catches this name.
PigpioUnavailableError = GpioUnavailableError


class TB6600Driver:
    """
    Simple stepper driver using TB6600/TB600-style control lines:
    - STEP (PUL)
    - DIR
    - ENA
    """

    DRIVER_NAME = "TB6600"
    SUPPORTED_MICROSTEPPING = (1, 2, 4, 8, 16, 32, 64, 128, 256)

    def __init__(self, config: dict):
        """
        Initialize the simplified pulse/dir/enable driver.

        Args:
            config: Configuration dictionary. The relevant section is
                ``actuators.stepper_motor`` with a ``pins`` sub-section containing
                ``pul/step``, ``dir``, and ``ena/en_fault``.
        """
        from config_sections import actuator_device

        stepper_cfg = actuator_device(config, "stepper_motor")
        pins_cfg = stepper_cfg.get('pins', {})

        self.pin_enable: int = pins_cfg.get('ena', pins_cfg.get('en_fault', 24))
        self.pin_step: int = pins_cfg.get('pul', pins_cfg.get('step', 5))
        self.pin_dir: int = pins_cfg.get('dir', 25)
        self.en_active_high: bool = bool(stepper_cfg.get('en_active_high', True))
        self.steps_per_revolution: int = stepper_cfg.get('steps_per_revolution', 200)
        if int(self.steps_per_revolution) <= 0:
            raise ValueError("steps_per_revolution must be > 0")
        requested_microstepping = int(stepper_cfg.get('microstepping', 4))
        if requested_microstepping not in self.SUPPORTED_MICROSTEPPING:
            raise ValueError(
                "Unsupported microstepping value. "
                f"Expected one of {list(self.SUPPORTED_MICROSTEPPING)}, "
                f"got {requested_microstepping}."
            )
        self.microstepping: int = requested_microstepping
        self.max_speed_rpm: float = stepper_cfg.get('max_speed_rpm', 60)
        self.ramp_seconds: float = float(stepper_cfg.get('ramp_seconds', 1.0))
        self.ramp_start_rpm: float = float(stepper_cfg.get('ramp_start_rpm', 5.0))
        self.ramp_start_fraction: float = float(stepper_cfg.get('ramp_start_fraction', 0.5))
        self.disable_on_idle: bool = stepper_cfg.get('disable_on_idle', True)
        self.enable_on_startup: bool = stepper_cfg.get('enable_on_startup', False)
        if self.ramp_seconds < 0:
            raise ValueError("ramp_seconds must be >= 0")
        if self.ramp_start_rpm <= 0:
            raise ValueError("ramp_start_rpm must be > 0")

        self.is_initialized: bool = False
        self.enabled: bool = False
        self.position_steps: int = 0
        self.fault: bool = False
        self._lock = RLock()
        self._continuous_stop_event = Event()
        self._continuous_thread: Optional[Thread] = None
        self._continuous_direction: int = 1
        self._continuous_target_rpm: float = 0.0
        self._continuous_current_rpm: float = 0.0
        self._chip: Optional[int] = None

        self._chip = open_header_gpiochip()
        self._initialize_gpio()

        if self.enable_on_startup:
            self.enable()

    def _check(self, rc: object, what: str) -> None:
        if isinstance(rc, int) and rc < 0 and lgpio is not None:
            try:
                text = lgpio.error_text(rc)
            except Exception:
                text = str(rc)
            raise RuntimeError(f"{self.DRIVER_NAME}: {what} failed ({text})")

    def _write_pin(self, pin: int, level: int) -> None:
        chip = self._chip
        assert chip is not None and lgpio is not None
        lgpio.gpio_write(chip, pin, 1 if level else 0)

    def _initialize_gpio(self) -> None:
        """Configure GPIO pins for STEP, DIR and ENABLE outputs."""
        try:
            chip = self._chip
            assert chip is not None and lgpio is not None
            claims = (
                (self.pin_step, 0),
                (self.pin_dir, 0),
                (self.pin_enable, self._en_off_level_logical()),
            )
            for pin, level in claims:
                self._check(
                    lgpio.gpio_claim_output(chip, pin, level=level),
                    f"claim GPIO {pin}",
                )

            self.is_initialized = True
            print(
                f"{self.DRIVER_NAME} initialized on GPIO "
                f"(ENA={self.pin_enable}, PUL={self.pin_step}, DIR={self.pin_dir}) "
                f"@ 1/{self.microstepping} step [backend=lgpio]"
            )
        except Exception as exc:
            print(f"Error initializing {self.DRIVER_NAME}: {exc}")
            self.is_initialized = False
            self._teardown_lgpio()
            raise

    def cleanup(self) -> None:
        """Release GPIO resources and disable the driver."""
        self.stop_continuous()
        if not self.is_initialized:
            self._teardown_lgpio()
            return
        try:
            self._stop_step_pulses()
            self._write_pin(self.pin_enable, self._en_off_level_logical())
            print(f"{self.DRIVER_NAME}: GPIO cleaned up")
        except Exception as exc:
            print(f"Error cleaning up {self.DRIVER_NAME}: {exc}")
        finally:
            self._teardown_lgpio()
            self.is_initialized = False
            self.enabled = False

    def _stop_step_pulses(self) -> None:
        chip = self._chip
        if chip is None or lgpio is None:
            return
        try:
            lgpio.tx_pulse(chip, self.pin_step, 0, 0, 0, 0)
        except Exception:
            pass
        try:
            lgpio.gpio_write(chip, self.pin_step, 0)
        except Exception:
            pass

    def _start_step_train(self, half_us: int) -> bool:
        """Run a 50% STEP square wave until the next train or a stop.

        A new infinite train replaces the current one at the end of the
        pulse already in progress. If the pulse queue is full, clear it
        and start this width immediately.
        """
        chip = self._chip
        if chip is None or lgpio is None:
            return False
        half = max(2, min(int(half_us), 999_999))
        try:
            rc = lgpio.tx_pulse(chip, self.pin_step, half, half, 0, 0)
            if isinstance(rc, int) and rc < 0:
                lgpio.tx_pulse(chip, self.pin_step, 0, 0, 0, 0)
                rc = lgpio.tx_pulse(chip, self.pin_step, half, half, 0, 0)
            if isinstance(rc, int) and rc < 0:
                print(
                    f"{self.DRIVER_NAME}: step train failed "
                    f"({half} us half-period, {lgpio.error_text(rc)})"
                )
                return False
            return True
        except Exception as exc:
            print(f"{self.DRIVER_NAME}: step train failed ({half} us half-period): {exc}")
            return False

    def _teardown_lgpio(self) -> None:
        chip = self._chip
        if chip is None:
            return
        self._stop_step_pulses()
        self._chip = None
        if lgpio is None:
            return
        for pin in (self.pin_step, self.pin_dir, self.pin_enable):
            try:
                lgpio.gpio_free(chip, pin)
            except Exception:
                pass
        try:
            lgpio.gpiochip_close(chip)
        except Exception:
            pass

    def __del__(self):
        try:
            if self.is_initialized:
                self.cleanup()
        except Exception:
            # Avoid destructor-time exceptions during interpreter shutdown.
            pass

    # ------------------------------------------------------------------
    # Enable/disable + status
    # ------------------------------------------------------------------
    def enable(self) -> None:
        """Assert ENA to energise the motor coils."""
        with self._lock:
            self.enabled = True
            self.fault = False
            if self.is_initialized:
                self._write_pin(self.pin_enable, self._en_on_level_logical())

    def disable(self) -> None:
        """Release ENA so the coils are de-energised."""
        with self._lock:
            self.enabled = False
            if self.is_initialized:
                self._write_pin(self.pin_enable, self._en_off_level_logical())

    def check_fault(self) -> bool:
        """
        Return current fault state.

        Simple external drivers usually do not expose a fault pin on ENA.
        Keeping this API for compatibility with the UI/main loop.
        """
        return self.fault

    def get_status(self) -> dict:
        """Return a snapshot of the driver state suitable for the UI."""
        return {
            'driver': self.DRIVER_NAME,
            'initialized': self.is_initialized,
            'enabled': self.enabled,
            'fault': self.fault,
            'position_steps': self.position_steps,
            'microstepping': self.microstepping,
            'en_active_high': self.en_active_high,
            'backend': 'lgpio',
        }

    def set_microstepping(self, microstepping: int) -> int:
        """Apply a new microstepping ratio. Returns the applied value."""
        requested = int(microstepping)
        if requested not in self.SUPPORTED_MICROSTEPPING:
            raise ValueError(
                "Unsupported microstepping value. "
                f"Expected one of {list(self.SUPPORTED_MICROSTEPPING)}, got {requested}."
            )

        with self._lock:
            # For simple drivers microstepping is typically set via DIP
            # switches. We still store the user-selected value so the speed
            # math stays coherent with the configured mechanical behavior.
            self.microstepping = requested
            return self.microstepping

    # ------------------------------------------------------------------
    # Pulse generation primitives (used by the finite-step path)
    # ------------------------------------------------------------------
    def _pulse_step(self, period_seconds: float) -> None:
        """Emit a single step pulse paced by a target pulse period."""
        pulse_high_seconds = min(0.00001, period_seconds / 2.0)
        start = time.perf_counter()
        self._write_pin(self.pin_step, 1)
        self._sleep_precise(pulse_high_seconds)
        self._write_pin(self.pin_step, 0)
        elapsed = time.perf_counter() - start
        remaining = period_seconds - elapsed
        if remaining > 0:
            self._sleep_precise(remaining)

    @staticmethod
    def _sleep_precise(delay_seconds: float) -> None:
        """Sleep with better precision for short pulse timings."""
        if delay_seconds <= 0:
            return
        if delay_seconds >= 0.0005:
            time.sleep(delay_seconds)
            return
        target = time.perf_counter() + delay_seconds
        while time.perf_counter() < target:
            time.sleep(0)

    def _compute_step_period(self, speed_rpm: Optional[float]) -> float:
        """Convert an RPM target into a per-step period in seconds."""
        frequency_hz = self._frequency_from_rpm(self._resolve_speed_rpm(speed_rpm))
        if frequency_hz <= 0:
            return 0.001
        return 1.0 / frequency_hz

    def _pulses_per_revolution(self) -> int:
        """Return pulse count for one motor revolution at current microstepping."""
        return int(self.steps_per_revolution) * int(self.microstepping)

    def _resolve_speed_rpm(self, speed_rpm: Optional[float]) -> float:
        """Clamp requested speed to a safe positive RPM range."""
        rpm = float(self.max_speed_rpm if speed_rpm is None else speed_rpm)
        max_rpm = max(0.1, float(self.max_speed_rpm))
        return max(0.1, min(rpm, max_rpm))

    def _frequency_from_rpm(self, rpm: float) -> float:
        """Convert RPM to pulse frequency (Hz) using current microstepping."""
        return (float(rpm) / 60.0) * float(self._pulses_per_revolution())

    def _en_on_level_logical(self) -> int:
        return 1 if self.en_active_high else 0

    def _en_off_level_logical(self) -> int:
        return 0 if self.en_active_high else 1

    # ------------------------------------------------------------------
    # Finite-step move
    # ------------------------------------------------------------------
    def step(
        self,
        num_steps: int,
        speed_rpm: Optional[float] = None,
        ramp_seconds: Optional[float] = None,
        start_rpm: Optional[float] = None,
    ) -> int:
        """
        Move the motor by ``num_steps`` microsteps.

        Positive values step "forward" (DIR=HIGH), negative values step "reverse".

        Returns:
            int: Number of steps actually executed.
        """
        if num_steps == 0:
            return 0

        # Ensure continuous mode is not active before finite-step moves.
        self.stop_continuous()

        with self._lock:
            if not self.is_initialized or not self.enabled:
                return 0

            direction = 1 if num_steps > 0 else -1
            remaining = abs(num_steps)

            target_rpm = self._resolve_speed_rpm(speed_rpm)
            applied_ramp_seconds = (
                self.ramp_seconds if ramp_seconds is None else max(0.0, float(ramp_seconds))
            )
            applied_start_rpm = self.ramp_start_rpm if start_rpm is None else float(start_rpm)
            applied_start_rpm = max(0.1, min(applied_start_rpm, target_rpm))

            self._write_pin(self.pin_dir, 1 if direction > 0 else 0)
            time.sleep(0.000005)

            if applied_ramp_seconds > 0:
                target_hz = self._frequency_from_rpm(target_rpm)
                ramp_steps = max(1, int(round(applied_ramp_seconds * target_hz)))
            else:
                ramp_steps = 0

            for i in range(remaining):
                if ramp_steps > 0 and i < ramp_steps:
                    alpha = (i + 1) / float(ramp_steps)
                    current_rpm = applied_start_rpm + (target_rpm - applied_start_rpm) * alpha
                    step_period = self._compute_step_period(current_rpm)
                else:
                    step_period = self._compute_step_period(target_rpm)
                self._pulse_step(step_period)
                self.position_steps += direction

            if self.disable_on_idle:
                self._write_pin(self.pin_enable, self._en_off_level_logical())
                self.enabled = False

            return direction * remaining

    def move_to(self, target_steps: int, speed_rpm: Optional[float] = None) -> int:
        """Move to an absolute step position."""
        delta = target_steps - self.position_steps
        return self.step(delta, speed_rpm=speed_rpm)

    def home(self, speed_rpm: Optional[float] = None) -> int:
        """Move to position 0."""
        return self.move_to(0, speed_rpm=speed_rpm)

    def set_position(self, position_steps: int) -> None:
        """Manually override the tracked position (e.g. after homing)."""
        with self._lock:
            self.position_steps = position_steps

    # ------------------------------------------------------------------
    # Continuous stepping (background thread + lgpio pulse train)
    # ------------------------------------------------------------------
    def start_continuous(
        self,
        direction: int = 1,
        speed_rpm: Optional[float] = None,
        ramp_seconds: Optional[float] = None,
        start_rpm: Optional[float] = None,
    ) -> None:
        """Start uninterrupted continuous stepping in a background loop."""
        with self._lock:
            if not self.is_initialized:
                return
            if not self.enabled:
                self.enable()
            # Stop existing continuous mode first so speed/direction can update.
            self._stop_continuous_locked()
            self._continuous_stop_event.clear()
            run_direction = 1 if direction >= 0 else -1
            run_speed = self._resolve_speed_rpm(speed_rpm)
            run_ramp_seconds = (
                self.ramp_seconds if ramp_seconds is None else max(0.0, float(ramp_seconds))
            )
            if start_rpm is None:
                run_start_rpm = max(
                    self.ramp_start_rpm,
                    run_speed * self.ramp_start_fraction,
                )
            else:
                run_start_rpm = float(start_rpm)
            self._continuous_direction = run_direction
            self._continuous_target_rpm = run_speed
            self._continuous_current_rpm = max(0.1, min(run_start_rpm, run_speed))
            self._continuous_thread = Thread(
                target=self._continuous_loop,
                args=(run_ramp_seconds,),
                name="stepper_continuous_loop",
                daemon=True,
            )
            self._continuous_thread.start()

    def set_continuous_speed(self, speed_rpm: float) -> None:
        """Update continuous speed target without restarting motion."""
        with self._lock:
            if not self._continuous_thread or not self._continuous_thread.is_alive():
                return
            resolved = self._resolve_speed_rpm(speed_rpm)
            self._continuous_target_rpm = resolved
            # Apply immediately so slider changes reach the STEP output without
            # waiting for the startup ramp to catch up.
            self._continuous_current_rpm = resolved

    def stop_continuous(self) -> None:
        """Stop continuous stepping loop."""
        with self._lock:
            self._stop_continuous_locked()

    def _stop_continuous_locked(self) -> None:
        """Internal stop helper; caller must hold _lock."""
        self._continuous_stop_event.set()
        if self.is_initialized:
            self._stop_step_pulses()
        thread = self._continuous_thread
        if thread and thread.is_alive():
            thread.join(timeout=0.5)
        self._continuous_thread = None
        self._continuous_target_rpm = 0.0
        self._continuous_current_rpm = 0.0

    def _half_period_us_for_rpm(self, rpm: float) -> int:
        """Half the STEP period (microseconds) for the given RPM."""
        freq_hz = max(1.0, self._frequency_from_rpm(max(0.1, float(rpm))))
        return step_half_period_us(freq_hz)

    def _continuous_loop(self, ramp_seconds: float) -> None:
        """Background step loop. lgpio times the square wave, not this thread."""
        if self._chip is None:
            return

        ramp_duration = max(0.0, float(ramp_seconds))
        if ramp_duration > 0:
            ramp_rate_rpm_per_s = max(1.0, float(self.max_speed_rpm)) / ramp_duration
        else:
            ramp_rate_rpm_per_s = float("inf")

        def current_state() -> tuple[int, float]:
            with self._lock:
                return self._continuous_direction, self._continuous_target_rpm

        last_tick = time.perf_counter()

        def advance_ramp(target_rpm: float) -> float:
            nonlocal last_tick
            now = time.perf_counter()
            dt = max(0.0, now - last_tick)
            last_tick = now
            current = self._continuous_current_rpm
            if not (ramp_rate_rpm_per_s < float("inf")):
                self._continuous_current_rpm = target_rpm
                return self._continuous_current_rpm
            delta = target_rpm - current
            max_delta = ramp_rate_rpm_per_s * dt
            if abs(delta) <= max_delta:
                self._continuous_current_rpm = target_rpm
            else:
                self._continuous_current_rpm = current + max_delta * (1.0 if delta > 0 else -1.0)
            return self._continuous_current_rpm

        current_direction, _ = current_state()
        last_half_us = -1
        try:
            self._stop_step_pulses()
            self._write_pin(self.pin_dir, 1 if current_direction > 0 else 0)
            time.sleep(0.000005)
        except Exception as exc:
            print(f"{self.DRIVER_NAME}: pulse init failed: {exc}")
            return

        try:
            while not self._continuous_stop_event.is_set():
                direction, target_rpm = current_state()
                if direction != current_direction:
                    current_direction = direction
                    self._stop_step_pulses()
                    self._write_pin(self.pin_dir, 1 if current_direction > 0 else 0)
                    time.sleep(0.000005)
                    last_half_us = -1

                current_rpm = advance_ramp(target_rpm)
                half_us = self._half_period_us_for_rpm(current_rpm)

                if half_us != last_half_us and self._start_step_train(half_us):
                    last_half_us = half_us
                # Polling interval for smooth ramp updates without high CPU load.
                self._sleep_precise(0.02)
        finally:
            self._stop_step_pulses()


STSPIN220Driver = TB6600Driver


if __name__ == "__main__":
    import yaml

    print("Testing TB6600Driver...")

    with open('config.yaml', 'r') as f:
        cfg = yaml.safe_load(f)

    driver = TB6600Driver(cfg)
    print("Status:", driver.get_status())

    driver.enable()
    moved = driver.step(400, speed_rpm=30)
    print(f"Moved {moved} steps -> position {driver.position_steps}")

    moved = driver.step(-200, speed_rpm=30)
    print(f"Moved {moved} steps -> position {driver.position_steps}")

    driver.home()
    print(f"After home -> position {driver.position_steps}")

    driver.disable()
    driver.cleanup()
    print("Test complete.")
