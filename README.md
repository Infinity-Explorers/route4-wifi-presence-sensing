# Route 4 — Wi-Fi RSSI-Based Human Presence Sensing

An experimental RF sensing prototype investigating how 2.4 GHz Wi-Fi Received Signal Strength Indicator (RSSI) fluctuations reflect human presence and movement across a wireless link.

A 2.4 GHz Wi-Fi router acts as the RF transmitter, an ESP32 microcontroller scans the router's beacon frames (optionally using custom/FEKO-designed transmit and receive antennas), and a Python desktop application parses, logs, analyzes, and visualizes the signal in real time.

> **Scientific Note:** Multipath reflections, body shadowing, interference, and router behavior can make RSSI either rise or fall. This system flags statistically significant signal deviations (`POSSIBLE_CHANGE`) for experimental evaluation rather than safety-grade presence confirmation.

---

## System Architecture

```text
[2.4 GHz Wi-Fi Router]  ~~~ Wireless RF Link ~~~>  [ESP32 Wi-Fi Scanner]
     (Tx Antenna)          (LoS / Multipath)           (Rx Antenna)
                                                            │
                                                USB Serial (115200 baud)
                                       DATA,<ms>,"<ssid>","<bssid>",<ch>,<rssi>
                                                            │ok
                                                            ▼
                                              ┌───────────────────────────┐
                                              │     python/main.py        │
                                              ├───────────────────────────┤
                                              │ 1. serial_reader.py       │
                                              │ 2. visualizer.py (Live UI)│
                                              │ 3. data_logger.py (CSV)   │
                                              └───────────────────────────┘
```

1. **RF Source:** A 2.4 GHz router broadcasts standard Wi-Fi beacon frames (the ESP32 does **not** need the Wi-Fi password or internet access).
2. **ESP32 Receiver:** Discovers the target router, locks onto its 2.4 GHz channel for fast scanning (~2.5–3 readings/sec), and streams structured `DATA,...` lines over USB serial.
3. **Python Pipeline:** Validates serial records, calibrates an empty-room baseline, flags `STABLE` vs. `POSSIBLE_CHANGE` states on a live dark-themed dashboard, and logs timestamped rows to Excel-ready CSV files in `data/`.

---

## Repository Structure

```text
route4-wifi-presence-sensing/
├── README.md                                  # Project overview & execution guide
├── requirements.txt                           # Python package dependencies
├── .gitignore                                 # Git ignore rules
│
├── firmware/
│   └── esp32_wifi_scanner/
│       └── esp32_wifi_scanner.ino             # ESP32 Arduino sketch (fast channel-locking scanner)
│
├── python/
│   ├── main.py                                # Integrated CLI & live application entry point
│   ├── serial_reader.py                       # USB serial reader & DATA contract parser
│   ├── data_logger.py                         # Timestamped UTF-8-BOM CSV logger
│   ├── visualizer.py                          # BaselineTracker & live Matplotlib dashboard
│   └── radiation_pattern.py                   # Interactive 45° polar radiation pattern measurer
│
├── data/
│   ├── .gitkeep
│   └── example_session_simulated.csv          # Sample CSV output
│
├── docs/
│   ├── MEMBER_1_FIRMWARE.md                   # Firmware specification (Menna)
│   ├── MEMBER_2_DATA_ACQUISITION.md           # Serial & CSV specification (Yousef)
│   ├── MEMBER_3_ANALYSIS_VISUALIZATION.md     # Signal analysis & visualization spec (Tasneem)
│   └── MEMBER_4_INTEGRATION_TESTING.md        # Integration & experimental lead spec (Mostafa)
│
└── tests/
    ├── README.md                              # Test documentation
    ├── test_data_acquisition.py               # Parser, serial reader & CSV logger unit tests
    ├── test_integration.py                    # End-to-end pipeline & visualizer tests
    └── test_radiation_pattern.py              # Interactive & headless radiation pattern tests
```

---

