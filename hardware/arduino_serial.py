"""
Robo Rover — Arduino Mega USB Serial Communication Service
Replaces ADS1115 ADC driver with USB serial acquisition from Arduino Mega.
Runs every 5 seconds, converts raw ADC voltages to calibrated gas metrics,
and enforces that unwired sensors remain None (rendered as N/A), eliminating random simulation in hardware mode.
"""

import re
import json
import time
import serial
import serial.tools.list_ports as list_ports
from threading import Thread
from typing import Dict, Any, Optional, Tuple
import config
from core.telemetry_state import state
from communication.gas_calibration import load_r0_calibration, raw_to_physical_gas


class ArduinoSerialService:
    def __init__(self, port: Optional[str] = None, baud: int = config.ARDUINO_BAUD):
        self.configured_port = port or config.ARDUINO_PORT
        self.baud = baud
        self.ser: Optional[serial.Serial] = None
        self.running = False
        self.thread: Optional[Thread] = None

        # Calibration R0 resistances (kOhms)
        self.r0_mq2 = 0.82
        self.r0_mq4 = 4.55
        self.r0_mq7 = 4.25
        self._load_calibration()

        # Regex patterns for line parsing
        # Matches: MQ-2: 810 | MQ-4: 316 | MQ-7: 672
        self.legacy_pattern = re.compile(r'MQ-2:\s*(\d+)\s*\|\s*MQ-4:\s*(\d+)\s*\|\s*MQ-7:\s*(\d+)', re.IGNORECASE)

    def _load_calibration(self):
        """Loads R0 calibration from file if available."""
        self.r0_mq2, self.r0_mq4, self.r0_mq7 = load_r0_calibration()

    def find_arduino_port(self) -> Optional[str]:
        """Auto-detects the Arduino Mega port across Windows and Linux."""
        ports = list(list_ports.comports())
        # First priority: explicitly configured port if present
        for p in ports:
            if p.device == self.configured_port:
                return p.device

        # Second priority: look for Arduino / CH340 / USB Serial VID/PID
        for p in ports:
            desc = (p.description or "").lower()
            hwid = (p.hwid or "").lower()
            if "arduino" in desc or "ch340" in desc or "mega" in desc or "2341:0042" in hwid or "2341:0010" in hwid:
                return p.device

        # Third priority: return first available COM/ttyACM port
        for p in ports:
            if p.device.startswith("COM") or "ttyACM" in p.device or "ttyUSB" in p.device:
                return p.device

        return None

    def raw_to_physical_gas(self, raw_mq2: int, raw_mq4: int, raw_mq7: int) -> Dict[str, float]:
        """
        Converts 10-bit raw ADC readings (0-1023) to physical gas concentrations:
        - Methane: % vol (0.0% to 5.0%)
        - Carbon Monoxide: ppm (0 to 1000 ppm)
        - Smoke: obscuration index (0.0 to 1.0)
        """
        return raw_to_physical_gas(
            raw_mq2, raw_mq4, raw_mq7,
            self.r0_mq2, self.r0_mq4, self.r0_mq7,
        )

    def parse_line(self, line: str) -> Optional[Dict[str, Any]]:
        """Parses an incoming serial string into structured sensor readings."""
        line = line.strip()
        if not line:
            return None

        # 1. Try JSON
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
                raw_mq2 = data.get("mq2")
                raw_mq4 = data.get("mq4")
                raw_mq7 = data.get("mq7")

                readings = {
                    "mq2_raw": raw_mq2,
                    "mq4_raw": raw_mq4,
                    "mq7_raw": raw_mq7,
                    "temp_c": data.get("temp"),
                    "humidity_pct": data.get("hum"),
                    "pressure_hpa": data.get("press"),
                    "battery_v": data.get("batt", 12.0)
                }

                if raw_mq2 is not None and raw_mq4 is not None and raw_mq7 is not None:
                    phys = self.raw_to_physical_gas(int(raw_mq2), int(raw_mq4), int(raw_mq7))
                    readings.update(phys)

                return readings
            except Exception:
                pass

        # 2. Try Regex pattern (MQ-2: ... | MQ-4: ... | MQ-7: ...)
        match = self.legacy_pattern.search(line)
        if match:
            raw_mq2 = int(match.group(1))
            raw_mq4 = int(match.group(2))
            raw_mq7 = int(match.group(3))

            phys = self.raw_to_physical_gas(raw_mq2, raw_mq4, raw_mq7)

            readings = {
                "mq2_raw": raw_mq2,
                "mq4_raw": raw_mq4,
                "mq7_raw": raw_mq7,
                "ch4_pct": phys["ch4_pct"],
                "co_ppm": phys["co_ppm"],
                "smoke_obs": phys["smoke_obs"],
                # In hardware mode, if temp/hum/pressure/ultrasonics are not in serial line, keep None!
                "temp_c": None,
                "humidity_pct": None,
                "pressure_hpa": None,
                "battery_v": 12.0
            }

            # Check for optional tags in the same line: TEMP: 28.5 | HUM: 65
            temp_m = re.search(r'TEMP:\s*([\d\.]+)', line, re.IGNORECASE)
            hum_m = re.search(r'HUM:\s*([\d\.]+)', line, re.IGNORECASE)
            press_m = re.search(r'PRESS:\s*([\d\.]+)', line, re.IGNORECASE)
            batt_m = re.search(r'BATT:\s*([\d\.]+)', line, re.IGNORECASE)

            if temp_m: readings["temp_c"] = float(temp_m.group(1))
            if hum_m: readings["humidity_pct"] = float(hum_m.group(1))
            if press_m: readings["pressure_hpa"] = float(press_m.group(1))
            if batt_m: readings["battery_v"] = float(batt_m.group(1))

            return readings

        return None

    def start(self):
        """Starts the background serial communication thread."""
        if not self.running:
            self.running = True
            self.thread = Thread(target=self._run_loop, daemon=True)
            self.thread.start()

    def stop(self):
        self.running = False
        if self.ser and self.ser.is_open:
            try:
                self.ser.close()
            except Exception:
                pass

    def _run_loop(self):
        """Continuously manages serial connection and reads 5-second data."""
        while self.running:
            # Only read hardware if in HARDWARE mode
            if state.mode != "HARDWARE":
                state.update_hardware_status(arduino_connected=False)
                time.sleep(1.0)
                continue

            target_port = self.find_arduino_port()
            if not target_port:
                state.update_hardware_status(arduino_connected=False, arduino_port="Not Found")
                time.sleep(3.0)
                continue

            try:
                print(f"[ArduinoSerial] Connecting to Arduino Mega on {target_port} @ {self.baud} baud...")
                self.ser = serial.Serial(target_port, self.baud, timeout=2.0)
                time.sleep(2.0)  # Arduino auto-reset settling time
                self.ser.reset_input_buffer()
                state.update_hardware_status(arduino_connected=True, arduino_port=target_port)
                print(f"[ArduinoSerial] ✓ Connected to Arduino Mega on {target_port}!")

                last_cycle_time = time.time()
                while self.running and state.mode == "HARDWARE":
                    raw_bytes = self.ser.readline()
                    if not raw_bytes:
                        continue

                    line = raw_bytes.decode('utf-8', errors='replace').strip()
                    readings = self.parse_line(line)

                    if readings:
                        now = time.time()
                        # Update state
                        state.update_sensors(readings)
                        state.record_packet_received(valid=True, rx_time=now, source="ARDUINO_SERIAL")
                        state.update_hardware_status(arduino_connected=True)
                        last_cycle_time = now

            except Exception as e:
                print(f"[ArduinoSerial] Serial error on {target_port}: {e}. Retrying in 4s...")
                state.update_hardware_status(arduino_connected=False)
            finally:
                if self.ser and self.ser.is_open:
                    try:
                        self.ser.close()
                    except Exception:
                        pass
                self.ser = None

            time.sleep(4.0)
