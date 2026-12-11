"""
Robo Rover — Unified Configuration Module
Supports both Windows development and Raspberry Pi 5 deployment.
"""

import os
import sys
from pathlib import Path

# Base Paths
BASE_DIR = Path(__file__).resolve().parent
MODELS_DIR = BASE_DIR / "models"
CALIBRATION_FILE = MODELS_DIR / "sensor_calibration.json"
SQLITE_DB_PATH = BASE_DIR / "rover_telemetry.db"

# Operating Mode: "HARDWARE" or "SIMULATION"
# In SIMULATION mode, realistic scenario telemetry is generated every 5s.
# In HARDWARE mode, telemetry is received from the control-room ESP32 LoRa-WiFi bridge
# (or local Arduino USB serial when TELEMETRY_SOURCE="ARDUINO_SERIAL").
DEFAULT_MODE = os.environ.get("ROVER_MODE", "SIMULATION").upper()
CURRENT_MODE = DEFAULT_MODE if DEFAULT_MODE in ("HARDWARE", "SIMULATION") else "SIMULATION"

# Telemetry Source in HARDWARE mode:
#   "LORA_WIFI"       -> Control-room Operator ESP32 AP TCP bridge (192.168.4.1:9000)
#   "OPERATOR_SERIAL" -> Operator ESP32 connected via USB serial (115200 baud)
#   "ARDUINO_SERIAL"  -> Legacy direct Arduino Mega USB serial
TELEMETRY_SOURCE = os.environ.get("ROVER_TELEMETRY_SOURCE", "LORA_WIFI").upper()
if TELEMETRY_SOURCE not in ("LORA_WIFI", "OPERATOR_SERIAL", "ARDUINO_SERIAL"):
    TELEMETRY_SOURCE = "LORA_WIFI"

# Available Simulation Scenarios:
# "normal", "rising_methane", "rising_co", "fire", "disconnected"
CURRENT_SCENARIO = os.environ.get("ROVER_SCENARIO", "normal").lower()

# Sampling and Buffer Settings
SAMPLE_INTERVAL = 5.0  # seconds between cycles (matches ML training sample frequency)
BUFFER_SIZE = 12       # 12 samples * 5s = 60s history window required for inference

# Arduino Serial Configuration (legacy / local direct mode)
IS_WINDOWS = sys.platform.startswith("win")
ARDUINO_PORT = os.environ.get("ARDUINO_PORT", "COM4" if IS_WINDOWS else "/dev/ttyACM0")
ARDUINO_BAUD = int(os.environ.get("ARDUINO_BAUD", 9600))

# YDLIDAR X2 Configuration
YDLIDAR_PORT = os.environ.get("YDLIDAR_PORT", "COM3" if IS_WINDOWS else "/dev/ttyUSB0")
YDLIDAR_BAUD = int(os.environ.get("YDLIDAR_BAUD", 115200))

# Flask Web Server Settings (Control-Room Base Station)
SERVER_HOST = os.environ.get("ROVER_HOST", "0.0.0.0")
SERVER_PORT = int(os.environ.get("ROVER_PORT", 5000))
DEBUG = os.environ.get("ROVER_DEBUG", "False").lower() in ("true", "1")
CONTROL_ROOM_ID = os.environ.get("CONTROL_ROOM_ID", "ROBOROVER-CTRL-01")

# ============================================================
# CONTROL-ROOM ESP32 AP & E220-400T30D LORA BRIDGE SETTINGS
# ============================================================
# Control-room ESP32 DevKit V1 operates as a Wi-Fi AP (192.168.4.1)
# bridging E220-400T30D UART packets over TCP to this Windows PC.
ESP32_AP_SSID = os.environ.get("ESP32_AP_SSID", "RoboRover_BaseStation")
ESP32_AP_HOST = os.environ.get("ESP32_AP_HOST", "192.168.4.1")
ESP32_TCP_PORT = int(os.environ.get("ESP32_TCP_PORT", 9000))
ESP32_CONNECT_TIMEOUT = float(os.environ.get("ESP32_CONNECT_TIMEOUT", 5.0))
ESP32_READ_TIMEOUT = float(os.environ.get("ESP32_READ_TIMEOUT", 10.0))
ESP32_RECONNECT_INITIAL_S = float(os.environ.get("ESP32_RECONNECT_INITIAL_S", 1.0))
ESP32_RECONNECT_MAX_S = float(os.environ.get("ESP32_RECONNECT_MAX_S", 10.0))
ESP32_MAX_LINE_BYTES = int(os.environ.get("ESP32_MAX_LINE_BYTES", 1024))