## Prerequisites & Installation

### Hardware (for Live Mode)
- **Wi-Fi RF Source:** Any 2.4 GHz Wi-Fi router (e.g., TE Data router) or mobile hotspot configured to 2.4 GHz.
- **Receiver:** ESP32 development board (e.g., ESP32-WROOM-32 / DevKit V1) + data-capable USB cable.
- **Host PC:** Windows (or Linux/macOS) laptop with Python 3.9+ and USB-UART drivers (`CP210x` or `CH340`) installed.

### Python Setup
Open a terminal in the project root folder and install the dependencies:

```powershell
# 1. Create and activate a virtual environment (recommended)
python -m venv .venv
.venv\Scripts\activate

# 2. Install required packages
pip install -r requirements.txt
```

---

## How to Run the Project

### Mode 1: Simulation Mode (Test Immediately Without ESP32)

You can test the entire pipeline (calibration, live graph, change detection, and CSV recording) without connecting any hardware:

```powershell
# Launch live real-time graph with simulated Wi-Fi readings
python python/main.py --simulate
```

For a quick headless console test (no plot window, stops automatically after 10 seconds):

```powershell
python python/main.py --simulate --no-plot --duration 10 --label EMPTY
```

---

### Mode 2: Live Hardware Mode (Router + ESP32)

#### Step 1 — Prepare the 2.4 GHz Router
1. Power on the router and confirm its **2.4 GHz** band is enabled (standard ESP32 boards do not scan 5 GHz).
2. *(Recommended)* In the router admin page (e.g., `192.168.1.1`), set the Wi-Fi channel to a **fixed channel** (`1`, `6`, or `11`) instead of `Auto` so channel hopping does not disturb RSSI measurements.

#### Step 2 — Flash the ESP32 Firmware
1. Open [`firmware/esp32_wifi_scanner/esp32_wifi_scanner.ino`](firmware/esp32_wifi_scanner/esp32_wifi_scanner.ino) in **Arduino IDE**.
2. Edit line 4 to set your router's exact 2.4 GHz Wi-Fi name (`SSID`):
   ```cpp
   const char* targetSSID = "Your_2.4GHz_Router_SSID";
   ```
   *(Optional)* Set `targetBSSID` if you have multiple access points with the same SSID, or leave it `""` to match by SSID automatically.
3. Select **Board:** `ESP32 Dev Module`, choose the ESP32 **Port**, and click **Upload**.
4. Optional check: Open Arduino **Serial Monitor** at **`115200` baud** and verify lines like:
   ```text
   ESP32 Started
   DATA,1840,"Your_2.4GHz_Router_SSID","AA:BB:CC:DD:EE:FF",6,-54
   ```
5. **Important:** **Close the Arduino Serial Monitor** before running Python so the COM port is not locked!

#### Step 3 — Run the Python Application
Check available serial ports if needed:
```powershell
python python/serial_reader.py --list
```

Start the live monitoring dashboard and CSV logger (auto-detects the ESP32 USB port if only one is connected, or pass `--port` explicitly):
```powershell
python python/main.py --port COM5 --label EMPTY
```

To stop a session cleanly, **close the plot window** or press **`Ctrl+C`** in the terminal. A full session summary (record count, baseline, min/max/mean RSSI, and saved CSV file path) will print automatically.

---

## Command-Line Options (`python/main.py`)

