# Robo Rover — Autonomous Mine Surveillance & Multi-Hazard Predictive System

Unified production platform integrating edge AI vision, 2D SLAM LiDAR, Arduino Mega sensor telemetry, multi-horizon machine learning forecasting (+30s, +60s, +120s), NIOSH fire source diagnosis, and statutory mine safety compliance.

Developed for dual-platform operation: **Windows laptop development & testing** and **Raspberry Pi 5 (8GB RAM)** deployment.

---

## 1. System Architecture

```
                                    +----------------------------------------+
                                    |        RoboRover Command Console       |
                                    |   (Flask Web Server on Port 5000)      |
                                    +----------------------------------------+
                                                        |
                         +------------------------------+------------------------------+
                         |                                                             |
            +------------v------------+                                   +------------v------------+
            |    TelemetryState       |                                   |  Camera & Human Detection|
            | (Single Source of Truth)|                                   |   (TFLite MobileNet SSD)|
            +------------+------------+                                   +-------------------------+
                         |
      +------------------+------------------+
      |                  |                  |
+-----v-----+      +-----v-----+      +-----v-----+
|  HARDWARE |      |  7-MODEL  |      |   SQLITE  |
| ACQUISITION      | ML ENGINE |      |  STORAGE  |
+-----------+      +-----------+      +-----------+
      |                  |                  |
 Arduino Mega     12-Sample Buffer      Historical
 USB Serial         CH4 & CO            Summaries
 (5s loop)        +30s/+60s/+120s       (rover_
 YDLIDAR X2       NIOSH Fire Classifier  telemetry.db)
```

### Key Modules:
- **`app.py`**: Single main Flask web server hosting tactical dashboard, MJPEG vision feed, and REST APIs.
- **`core/telemetry_state.py`**: Thread-safe global state tracking hardware health, sensor metrics, ML forecasts, and alarms.
- **`core/database.py`**: Resilient SQLite storage manager for offline telemetry buffering and trend retrieval.
- **`hardware/arduino_serial.py`**: USB serial interface reading Arduino Mega every 5 seconds, converting raw ADC voltages to calibrated gas metrics.
- **`hardware/camera_service.py`**: Unified camera abstraction supporting Windows webcams (DirectShow/MSMF), Raspberry Pi Picamera2, and tactical standby patterns.
- **`hardware/ydlidar_service.py`**: Driver for YDLIDAR X2 scanning 360-degree point clouds across COM ports and Linux `/dev/ttyUSB*`.
- **`ml/engine.py`**: Pre-loads all 7 production Joblib models, maintains a 12-sample (60s) buffer, executes multi-horizon gas forecasting, evaluates NIOSH Tewarson Heat Release Rate (HRR in kW), and enforces statutory rules.
- **`ml/human_detector.py`**: Asynchronous MobileNet SSD person detection with Non-Maximum Suppression (NMS) and HUD rendering.
- **`simulation/sensor_simulator.py`**: 5-second simulated telemetry generator for testing on Windows without hardware.

---

## 2. Machine Learning Suite (7 Production Models)

| Model Artifact | Target Gas / Hazard | Forecast Horizon | Performance Metric |
|---|---|---|---|
| `methane_30s.joblib` | MQ-4 Methane ($CH_4$) | **+30 seconds** ahead | $R^2 = 0.9056$ |
| `methane_60s.joblib` | MQ-4 Methane ($CH_4$) | **+60 seconds** ahead | $R^2 = 0.8638$ |
| `methane_120s.joblib` | MQ-4 Methane ($CH_4$) | **+120 seconds** ahead | $R^2 = 0.7568$ |
| `co_30s.joblib` | MQ-7 Carbon Monoxide ($CO$) | **+30 seconds** ahead | $R^2 = 0.9926$ |
| `co_60s.joblib` | MQ-7 Carbon Monoxide ($CO$) | **+60 seconds** ahead | $R^2 = 0.9885$ |
| `co_120s.joblib` | MQ-7 Carbon Monoxide ($CO$) | **+120 seconds** ahead | $R^2 = 0.9783$ |
| `fire_classifier.joblib` | NIOSH Fire Source Classification | Real-time source diagnosis | $99.92\%$ accuracy |