# Operator ESP32 USB Serial Configuration (Operator_ESP_NOW_Control_LoRa_RX_CONFIGURED.ino)
OPERATOR_ESP32_PORT = os.environ.get("OPERATOR_ESP32_PORT", "AUTO")
OPERATOR_ESP32_BAUD = int(os.environ.get("OPERATOR_ESP32_BAUD", 115200))

# Recommended E220-400T30D LoRa UART & RF reference parameters
E220_UART_BAUD = int(os.environ.get("E220_UART_BAUD", 9600))
E220_RF_CHANNEL = int(os.environ.get("E220_RF_CHANNEL", 23))  # 433.125 MHz

# ============================================================
# LORA TELEMETRY PACKET DECODING & TIMEOUT THRESHOLDS
# ============================================================
LORA_PACKET_DELIMITER = os.environ.get("LORA_PACKET_DELIMITER", ",")
LORA_PACKET_TERMINATOR = os.environ.get("LORA_PACKET_TERMINATOR", "\n")
LORA_CSV_FIELDS = [
    f.strip()
    for f in os.environ.get(
        "LORA_CSV_FIELDS",
        "seq,ts,mq2,mq4,mq7,temp,hum,press,batt,enc_l,enc_r"
    ).split(",")
    if f.strip()
]
# Exact field mapping for PI,SENS,... packets emitted by Operator_ESP_NOW_Control_LoRa_RX_CONFIGURED
# Observed example: PI,SENS,144,290700,479,351,275,30.40,67.70,9.1250,20.41,0
PI_SENS_FIELDS = [
    f.strip()
    for f in os.environ.get(
        "PI_SENS_FIELDS",
        "tag,subtype,seq,ts_ms,mq2,mq4,mq7,temp,hum,aux1,aux2,alert"
    ).split(",")
    if f.strip()
]
PI_PRED_FIELDS = [
    f.strip()
    for f in os.environ.get(
        "PI_PRED_FIELDS",
        "tag,subtype,seq,ch4_30,ch4_60,ch4_120,co_30,co_60,co_120,alert,hrr"
    ).split(",")
    if f.strip()
]
PI_DATA_FIELDS = [
    f.strip()
    for f in os.environ.get(
        "PI_DATA_FIELDS",
        "tag,subtype,seq,mq2,mq4,mq7,temp,hum,press,batt,ch4_30,ch4_60,ch4_120,co_30,co_60,co_120,alert,hrr"
    ).split(",")
    if f.strip()
]
LORA_MISSING_TOKENS = {"", "na", "n/a", "null", "none", "nan", "-"}
LORA_EXPECTED_INTERVAL_S = float(os.environ.get("LORA_EXPECTED_INTERVAL_S", 5.0))

# Freshness / Failover Timeouts (seconds)
TELEMETRY_DELAYED_TIMEOUT_S = float(os.environ.get("TELEMETRY_DELAYED_TIMEOUT_S", 12.0))
TELEMETRY_STALE_TIMEOUT_S = float(os.environ.get("TELEMETRY_STALE_TIMEOUT_S", 20.0))
LORA_DISCONNECT_TIMEOUT_S = float(os.environ.get("LORA_DISCONNECT_TIMEOUT_S", 25.0))
LORA_MAX_PACKET_AGE_S = float(os.environ.get("LORA_MAX_PACKET_AGE_S", 120.0))

