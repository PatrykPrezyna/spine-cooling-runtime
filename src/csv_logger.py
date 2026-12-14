"""CSV data logger for temperature, actuators, pressure, and ADC voltage."""

import csv
import math
from datetime import datetime
from pathlib import Path
from typing import Optional

from pump_flow_control import rpm_to_flow_ml_per_min
from session_log_paths import (
    log_directory,
    log_pressure_enabled,
    log_reserve_temperatures_enabled,
    sensors_filename_format,
)


def _csv_stat(entry: object, stat: str, spec: str) -> str:
    """Format one mean/max/min value, or blank when that second has none."""
    if not isinstance(entry, dict):
        return ""
    value = entry.get(stat)
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if math.isnan(number):
        return ""
    return format(number, spec)


def _csv_volts(value: object) -> str:
    """Format an ADS1115 voltage in volts, or blank when the sample is missing."""
    if value is None:
        return ""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""
    if math.isnan(number):
        return ""
    return f"{number:.6f}"


class CSVLogger:
    """Append sensor + temperature + pressure samples to a timestamped CSV file.

    Each temperature column ``<name>_c`` is followed by ``<name>_v``, the
    ADS1115 voltage in volts from that same conversion. Each pressure sensor
    is one finished second: ``<name>_bar_mean``, ``_bar_max``, ``_bar_min``,
    then the same three for the ADC voltage in volts.
    """

    def __init__(self, config: dict, session_start: Optional[datetime] = None):
        self.csv_directory = log_directory(config)
        self.filename_format = sensors_filename_format(config)
        # Shared with PressureCSVLogger / StatusEventLogger so every file of
        # the same run carries an identical stamp.
        self.session_start = session_start or datetime.now()
        self.temperature_columns = self._temperature_columns_from_config(config)
        self.pressure_columns = self._pressure_columns_from_config(config)
        self.header = self._build_header(
            self.temperature_columns, self.pressure_columns
        )

        self.csv_file: Optional[Path] = None
        self.csv_writer: Optional[csv.writer] = None
        self.file_handle = None
        self.is_logging = False

        Path(self.csv_directory).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _temperature_columns_from_config(config: dict) -> list[str]:
        from sensor_injection import (
            is_reserve_temperature,
            temperature_labels_from_config,
        )

        names = temperature_labels_from_config(config)
        if log_reserve_temperatures_enabled(config):
            return names
        return [name for name in names if not is_reserve_temperature(name)]

    @staticmethod
    def _pressure_columns_from_config(config: dict) -> list[str]:
        from sensor_injection import pressure_labels_from_config

        if not log_pressure_enabled(config):
            return []
        return pressure_labels_from_config(config)

    @staticmethod
    def _csv_slug(label: str) -> str:
        slug = "".join(c.lower() if c.isalnum() else "_" for c in label).strip("_")
        while "__" in slug:
            slug = slug.replace("__", "_")
        return slug or "temp"

    def _build_header(
        self, temperature_columns: list[str], pressure_columns: list[str]
    ) -> list[str]:
        header = ['timestamp']
        for name in temperature_columns:
            slug = self._csv_slug(name)
            header.append(f"{slug}_c")
            header.append(f"{slug}_v")
        header.append('set_temperature_c')
        header.append('peristaltic_pump_set_speed_rpm')
        header.append('pump_flow_ml_per_s')
        header.append('flow_sensor_ml_per_min')
        header.append('compressor_cooling')
        for name in pressure_columns:
            slug = self._csv_slug(name)
            for stat in ("mean", "max", "min"):
                header.append(f"{slug}_bar_{stat}")
            for stat in ("mean", "max", "min"):
                header.append(f"{slug}_v_{stat}")
        return header

    def start_logging(self) -> bool:
        """Start logging to a new CSV file. Returns True on success."""
        if self.is_logging:
            print("Warning: Logging already active")
            return False

        try:
            self.csv_file = Path(self.csv_directory) / self.session_start.strftime(
                self.filename_format
            )

            self.file_handle = open(self.csv_file, 'w', newline='')
            self.csv_writer = csv.writer(self.file_handle)
            self.csv_writer.writerow(self.header)
            self.file_handle.flush()

            self.is_logging = True
            print(f"Started logging to: {self.csv_file}")
            return True
        except Exception as e:
            print(f"Error starting logging: {e}")
            self.is_logging = False
            return False

    def log(
        self,
        sensor_states: dict,
        temperatures: Optional[dict] = None,
        peristaltic_pump_set_speed_rpm: Optional[float] = None,
        set_temperature_c: Optional[float] = None,
        compressor_cooling: Optional[int] = None,
        pressures: Optional[dict] = None,
        flow_sensor_ml_per_min: Optional[float] = None,
        temperature_voltages: Optional[dict] = None,
        pressure_voltages: Optional[dict] = None,
        pressure_stats: Optional[dict] = None,
        pressure_voltage_stats: Optional[dict] = None,
    ):
        """Append a single row with temperature, ADC voltage, actuators, and pressures.

        ``sensor_states`` is accepted for backwards compatibility but is no
        longer logged — the cartridge level digital sensors are tracked in
        the conditions registry instead.
        ``peristaltic_pump_set_speed_rpm`` is the latest stepper setpoint
        (the peristaltic pump is driven by the stepper).
        ``set_temperature_c`` is the user-selected target temperature.
        ``compressor_cooling`` is 1 when the compressor relay is on (cooling),
        0 when off (idle).
        ``pressures`` is accepted for compatibility and is not written. The
        sensor file records one finished second of pressure as mean, max,
        and min (bar to two decimals, ADC volts to six).
        ``flow_sensor_ml_per_min`` is the 4–20 mA meter reading when present.
        ``temperature_voltages`` maps temperature labels to ADS1115 volts.
        ``pressure_stats`` and ``pressure_voltage_stats`` map each pressure
        label to ``{"mean", "max", "min"}``. Rows with no finished second
        leave those cells blank.
        """
        del sensor_states  # not logged anymore; kept for API compatibility
        del pressures, pressure_voltages
        if not self.is_logging:
            return

        try:
            timestamp = datetime.now().isoformat()
            temperatures = temperatures or {}
            temperature_voltages = temperature_voltages or {}
            pressure_stats = pressure_stats or {}
            pressure_voltage_stats = pressure_voltage_stats or {}
            row: list = [timestamp]
            for column in self.temperature_columns:
                value = temperatures.get(column)
                row.append(f"{float(value):.3f}" if value is not None else "")
                row.append(_csv_volts(temperature_voltages.get(column)))
            row.append(
                f"{float(set_temperature_c):.3f}"
                if set_temperature_c is not None
                else ""
            )
            row.append(
                f"{float(peristaltic_pump_set_speed_rpm):.2f}"
                if peristaltic_pump_set_speed_rpm is not None
                else ""
            )
            if peristaltic_pump_set_speed_rpm is not None:
                flow_ml_per_s = (
                    rpm_to_flow_ml_per_min(float(peristaltic_pump_set_speed_rpm))
                    / 60.0
                )
                row.append(f"{flow_ml_per_s:.4f}")
            else:
                row.append("")
            if flow_sensor_ml_per_min is None or (
                isinstance(flow_sensor_ml_per_min, float)
                and math.isnan(flow_sensor_ml_per_min)
            ):
                row.append("")
            else:
                row.append(f"{float(flow_sensor_ml_per_min):.2f}")
            row.append(
                int(compressor_cooling)
                if compressor_cooling is not None
                else ""
            )
            for column in self.pressure_columns:
                for stat in ("mean", "max", "min"):
                    row.append(_csv_stat(pressure_stats.get(column), stat, ".2f"))
                for stat in ("mean", "max", "min"):
                    row.append(
                        _csv_stat(pressure_voltage_stats.get(column), stat, ".6f")
                    )

            self.csv_writer.writerow(row)
            self.file_handle.flush()
        except Exception as e:
            print(f"Error logging data: {e}")

    def flush(self) -> None:
        """Push buffered rows to the OS (no-op if not logging)."""
        if not self.is_logging or self.file_handle is None:
            return
        try:
            self.file_handle.flush()
        except Exception:
            pass

    def stop_logging(self):
        """Close the active CSV file (no-op if not logging)."""
        if not self.is_logging:
            return

        try:
            if self.file_handle:
                self.file_handle.close()
                print(f"Stopped logging. File saved: {self.csv_file}")
        except Exception as e:
            print(f"Error stopping logging: {e}")
        finally:
            self.is_logging = False
            self.csv_writer = None
            self.file_handle = None

    def get_log_file_path(self) -> Optional[str]:
        return str(self.csv_file) if self.csv_file else None

    def get_log_file_size(self) -> int:
        if self.csv_file and self.csv_file.exists():
            return self.csv_file.stat().st_size
        return 0

    def __del__(self):
        try:
            self.stop_logging()
        except Exception:
            # Avoid destructor-time exceptions during interpreter shutdown.
            pass


if __name__ == "__main__":
    import time
    import yaml

    print("Testing CSVLogger...")
    with open('config.yaml', 'r') as f:
        config = yaml.safe_load(f)

    logger = CSVLogger(config)
    logger.start_logging()
    print(f"Log file: {logger.get_log_file_path()}")

    for i in range(10):
        sample_temps = {}
        for idx, name in enumerate(logger.temperature_columns):
            sample_temps[name] = 22.0 + i * 0.1 + idx
        sample_pressures = {
            name: 10.0 + i + idx * 0.1
            for idx, name in enumerate(logger.pressure_columns)
        }
        logger.log(
            sensor_states={},
            temperatures=sample_temps,
            peristaltic_pump_set_speed_rpm=30 + i,
            set_temperature_c=33.0,
            compressor_cooling=i % 2,
            pressures=sample_pressures,
        )
        time.sleep(0.1)

    print(f"Log file size: {logger.get_log_file_size()} bytes")
    logger.stop_logging()
    print("Test complete!")
