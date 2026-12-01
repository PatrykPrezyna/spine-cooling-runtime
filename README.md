# Spine Cooling Runtime

Raspberry Pi 4 application for the spine-cooling prototype: touchscreen UI, sensors, peristaltic pump, compressor, and session logs.

## Repository map

```text
config.yaml            pins, sensor names, thresholds, simulation defaults
src/main.py            start the device
src/                   application code (table below)
tests/                 automatic tests
examples/              Pi bench scripts for one subsystem (see examples/README.md)
tools/                 log viewer, plots, operator-guide builder
documentation/         guides, verification, faults, state diagram
specification-design_inputs/  architecture drawing
data/calibration/      thermistor resistance tables loaded at runtime
```

`logs/` is created when the app runs. It is not in git.

### Where to start

| You want to… | Open |
|--------------|------|
| Run on seted up Raspberry PI | `cd spine-cooling-runtime`, `source venv/bin/activate`, `src/main.py` |
| Change operating states | `src/state_machine.py`, then `python tools/generate_state_machine_diagram.py` |
| Change when a fault trips, and the text the operator sees | `src/safety_rules.py`, `src/fault_catalog.py`, then `python tools/generate_fault_list.py` |
| Change pins, names, or limits | `config.yaml` |
| Run without a Pi | `python src/main.py --sim`|
| Run without a Pi for testing | `python src/main.py --sim --test-ui`|
| Check one sensor on the bench | `examples/` |
| Read a recorded session | `python tools/log_viewer/log_analyzer.py` |

### `src/` — the program

`python src/main.py` puts `src/` on the import path and wires the pieces below. Modules import each other by filename (`from gui import AppWindow`), so they stay in this flat folder.

| Module | Role |
|--------|------|
| `main.py` | Entry point. Main thread, I/O thread, stepper thread |
| `gui.py` | PyQt6 touchscreen |
| `graph_history.py` | Graph time window and axis ticks (no Qt, so tests can import it anywhere) |
| `state_machine.py` | Init → Ready → Cooling → Pumping → Error |
| `safety_rules.py` | Which readings become a stop or a warning |
| `fault_catalog.py` | Fault codes, severity, operator text |
| `hardware_factory.py` | Real drivers, or `sim/` with `--sim` |
| `sim/` | In-memory sensors, thermistors, pressure, flow, and stepper |
| `multi_sensor_reader.py` | Digital GPIO: cartridge, level, leak |
| `ads1115_thermistor_reader.py` | 12 thermistors on three ADS1115s |
| `thermistor_conversion.py` | NTC voltage → °C, using `data/calibration/` |
| `ads1115_pressure_reader.py` | Differential pressure |
| `ads1115_flow_reader.py` | 4–20 mA flow |
| `stepper_driver.py` | Peristaltic pump (TB6600 step/dir/enable via pigpio) |
| `pump_flow_control.py` | Flow setpoint ↔ RPM |
| `compressor_control.py` | Compressor on/off from the plate temperatures |
| `cooling_power.py` | Cooling power from flow and temperatures |
| `cooling_tracker.py` | Whether cooling is actually taking effect |
| `leak_debounce.py` | Leak input must hold before it trips |
| `session_recorder.py` | Owns the session CSVs and the USB copy |
| `csv_logger.py` | Sensor CSV (UI rate, about 10 Hz) |
| `pressure_csv_logger.py` | Pressure CSV (about 100 Hz) |
| `status_event_logger.py` | State changes, stops, and warnings |
| `session_log_paths.py` | Log folder and file names |
| `session_logs.py` | Read those CSVs back |
| `usb_log_mirror.py` | Copy new log bytes onto a USB stick |
| `sensor_injection.py`, `sensor_override_ui.py` | Manual sensor values with `--test-ui` |

### `documentation/`