# ============================================================
# ROVER WI-FI VIDEO STREAMING & FAILOVER SETTINGS
# ============================================================
# CAMERA_SOURCE_MODE:
#   "REMOTE_HTTP" -> Control-room PC pulls MJPEG stream from Raspberry Pi over Wi-Fi/LAN
#   "LOCAL"       -> Direct webcam/Picamera2 capture (local dev/testing)
CAMERA_SOURCE_MODE = os.environ.get("CAMERA_SOURCE_MODE", "REMOTE_HTTP").upper()
if CAMERA_SOURCE_MODE not in ("REMOTE_HTTP", "LOCAL"):
    CAMERA_SOURCE_MODE = "REMOTE_HTTP"

ROVER_VIDEO_URL = os.environ.get("ROVER_VIDEO_URL", "").strip()
ROVER_VIDEO_HOST = os.environ.get("ROVER_VIDEO_HOST", "").strip()
ROVER_VIDEO_PORT = int(os.environ.get("ROVER_VIDEO_PORT", 8080))
ROVER_VIDEO_PATH = os.environ.get("ROVER_VIDEO_PATH", "/video_feed")

VIDEO_CONNECT_TIMEOUT_S = float(os.environ.get("VIDEO_CONNECT_TIMEOUT_S", 4.0))
VIDEO_READ_TIMEOUT_S = float(os.environ.get("VIDEO_READ_TIMEOUT_S", 5.0))
VIDEO_RECONNECT_INTERVAL_S = float(os.environ.get("VIDEO_RECONNECT_INTERVAL_S", 3.0))
VIDEO_STALE_FRAME_TIMEOUT_S = float(os.environ.get("VIDEO_STALE_FRAME_TIMEOUT_S", 6.0))
VIDEO_WIDTH = int(os.environ.get("VIDEO_WIDTH", 640))
VIDEO_HEIGHT = int(os.environ.get("VIDEO_HEIGHT", 480))
VIDEO_FPS = int(os.environ.get("VIDEO_FPS", 15))
VIDEO_JPEG_QUALITY = int(os.environ.get("VIDEO_JPEG_QUALITY", 70))

# Failover Hysteresis & Heartbeat
NETWORK_RECOVERY_HYSTERESIS = int(os.environ.get("NETWORK_RECOVERY_HYSTERESIS", 2))
NETWORK_DROP_HYSTERESIS = int(os.environ.get("NETWORK_DROP_HYSTERESIS", 1))
HEARTBEAT_INTERVAL_S = float(os.environ.get("HEARTBEAT_INTERVAL_S", 3.0))
HEARTBEAT_TIMEOUT_S = float(os.environ.get("HEARTBEAT_TIMEOUT_S", 2.0))


def get_rover_video_url() -> str:
    """Returns the configured Raspberry Pi MJPEG video endpoint, or empty string if unconfigured."""
    if ROVER_VIDEO_URL:
        return ROVER_VIDEO_URL
    if ROVER_VIDEO_HOST:
        path = ROVER_VIDEO_PATH if ROVER_VIDEO_PATH.startswith("/") else f"/{ROVER_VIDEO_PATH}"
        return f"http://{ROVER_VIDEO_HOST}:{ROVER_VIDEO_PORT}{path}"
    return ""

# Gas Sensor Electrical Constants (for voltage/resistance conversion)
RL_MQ2 = 1.0   # 1.0 kOhm
RL_MQ4 = 4.7   # 4.7 kOhm
RL_MQ7 = 10.0  # 10.0 kOhm

CLEAN_AIR_RATIO_MQ2 = 9.83
CLEAN_AIR_RATIO_MQ4 = 4.40
CLEAN_AIR_RATIO_MQ7 = 27.00

MQ2_CURVE_A = 613.9
MQ2_CURVE_B = -2.074

MQ4_CURVE_A = 1012.7
MQ4_CURVE_B = -2.784

MQ7_CURVE_A = 99.04
MQ7_CURVE_B = -1.518

VCC = 5.0
