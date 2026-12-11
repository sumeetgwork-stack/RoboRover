# RoboRover — Control-Room Base Station Deployment & Setup Guide

## 1. Architecture Overview

- **Control-Room Windows PC:** Hosts the Flask dashboard (`app.py`, port `5000`), SQLite telemetry database (`rover_telemetry.db`), 7-model ML engine, TFLite MobileNet SSD human detector, **ESP32 AP TCP Client** (`ESP32WiFiReceiver` → `192.168.4.1:9000`), Wi-Fi MJPEG video receiver, and failover monitor (`NETWORK` / `LORA_FALLBACK` / `DISCONNECTED`).
- **Operator ESP32 (`Operator_ESP_NOW_Control_LoRa_RX_CONFIGURED.ino`):** Runs in `WIFI_AP_STA` mode on Channel 1. Sends joystick commands to the Rover ESP32 over ESP-NOW, receives `PI,...` LoRa packets via E220-400T30D, hosts Wi-Fi AP **`RoboRover_BaseStation`** (`192.168.4.1`), and streams LoRa packets to the Windows PC over **TCP Port `9000`** (plus optional USB Serial debug).
- **Rover ESP32 (`Rover_ESP_NOW_RX_LoRa_TX_CONFIGURED.ino`):** Receives ESP-NOW joystick commands (`CMD,...` → Arduino Mega `Serial1` via GPIO32/33) and transmits `PI,...` lines (<= 150 chars) over E220-400T30D LoRa.
- **Rover Raspberry Pi 5:** Runs `rover/rover_service.py` to read Arduino Mega sensors, evaluate the 7 ML models, output `PI,DATA,...` packets, and stream MJPEG video on port `8080` over Wi-Fi/LAN when the control room (`GET /api/connection/health`) is reachable.

---

## 2. Recommended E220-400T30D ↔ ESP32 DevKit V1 Wiring (Both Ends)

| E220-400T30D Pin | ESP32 DevKit V1 Pin | Notes |
|---|---|---|
| `VCC` | `5V (VIN)` | E220-400T30D (1W) requires 5V rail (>=500 mA); add 100 uF capacitor if brownouts occur |
| `GND` | `GND` | Common ground |
| `TXD` | `GPIO 16` (`RX2`) | 3.3V UART TX from E220 to ESP32 |
| `RXD` | `GPIO 17` (`TX2`) | 3.3V UART RX to E220 |
| `M0` | `GPIO 18` | Driven `LOW` (Normal Mode 0, transparent UART-RF) |
| `M1` | `GPIO 19` | Driven `LOW` (Normal Mode 0, transparent UART-RF) |
| `AUX` | `GPIO 4` | Input (module ready status) |

Recommended E220 RF defaults: **9600 bps 8N1 UART**, **Channel 23 (433.125 MHz)**, **Normal Mode (M0=0, M1=0)**, matching air data rate on both modules.

---

## 3. Control-Room ESP32 Setup

1. Open [esp32_control_room_ap.ino](firmware/esp32_control_room_ap/esp32_control_room_ap.ino) in Arduino IDE.
2. Update `AP_PASSWORD` if desired (minimum 8 characters; default SSID is `RoboRover_BaseStation`, static IP `192.168.4.1`, TCP port `9000`).
3. Select board **ESP32 Dev Module** and flash to the control-room ESP32 DevKit V1.
4. Connect the Windows control-room PC to Wi-Fi SSID **`RoboRover_BaseStation`**.

---

## 4. Windows Control-Room PC Setup

1. Install Python 3.11 and dependencies inside a fresh virtual environment:
   ```powershell
   cd RoboRover_Final
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
2. Configure environment variables before starting `app.py` (adjust `ROVER_VIDEO_HOST` to your Raspberry Pi's IP on the shared Wi-Fi/LAN):
   ```powershell
   $env:ROVER_MODE="HARDWARE"
   $env:ROVER_TELEMETRY_SOURCE="LORA_WIFI"
   $env:ESP32_AP_HOST="192.168.4.1"
   $env:ESP32_TCP_PORT="9000"
   $env:CAMERA_SOURCE_MODE="REMOTE_HTTP"
   $env:ROVER_VIDEO_HOST="192.168.4.2"
   $env:ROVER_VIDEO_PORT="8080"
   python app.py
   ```
3. Open the dashboard on the Windows PC (or another device on the LAN):
   - Local: `http://localhost:5000`
   - LAN: `http://<CONTROL_ROOM_PC_IP>:5000`

*(If using CSV packets with a different field order than `seq,ts,mq2,mq4,mq7,temp,hum,press,batt,enc_l,enc_r`, set `LORA_CSV_FIELDS` accordingly. JSON and legacy `MQ-2: ... | MQ-4: ... | MQ-7: ...` lines are also decoded automatically.)*

---

## 5. Raspberry Pi 5 Rover Video Service Setup

1. Connect the Raspberry Pi 5 to the same Wi-Fi/LAN reachable by the control-room PC (e.g., `RoboRover_BaseStation` or shared base-station LAN).
2. Start the video sender (no Flask dashboard runs on the Pi):
   ```bash
   cd RoboRover_Final
   export CONTROL_ROOM_HOST="192.168.4.1"   # Control-room PC IP on the shared network
   export CONTROL_ROOM_PORT="5000"
   export ROVER_ADVERTISED_HOST="$(hostname -I | awk '{print $1}')"
   python3 -m rover.video_sender
   ```

---

## 6. Testing Failover & Troubleshooting

- **Network Mode:** Both Wi-Fi video (`NETWORK MODE`) and LoRa (`LoRa: Receiving`) are active; live camera feed appears on `/video_feed`.
- **LoRa Fallback Mode:** Disconnect the Raspberry Pi Wi-Fi or stop `rover.video_sender`. Within `VIDEO_STALE_FRAME_TIMEOUT_S` (default 6s), the camera panel switches to `NETWORK VIDEO UNAVAILABLE` (no frozen frame), mode switches to `LORA FALLBACK MODE`, and gas/environmental gauges + ML + SQLite continue updating from LoRa.
- **Automatic Recovery:** Restore Raspberry Pi Wi-Fi; after `NETWORK_RECOVERY_HYSTERESIS` (2) consecutive frames/health checks, video automatically resumes on `/video_feed` without restarting Flask or refreshing the browser.
- **Disconnected Mode:** Power off the rover LoRa transmitter; after `LORA_DISCONNECT_TIMEOUT_S` (25s), mode transitions to `DISCONNECTED MODE` and preserved readings are clearly marked `STALE DATA`.
- **Running Automated Tests:**
  ```powershell
  python -m unittest discover -s tests -v
  ```