| File | Who it is for |
|------|----------------|
| `documentation/operator-guide/Spine_Cooling_Operator_Guide.html` (PDF and screenshots in the same folder) | People running the device |
| `documentation/operator-guide/Main_and_Animal_Operator_Guide.html` | Main screen and the animal-study page only. Web page, no PDF. |
| `documentation/state-machine.svg` | Operating states, generated from the code |
| `documentation/fault-list.html` | Errors and warnings, generated from the code |
| `documentation/verification/Verification_Protocol.html` | Verification steps |
| `documentation/fault-messages-and-reactions.pptx` and `.xlsx` | Fault text and the reaction to each fault |
| cool-spine-roadmap | Prototype schedule, in its own private repository at `C:\sources\cool-spine-roadmap`. View-only site: https://patrykprezyna.github.io/cool-spine-roadmap-site/ |

Regenerate the guide from the current UI with `python tools/generate_operator_pdf.py`.

### `tools/`

| Script | Role |
|--------|------|
| `tools/log_viewer/` | Windows session viewer. How to open it and build the exe: `tools/log_viewer/README.md` |
| `tools/pump_flow_fit/` | Fit RPM → ml/min from `pump_flow_data.csv` and save the residual plot. Pass another CSV to use a different calibration. |
| `tools/generate_operator_pdf.py` | Capture screenshots and write the operator PDF |
| `tools/generate_state_machine_diagram.py` | Rebuild the operating-state drawing from `src/state_machine.py` |
| `tools/generate_fault_list.py` | Rebuild the fault list from `src/safety_rules.py` and `src/fault_catalog.py` |

The log viewer looks for `*_sensors.csv` in the repo root, in `logs/`, and in a local `evaluation tool/` folder (sample sessions and the built exe live there; CSVs and exe files are gitignored).

## Run

1. Clone https://github.com/PatrykPrezyna/spine-cooling-runtime.git
2. Create a virtual environment. On Windows, use Python from python.org or the Microsoft Store. Miniconda and Anaconda ship a PyQt6 build whose DLLs fail to load, and the window never opens.

   ```bash
   python -m venv venv
   source venv/bin/activate  # Windows: venv\Scripts\activate
   ```

3. Install dependencies. Pi-only packages (`RPi.GPIO`, `pigpio`, Blinka, …) are skipped automatically off the Pi.

   ```bash
   pip install -r requirements.txt
   ```

4. Edit `config.yaml` — sensor names, GPIO pins, stepper speeds, temperature thresholds.
5. On the Raspberry Pi: `python src/main.py`
6. On a PC, with simulated hardware: `python src/main.py --sim`
7. Simulated hardware plus on-screen sensor overrides: `python src/main.py --sim --test-ui`

Off-Pi mode uses `src/sim/`. Default sensor values are under `simulation:` in `config.yaml`.

## Tests

Automatic tests run on every push and pull request (`.github/workflows/test.yml`).

```bash
python -m unittest discover -s tests -v
```

The workflow installs PyQt6 and runs the GUI checks with `QT_QPA_PLATFORM=offscreen`. On a machine whose PyQt6 DLLs do not load, the GUI checks skip and the rest of the suite still runs.

## Session logs

Each run writes three CSVs into `logs/`, all sharing one startup stamp. Twelve thermistors on three ADS1115s take about 90 ms for a full sweep at 128 SPS, so temperatures stay near 10 Hz. The pressure chips run at 860 SPS so the pressure file can hold 100 Hz. Status and faults are written when they happen.

| File | Rate | Contents |
|------|------|----------|
| `logs/<session>_sensors.csv` | `ui.update_interval_ms` (100 ms → 10 Hz) | Temperatures, setpoint, pump, compressor, pressures |
| `logs/<session>_pressure_100Hz.csv` | `pressure_sensors.capture_rate_hz` (100 Hz) | Pressures and pump setpoint |
| `logs/<session>_status_and_errors.csv` | On each event | State transitions, STOP errors, warnings (including clears) |