### Dual-Mechanism Statutory Alarm Invariant
1. **Rule-Based Immediate Alarms**: Enforces MSHA standard thresholds ($CH_4 \ge 1.0\%$ Warning, $CH_4 \ge 1.5\%$ Mandatory Power Cut-Off) and OSHA limits ($CO \ge 35\text{ ppm}$ Warning, $CO \ge 50\text{ ppm}$ Evacuation Alarm).
2. **Predictive Advisories**: ML models project future breaches 30, 60, and 120 seconds into the future.
3. **Core Safety Invariant**: ML forecasts **never** suppress, downgrade, or cancel an active rule-based alarm.

---

## 3. Hardware vs. Simulation Modes

### Operating Modes:
- **`HARDWARE_MODE`**:
  - Connects to physical Arduino Mega on USB (`COM4` / `/dev/ttyACM0`).
  - Reads sensor lines every 5 seconds.
  - **No fake random data**: Unwired sensors (e.g. DHT temperature, ultrasonic) report `null` and are displayed as `N/A` on the dashboard.
  - Detects physical disconnections and flags `TELEMETRY FAULT`.
- **`SIMULATION_MODE`**:
  - Emulates 5-second sensor cycles on Windows laptops without requiring attached hardware.
  - Provides 5 repeatable scenarios switchable from the sidebar or via API:
    1. **Normal Mine**: Baseline safe mine atmosphere ($CH_4 \approx 0.15\%, CO \approx 2\text{ ppm}$).
    2. **Rising Methane**: Simulates gas leakage ramping past $1.0\%$ and $1.5\%$.
    3. **Rising CO**: Simulates carbon monoxide surge breaching $35\text{ ppm}$ and $50\text{ ppm}$.
    4. **Smoldering Fire**: Evolving coal fire with smoke ($>0.70$), high CO ($>50\text{ ppm}$), thermal rise, and positive Heat Release Rate ($>30\text{ kW}$).
    5. **Disconnected**: Simulates broken serial communication / missing sensor signal.

---

## 4. Quickstart Guide (Windows Laptop)

### 1. Install Dependencies
```bash
python -m pip install -r requirements.txt
```

### 2. Run the Unified Application (Simulation Mode by default)
```bash
python app.py
```

### 3. Open Command Console in Browser
Navigate to:
```
http://localhost:5000
```

- Watch the 12-sample (60-second) warmup counter initialize the ML buffer.
- View live camera feed with MobileNet SSD human detection.
- Click **Controls & Alerts** to test the 5 simulation scenarios.
- Click the central circular AI badge to inspect the 7-model prediction matrix.

---

## 5. Deployment Guide (Raspberry Pi 5)

### 1. Target Hardware Connections
- **Arduino Mega**: Connect via USB-A to USB-B cable to Raspberry Pi 5 USB 3.0 port (`/dev/ttyACM0`).
- **YDLIDAR X2**: Connect USB adapter to Raspberry Pi 5 USB 2.0 port (`/dev/ttyUSB0`).
- **Camera**: Connect Raspberry Pi CSI camera to Cam/Disp port via ribbon cable.
- **Sensors on Arduino Mega**:
  - Pin A0: MQ-2 (Smoke / LPG)
  - Pin A1: MQ-4 (Methane $CH_4$)
  - Pin A2: MQ-7 (Carbon Monoxide $CO$)
  - Pin D2: DHT22 (Temp / Humidity)
  - Pin D4-D11: HC-SR04 Ultrasonic bump sensors

### 2. Arduino Mega Firmware Line Format
The Arduino should transmit readings every 5 seconds over Serial (9600 baud):
```
MQ-2: 450 | MQ-4: 210 | MQ-7: 150 | TEMP: 24.5 | HUM: 58.0 | PRESS: 1013.2
```
*(Or JSON format: `{"mq2": 450, "mq4": 210, "mq7": 150, "temp": 24.5, "hum": 58.0}`)*

### 3. Set Environment Variable & Run
```bash
export ROVER_MODE="HARDWARE"
python3 app.py
```

---

## 6. Running Unit Tests

Run the complete test suite to verify models, simulation scenarios, and database logging:
```bash
python -m unittest discover tests
```
