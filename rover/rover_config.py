"""
Robo Rover — Raspberry Pi 5 Rover Video Service Configuration
All endpoints and quality settings are environment-configurable.
"""

import os

CONTROL_ROOM_HOST = os.environ.get("CONTROL_ROOM_HOST", "192.168.4.1")
CONTROL_ROOM_PORT = int(os.environ.get("CONTROL_ROOM_PORT", 5000))

VIDEO_BIND_HOST = os.environ.get("ROVER_VIDEO_BIND_HOST", "0.0.0.0")
VIDEO_BIND_PORT = int(os.environ.get("ROVER_VIDEO_BIND_PORT", 8080))
ROVER_ADVERTISED_HOST = os.environ.get("ROVER_ADVERTISED_HOST", "").strip()

VIDEO_WIDTH = int(os.environ.get("VIDEO_WIDTH", 640))
VIDEO_HEIGHT = int(os.environ.get("VIDEO_HEIGHT", 480))
VIDEO_FPS = int(os.environ.get("VIDEO_FPS", 15))
VIDEO_JPEG_QUALITY = int(os.environ.get("VIDEO_JPEG_QUALITY", 70))

HEARTBEAT_INTERVAL_S = float(os.environ.get("HEARTBEAT_INTERVAL_S", 3.0))
HEARTBEAT_TIMEOUT_S = float(os.environ.get("HEARTBEAT_TIMEOUT_S", 2.0))
HEARTBEAT_RECOVERY_HYSTERESIS = int(os.environ.get("NETWORK_RECOVERY_HYSTERESIS", 2))

# Rover Arduino Mega & ESP32-LoRa Transmitter Serial Settings
ROVER_ARDUINO_PORT = os.environ.get("ARDUINO_PORT", "/dev/ttyACM0")
ROVER_ARDUINO_BAUD = int(os.environ.get("ARDUINO_BAUD", 9600))
ROVER_ESP32_PORT = os.environ.get("ROVER_ESP32_PORT", "/dev/ttyUSB0")
ROVER_ESP32_BAUD = int(os.environ.get("ROVER_ESP32_BAUD", 115200))
ROVER_PACKET_FORMAT = os.environ.get("ROVER_PACKET_FORMAT", "PI_DATA").upper()  # "PI_DATA" (<=150B), "JSON", or "CSV"
ROVER_TX_INTERVAL_S = float(os.environ.get("ROVER_TX_INTERVAL_S", 5.0))