High-rate pressure capture starts with the session and runs until shutdown. A later capture in the same session is named `<session>_pressure_100Hz_run02.csv`, `_run03`, and so on.

Join the periodic files on the timestamp. The fast file has the pressure detail; the sensor file has the temperatures around it:

```python
import pandas as pd

session = pd.read_csv("20260817_170941_sensors.csv", parse_dates=["timestamp"])
fast = pd.read_csv("20260817_170941_pressure_100Hz.csv", parse_dates=["timestamp"])
merged = pd.merge_asof(fast, session, on="timestamp", direction="nearest")
```

### Copy logs off the Pi

FileZilla, port 22, then `spine-cooling-runtime/logs`. The Pi address is `ifconfig` (or `hostname -I`).

Or plug in a USB stick labeled **SPINELOGS** (exFAT or FAT32). The runtime keeps writing `logs/` on the Pi and copies new bytes onto the stick every couple of seconds (`USB/logs/<same filenames>`). Use **Service → Manual Operation → Eject** before unplugging. Copying stays paused until the stick is unplugged and inserted again, so a remount after eject does not keep writing.

Format a stick:

```text
Windows:  format E: /FS:exFAT /V:SPINELOGS /Q
Linux:    sudo fatlabel /dev/sda1 SPINELOGS
```

Set `logging.usb.enabled: false` in `config.yaml` to leave the stick unused.

## Raspberry Pi setup

1. Install Raspberry Pi OS and connect the Pi to the network.
   - Use the imager: https://www.raspberrypi.com/software/
   - Select the current OS (Debian 13, 64-bit, as of this note).
   - Hostname `spine`. The password is in the team KeePass.
   - Enable SSH with password authentication, and Raspberry Pi Connect.
2. Log in with a keyboard and display, or over SSH. Devices also show up at https://connect.raspberrypi.com/devices
3. Enable SSH, SPI, and I2C with `sudo raspi-config` → Interface Options.
   - I2C check: `ls /dev/i2c-1`
   - SPI: `sudo dtparam spi=on`
   - Second I2C bus on a Pi 4: GPIO 22 SDA / GPIO 23 SCL (header pins 15 / 16). Add 2.2 kΩ–4.7 kΩ pull-ups to 3.3 V, then append this line to `/boot/firmware/config.txt` (or `/boot/config.txt` on older images):

     ```text
     dtoverlay=i2c6,pins_22_23
     ```

     After reboot: `ls /dev/i2c-6` and `sudo i2cdetect -y 6` (expect `0x48` for the extra thermistor ADS1115). The original sensors stay on `/dev/i2c-1`.
   - `sudo reboot`
4. Install pigpio (the pump step pulses need the daemon). `bash deploy/install-boot.sh` does this itself. To install it before that:

   ```bash
   sudo apt update
   sudo apt install -y pigpio python3-pigpio
   ```

   Raspberry Pi OS Trixie has no `pigpio` package. A source build also does not install `pigpiod.service`, which is why `systemctl` reports that the unit does not exist. Build the daemon, then run `bash deploy/install-boot.sh` — it writes the unit and enables it:

   ```bash
   sudo apt install -y python3-setuptools python3-full python3-dev make gcc wget
   wget -O /tmp/pigpio-v79.tar.gz https://github.com/joan2937/pigpio/archive/refs/tags/v79.tar.gz
   tar -C /tmp -zxf /tmp/pigpio-v79.tar.gz
   make -C /tmp/pigpio-79 -j"$(nproc)"
   sudo make -C /tmp/pigpio-79 install
   sudo ldconfig
   ```

   Check with `pigs t` after the unit is enabled. pigpio does not run on a Raspberry Pi 5.