| Flag | Default | Description |
|---|---|---|
| `--port <COMx>` | Auto-detect | Serial port of the ESP32 (e.g., `COM3`, `COM5`, `/dev/ttyUSB0`). |
| `--baud <INT>` | `115200` | UART baud rate matching `Serial.begin(115200)` in firmware. |
| `--label <STR>` | `EMPTY` | Ground-truth session tag saved to CSV & filename (`EMPTY`, `OCCUPIED_STILL`, `MOVEMENT`, or custom tag). |
| `--calibrate <N>` | `15` | Number of initial samples used to compute the empty-room baseline. |
| `--bssid <MAC>` | None | Keep readings only from this router MAC address (`AA:BB:CC:DD:EE:FF`). |
| `--simulate` / `--mock` | Off | Use built-in synthetic RSSI generator instead of a physical ESP32. |
| `--no-plot` | Off | Run in headless terminal mode (logs CSV and prints status without GUI). |
| `--duration <SEC>` | Unlimited | Automatically stop recording after `<SEC>` seconds. |
| `--max-records <N>` | Unlimited | Automatically stop recording after `<N>` valid readings. |
| `--out <PATH>` | `data/<label>_<UTC>.csv` | Custom output path for the recorded CSV file (never overwrites existing files). |

### Standalone Module Utilities
Each Python module can also be run independently for debugging:
- **Serial inspection only:** `python python/serial_reader.py --port COM5 --count 10`
- **Headless CSV logger only:** `python python/data_logger.py --port COM5 --label EMPTY --duration 30`
- **Standalone UI demo:** `python python/visualizer.py`
- **Interactive radiation pattern measurer:** `python python/radiation_pattern.py --simulate`

---

### Mode 3: Antenna Radiation Pattern Measurement (`22.5°` Steps + Symmetry Mirror)

To measure and plot the real-world **Polar Radiation Pattern (in dBm)** by measuring **8 points** across the $0^\circ$–$157.5^\circ$ half-circle ($0^\circ, 22.5^\circ, 45^\circ, 67.5^\circ, 90^\circ, 112.5^\circ, 135^\circ, 157.5^\circ$) and automatically mirroring across the $0^\circ$–$180^\circ$ symmetry axis:

```powershell
# Test with simulated Monopole+Ground butterfly pattern:
python python/radiation_pattern.py --simulate

# Run with real ESP32 connected (auto-detects port, or pass --port COM5):
python python/radiation_pattern.py --port COM5 --samples 10

# Optional: full 360° manual sweep without mirroring (e.g. 45° steps):
python python/radiation_pattern.py --port COM5 --no-mirror --step 45
```

**How it works:**
1. Keep the router and ESP32 distance fixed, orient the receiver at **`0°`**, and click **`Capture 0° [Space]`** (or press `Space`/`Enter`) in the plot window.
2. The app averages `10` live readings (~3.7 seconds), plots the measured point and its mirrored counterpart, and prompts you to rotate to **`22.5°`**.
3. Repeat through **`157.5°`**. Use **`Undo Last [Backspace]`** anytime to re-measure an angle.
4. Once all 8 angles are captured, it closes the full $360^\circ$ loop and automatically exports both `data/radiation_pattern_<TIMESTAMP>.csv` and `data/radiation_pattern_<TIMESTAMP>.png`.

---

## How Detection & Experimental Labeling Work

### Automatic Signal Status Detection
Detection depends **solely on incoming RSSI values** (it never uses `--label` to make decisions):
1. **`CALIBRATING (k/N)`:** Collects the first `N` samples (default `15` — keep the room empty and stationary during these first few seconds) to compute baseline mean $\mu$ and standard deviation $\sigma$.
2. **`STABLE`:** Current reading stays within $\mu \pm \text{threshold}$, where $\text{threshold} = \max(2\sigma,\; 1.5\text{ dB})$.
3. **`POSSIBLE_CHANGE`:** Current reading deviates beyond $\mu \pm \text{threshold}$, indicating a signal perturbation.

### Why `--label` Exists (Ground Truth)
Passing `--label` tags the output CSV file with the **actual physical test condition** so you can evaluate false-alarm rates and detection rates afterward:
1. **Empty Room Baseline Trial:**
   ```powershell
   python python/main.py --port COM5 --label EMPTY --duration 60
   ```
2. **Occupied Stationary Trial:**
   ```powershell
   python python/main.py --port COM5 --label OCCUPIED_STILL --duration 60
   ```
