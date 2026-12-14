# Spine Cooling Runtime

Raspberry Pi 5 application for the spine-cooling prototype: touchscreen UI, sensors, peristaltic pump, compressor, and session logs.

## Start here

A new Raspberry Pi starts at [step 1](#1-flash-the-card). Run the command blocks from step 1 through step 9, in that order. The first commands on the Pi create the spine Wi-Fi, typed at the keyboard. SSH starts at step 3, to `10.42.0.1`.

[Run](#run) is for a PC, or for a Pi that already opens the app. Do not begin there on a new image.


## Set up a new Raspberry Pi 5

Do these steps once, in order, on a blank SD card. Stay logged in as the user you create in the Imager. The power hat uses the same 40-pin header and the same BCM numbers as `config.yaml` and [documentation/power-hat-gpio.md](documentation/power-hat-gpio.md). GPIO 22 (SDA) and GPIO 23 (SCL) need 2.2 kΩ–4.7 kΩ pull-ups to 3.3 V.

Power the board with the official 27 W USB-C supply. A weaker supply lets the Pi throttle, and the pump step timing drifts.

### 1. Flash the card

On the PC:

```bash
winget install -e --id RaspberryPiFoundation.RaspberryPiImager
```

Writing the card stays in that window. A scripted write has to name a physical disk, and the wrong number erases a PC drive. In the Imager:

1. Device: **Raspberry Pi 5**.
2. OS: **Raspberry Pi OS (64-bit)** with the desktop (Debian 13 as of this note). The Lite image has no touchscreen session, so the app will not open at boot.
3. Storage: the SD card.
4. OS customisation: hostname `spine`, password from the team KeePass, SSH with password authentication, and the Wi-Fi country. Raspberry Pi Connect is optional. The Pi will host its own Wi-Fi, so a lab network is not required here.
5. Write the card, put it in the Pi, and connect a keyboard, the screen, and the power hat. Plug the Pi's Ethernet into a network with internet. The laptop stays off that Ethernet port.

### 2. Start the spine Wi-Fi

On the Pi, with the keyboard. Replace the password (8 characters or more) and store it in the team KeePass. Replace `US` with the two-letter country code if it is different.

```bash
sudo apt update
sudo apt install -y dnsmasq-base
sudo raspi-config nonint do_wifi_country US
sudo rfkill unblock wifi
sudo nmcli device wifi hotspot ifname wlan0 ssid spine password "YourPassword123"
sudo nmcli connection modify Hotspot connection.id spine connection.autoconnect yes
ip -4 addr show wlan0
```

`wlan0` should show `10.42.0.1`. The network name `spine` comes back on every boot. The Pi's Wi-Fi is the access point, so it cannot also join the lab Wi-Fi. Ethernet is how `apt` and `git clone` reach the internet.

### 3. Connect the laptop and log in

On the laptop, join the Wi-Fi named `spine`, then:

```bash
ssh spine@10.42.0.1
```

The login is `spine`. Every later `ssh` line uses this address. FileZilla uses it too, port 22.

### 4. Update the OS and install packages

On the Pi, over that SSH session. The first commands remove `pigpiod`. That daemon does not run on a Pi 5, and a boot line that says `Failed to start pigpiod.service` comes from it. The pump does not use it. `mask` fails while a real unit file is still at `/etc/systemd/system/pigpiod.service`, so that file is deleted first.

```bash
sudo systemctl disable pigpiod || true
sudo rm -f /etc/systemd/system/pigpiod.service
sudo systemctl daemon-reload
sudo systemctl mask pigpiod
sudo systemctl reset-failed pigpiod || true
sudo apt update
sudo apt full-upgrade -y
sudo apt install -y \
  git python3-venv python3-dev python3-pip \
  i2c-tools python3-lgpio python3-rpi-lgpio liblgpio-dev \
  libxcb-cursor0 libxcb-xinerama0 libxcb-shape0 \
  libqt6gui6 libqt6core6 qt6-qpa-plugins
```

### 5. Turn on I2C and SPI

I2C1 is the header bus on GPIO 2 and GPIO 3 (`/dev/i2c-1`). The second bus is GPIO 22 and GPIO 23, which the Pi 5 exposes as I2C3 (`/dev/i2c-3`). The line has to say `pins_22_23`: that overlay's other pin pair is GPIO 6 and GPIO 7, and GPIO 6 is the acoustic output.

```bash
sudo raspi-config nonint do_ssh 0
sudo raspi-config nonint do_i2c 0
sudo raspi-config nonint do_spi 0
grep -q '^dtoverlay=i2c3-pi5,pins_22_23' /boot/firmware/config.txt \
  || echo 'dtoverlay=i2c3-pi5,pins_22_23' | sudo tee -a /boot/firmware/config.txt
sudo reboot
```

### 6. Check both I2C buses

The reboot closed SSH. Join Wi-Fi `spine` again, then:

```bash
ssh spine@10.42.0.1
ls /dev/i2c-1 /dev/i2c-3
sudo i2cdetect -y 1
sudo i2cdetect -y 3
groups
sudo usermod -aG gpio,i2c,spi "$USER"
exit
```

With the hat connected, the first three commands print this. `ls` names both buses. Each `i2cdetect` grid shows `48`, `49`, `4a`, and `4b` on row `40:`.

```text
/dev/i2c-1  /dev/i2c-3

     0  1  2  3  4  5  6  7  8  9  a  b  c  d  e  f
00:                         -- -- -- -- -- -- -- --
10: -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- --
20: -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- --
30: -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- --
40: -- -- -- -- -- -- -- -- 48 49 4a 4b -- -- -- --
50: -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- --
60: -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- --
70: -- -- -- -- -- -- -- --
```

Bus 1 is animal thermistors (`48`), reserve thermistors (`49`), and the two pressure chips (`4a`, `4b`). Bus 3 is the animal-study pressure chip (`48`, Animal Pressure 1 on P0–P1 and Animal Pressure 2 on P2–P3), flow (`49`), and thermistors 0–7 (`4a`, `4b`). A missing `/dev/i2c-3`, or a row of `--` where those four addresses should be, means the connector, the overlay, or the pull-ups. `exit` drops the SSH session so the next login picks up `gpio` and `i2c`. On the Pi keyboard, log out of the desktop and log back in.

### 7. Install the application

```bash
ssh spine@10.42.0.1
cd
git clone https://github.com/PatrykPrezyna/spine-cooling-runtime.git
cd spine-cooling-runtime
python3 -m venv --system-site-packages venv
source venv/bin/activate
sudo apt install -y python3-lgpio python3-rpi-lgpio
pip uninstall -y RPi.GPIO pigpio lgpio rpi-lgpio
pip install -r requirements.txt
python -c "import lgpio, RPi.GPIO as G; G.setmode(G.BCM); print(lgpio.__file__); print(G.__file__)"
grep -E '^(RPi.GPIO|pigpio|lgpio|rpi-lgpio)' requirements.txt || echo "requirements.txt has no pip GPIO packages"
```

The check prints two paths and does not raise. The `RPi.GPIO` path is `/usr/lib/python3/dist-packages/RPi/GPIO/__init__.py`. That file is `python3-rpi-lgpio` and it imports `lgpio`. `requirements.txt` in this repo does not list `RPi.GPIO`, `pigpio`, `lgpio`, or `rpi-lgpio`. An older copy of that file does, and installing it puts back the Pi 4 GPIO library. The app then stops with `Cannot determine SOC peripheral base address`, and `pip install lgpio` fails while building a wheel. GPIO stays on the apt packages from step 4. `--system-site-packages` lets the virtualenv see them. Pump steps are timed inside the app.

### 8. Run it once from the terminal

```bash
cd ~/spine-cooling-runtime
source venv/bin/activate
python examples/ads1115_thermistors.py
```

Press Enter to stop the scan. Numbers in the 20–40 °C range mean that bus is reading a thermistor. Then:

```bash
python src/main.py
```

Close the window after the UI has opened. The boot log later is `logs/autostart.log`.

### 9. Open the UI at every boot

Same user, same repo:

```bash
cd ~/spine-cooling-runtime
bash deploy/install-boot.sh
sudo reboot
```

The script turns on desktop auto-login and starts the app when the desktop comes up. Closing the window leaves it closed until the next boot. A shutdown from the UI still halts the Pi. Remove the autostart with:

```bash
cd ~/spine-cooling-runtime
bash deploy/install-boot.sh --remove
```

After the reboot the touchscreen should open the app on its own.

Stepper wiring background: https://www.instructables.com/Raspberry-Pi-Python-and-a-TB6600-Stepper-Motor-Dri/

### Open the desktop over the spine Wi-Fi

The access point from step 2 is already up. The laptop stays on Wi-Fi `spine`. On the Pi:

```bash
sudo raspi-config nonint do_vnc 0
sudo reboot
```

Join `spine` again and open a VNC client (RealVNC Viewer or TigerVNC) to `10.42.0.1`. SSH and FileZilla use that same address.

To turn the access point off and join another Wi-Fi network:

```bash
sudo nmcli connection down spine
sudo nmcli connection modify spine connection.autoconnect no
sudo nmcli device wifi connect "YourHomeWiFi" password "YourWiFiPassword"
```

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
| Set up a new Raspberry Pi | [Set up a new Raspberry Pi 5](#set-up-a-new-raspberry-pi-5) |
| Run on a Pi that is already set up | `cd spine-cooling-runtime`, `source venv/bin/activate`, `python src/main.py` |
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
| `stepper_driver.py` | Peristaltic pump (TB6600 step/dir/enable via lgpio) |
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

A new image is steps 1 to 9 at the top of this file. This section is a PC, or a Pi that already opens the app.

1. Clone https://github.com/PatrykPrezyna/spine-cooling-runtime.git
2. Create a virtual environment. On Windows, use Python from python.org or the Microsoft Store. Miniconda and Anaconda ship a PyQt6 build whose DLLs fail to load, and the window never opens.

   ```bash
   python -m venv venv
   source venv/bin/activate  # Windows: venv\Scripts\activate
   ```

3. Install dependencies. On a PC this is PyQt6 and PyYAML. On the Pi, GPIO comes from `python3-lgpio` and `python3-rpi-lgpio` in step 4, not from this file. Blinka and the other Pi packages install here.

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
| `logs/<session>_sensors.csv` | `ui.update_interval_ms` (250 ms → 4 Hz) | Temperatures, ADC voltage, setpoint, pump, compressor, and one-second pressure mean/max/min |
| `logs/<session>_pressure_100Hz.csv` | `pressure_sensors.capture_rate_hz` (100 Hz), only while **Pressure log** is on | Every pressure sample and its ADC voltage |
| `logs/<session>_status_and_errors.csv` | On each event | State transitions, STOP errors, warnings (including clears) |

The sensor file records each pressure as a one-second mean, max, and min, taken from the fast samples, so a roller pulse does not land on a random point. On **Service → Manual Operation**, **Pressure log** (the right-hand button on the USB row) opens the 100 Hz file. It stays off until that button is on. Turning it off and on again writes `<session>_pressure_100Hz_run02.csv`, `_run03`, and so on.

Join the periodic files on the timestamp. The fast file has the pressure detail; the sensor file has the temperatures around it:

```python
import pandas as pd

session = pd.read_csv("20260817_170941_sensors.csv", parse_dates=["timestamp"])
fast = pd.read_csv("20260817_170941_pressure_100Hz.csv", parse_dates=["timestamp"])
merged = pd.merge_asof(fast, session, on="timestamp", direction="nearest")
```

### Copy logs off the Pi

FileZilla, port 22, then `spine-cooling-runtime/logs`. The Pi address is `ifconfig` (or `hostname -I`).

Or plug in a USB stick (exFAT or FAT32) before the run. The name on the stick does not matter. The Pi records the whole test in `logs/` whether or not the stick is in. The stick is not written during the test.

Open **Service → Manual Operation** and press **Save to USB**. That copies the new logs and leaves the stick mounted, so press it again for a later copy. **Eject** copies anything still new, syncs, unmounts, and powers the stick off. Wait until the status says **Unplug now**, then take the stick. Pulling it while it says **Saving…** or **Ejecting…** can corrupt the filesystem, and on a worn stick that can stop the controller from showing up again. After that, the stick stays quiet until it is unplugged and inserted again.

A write error stops the copy so a failing stick is not written until it dies. The copy also stops while less than 64 MB is free. Either way the logs are still on the Pi.

Format a stick as exFAT. The volume name can be anything.

```text
Windows:  format E: /FS:exFAT
```

On Windows, leave off `/Q` so the format scans the media. Check the drive letter before you run it. Do not format `C:`.

Set `logging.usb.enabled: false` in `config.yaml` to leave the stick unused.

## Troubleshooting temperatures

If the main app shows no temperatures, check the bus without the UI:

```bash
python examples/ads1115_thermistors.py      # all 8 ADS1115s, every pin as a thermistor
python examples/ads1115_thermistors.py 1    # four chips on /dev/i2c-1
python examples/ads1115_thermistors.py 3    # four chips on /dev/i2c-3
```

Live numbers mean that bus and ADS1115 are fine — compare the names with `config.yaml`. No devices, or only one bus, means the connector, overlay, address, or pull-ups. Check with `ls /dev/i2c-1 /dev/i2c-3` and `sudo i2cdetect -y 1` / `sudo i2cdetect -y 3`.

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