5. Follow [Run](#run) above.
6. Start the UI at boot, with no one logging in or clicking anything. From the repo, as the touchscreen user:

   ```bash
   bash deploy/install-boot.sh
   sudo reboot
   ```

   That turns on desktop auto-login, starts `pigpiod`, and opens the app when the desktop comes up. Closing the window leaves it closed until the next boot. A shutdown from the UI still halts the Pi. The boot log is `logs/autostart.log`. Stop it with `bash deploy/install-boot.sh --remove`.

Qt on the Pi image also needs:

```bash
sudo apt-get install libxcb-cursor0 libxcb-xinerama0 libxcb-shape0
sudo apt-get install libqt6gui6 libqt6core6 qt6-qpa-plugins
```

Stepper wiring background: https://www.instructables.com/Raspberry-Pi-Python-and-a-TB6600-Stepper-Motor-Dri/

### Reach the screen with no router

Turn the Pi into its own Wi-Fi access point so a laptop or phone can connect and open the desktop with VNC. No internet and no external router. NetworkManager starts a local DHCP server; the Pi is `10.42.0.1`. This needs Raspberry Pi OS Bookworm or newer.

One-time on the Pi. Replace the network name and password (at least 8 characters) and store both in the team KeePass:

```bash
sudo raspi-config nonint do_vnc 0
sudo apt update && sudo apt install -y dnsmasq-base
sudo nmcli device wifi hotspot ifname wlan0 ssid "PiHotspot" password "YourPassword123"
sudo nmcli connection modify Hotspot connection.autoconnect yes
```

The last line starts the hotspot whenever the Pi powers on.

From the laptop or phone:

1. Join **PiHotspot**. Leave Wi-Fi on automatic DHCP. The device gets an address in `10.42.0.x`.
2. Open a VNC client (RealVNC Viewer or TigerVNC) and connect to `10.42.0.1`.

SSH and FileZilla use that same address while you are on the hotspot.

To stop the hotspot and join a normal Wi-Fi network again:

```bash
sudo nmcli connection down Hotspot
sudo nmcli connection modify Hotspot connection.autoconnect no
sudo nmcli device wifi connect "YourHomeWiFi" password "YourWiFiPassword"
```

## Troubleshooting temperatures

If the main app shows no temperatures, check the bus without the UI:

```bash
python examples/ads1115_thermistors.py      # all 8 ADS1115s, every pin as a thermistor
python examples/ads1115_thermistors.py 1    # four chips on /dev/i2c-1
python examples/ads1115_thermistors.py 6    # four chips on /dev/i2c-6
```

Live numbers mean that bus and ADS1115 are fine — compare the names with `config.yaml`. No devices, or only one bus, means the connector, overlay, address, or pull-ups. Check with `ls /dev/i2c-1 /dev/i2c-6` and `sudo i2cdetect -y 1` / `sudo i2cdetect -y 6`.

## Reach the screen over an Ethernet cable

Plug the laptop straight into the Pi with an Ethernet cable. No router. The laptop stays on automatic DHCP. NetworkManager on the Pi hands out addresses; the Pi is `10.42.0.1`. This needs Raspberry Pi OS Bookworm or newer.

One-time on the Pi. If the wired profile is not named `Wired connection 1`, check it with `nmcli connection show`:

```bash
sudo raspi-config nonint do_vnc 0
sudo apt update && sudo apt install -y dnsmasq-base
sudo nmcli connection modify "Wired connection 1" ipv4.method shared
sudo nmcli connection down "Wired connection 1" && sudo nmcli connection up "Wired connection 1"
```

From the laptop:

1. Leave the Ethernet adapter on automatic DHCP.
2. Connect the cable between the laptop and the Pi.
3. Wait about 10 seconds. The laptop gets an address in `10.42.0.x`.
4. Open a VNC client (RealVNC Viewer or TigerVNC) and connect to `10.42.0.1`.

SSH and FileZilla use that same address while the cable is connected.

To put the Pi back on a normal router or switch:

```bash
sudo nmcli connection modify "Wired connection 1" ipv4.method auto
```