3. **Human Movement / LoS Crossing Trial:**
   ```powershell
   python python/main.py --port COM5 --label MOVEMENT --duration 60
   ```

> Keep router and ESP32 positions, heights (~1.0–1.2 m), and antenna orientations fixed across all comparison runs.

---

## Shared Data Formats

### 1. ESP32-to-Python Serial Contract (`115200` baud)
```text
DATA,<esp32_millis>,"<ssid>","<bssid>",<channel>,<rssi>
```
Example:
```text
DATA,12345,"LabRouter","AA:BB:CC:DD:EE:FF",6,-57
```

### 2. Logged CSV Output (`data/<label>_<YYYYMMDD_HHMMSS>.csv`)
Encoded in `UTF-8 with BOM` so Microsoft Excel opens all characters cleanly:

| Column | Example | Description |
|---|---|---|
| `timestamp_utc` | `2026-11-29T19:47:45.815Z` | Host UTC timestamp (ISO 8601 with milliseconds) |
| `esp32_millis` | `12345` | ESP32 uptime in milliseconds |
| `ssid` | `LabRouter` | Router 2.4 GHz network name |
| `bssid` | `AA:BB:CC:DD:EE:FF` | Router MAC address |
| `channel` | `6` | 2.4 GHz Wi-Fi channel (`1`–`14`) |
| `rssi_dbm` | `-57` | Measured signal strength in dBm |
| `baseline_dbm` | `-55.4` | Calibrated baseline mean in dBm (blank while calibrating) |
| `status` | `STABLE` | `CALIBRATING (k/N)`, `STABLE`, or `POSSIBLE_CHANGE` |
| `session_label` | `EMPTY` | Ground-truth condition label supplied via `--label` |

---

## Running Automated Tests

Run the full unit and integration test suite (28 tests covering serial parsing, malformed input resilience, disconnect recovery, Excel CSV output, baseline calibration, and live `main.py` integration):

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
```

---

## Troubleshooting

- **`Access is denied` / `The port is busy`:**
  Close the Arduino IDE **Serial Monitor**, PuTTY, or any other terminal holding the COM port, then re-run `python python/main.py`.
- **`No DATA records... non-DATA line(s) arrived (likely 'Target Router Not Found')`:**
  Check that `targetSSID` in [`esp32_wifi_scanner.ino`](firmware/esp32_wifi_scanner/esp32_wifi_scanner.ino) matches your router's exact 2.4 GHz SSID (case-sensitive) and that the router's 2.4 GHz radio is turned on.
- **`No serial ports detected`:**
  Use a data-capable USB cable (not a charge-only cable) and verify the ESP32 appears under Windows **Device Manager → Ports (COM & LPT)**.

---

## Team Responsibilities & Ownership

| Member | Role | Owned Paths | Detailed Spec |
|---|---|---|---|
| **Menna** | ESP32 Firmware Developer | [`firmware/esp32_wifi_scanner/`](firmware/esp32_wifi_scanner/) | [`docs/MEMBER_1_FIRMWARE.md`](docs/MEMBER_1_FIRMWARE.md) |
| **Yousef** | Data Acquisition Developer | [`python/serial_reader.py`](python/serial_reader.py), [`python/data_logger.py`](python/data_logger.py) | [`docs/MEMBER_2_DATA_ACQUISITION.md`](docs/MEMBER_2_DATA_ACQUISITION.md) |
| **Tasneem** | Signal Analysis & Visualization Developer | [`python/visualizer.py`](python/visualizer.py) | [`docs/MEMBER_3_ANALYSIS_VISUALIZATION.md`](docs/MEMBER_3_ANALYSIS_VISUALIZATION.md) |
| **Mostafa** | Integration & Testing Lead | [`README.md`](README.md), [`python/main.py`](python/main.py), [`docs/`](docs/), [`tests/`](tests/) | [`docs/MEMBER_4_INTEGRATION_TESTING.md`](docs/MEMBER_4_INTEGRATION_TESTING.md) |
