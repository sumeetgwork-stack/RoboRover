"""
Robo Rover — YDLIDAR X2 Hardware Service
Cross-platform serial driver for YDLIDAR X2 / X2L laser scanner.
Auto-detects Silicon Labs CP210x USB bridge across Windows COM ports and Linux /dev/ttyUSB*.
Pushes real scan data to TelemetryState without fake data in hardware mode.
"""

import sys
import time
import struct
import serial
import serial.tools.list_ports as list_ports
from threading import Thread, Lock
from typing import Dict, List, Optional
import config
from core.telemetry_state import state


class YDLidarService:
    HEADER = b'\xAA\x55'
    BAUD_RATE = config.YDLIDAR_BAUD

    def __init__(self, port: Optional[str] = None):
        self.configured_port = port or config.YDLIDAR_PORT
        self.ser: Optional[serial.Serial] = None
        self.running = False
        self.thread: Optional[Thread] = None

    def find_lidar_port(self) -> Optional[str]:
        """Auto-detects YDLidar X2 Silicon Labs CP210x USB bridge."""
        ports = list(list_ports.comports())
        # First priority: check for Silicon Labs CP210x VID 10C4 PID EA60
        for p in ports:
            desc = (p.description or "").lower()
            hwid = (p.hwid or "").upper()
            if "10C4:EA60" in hwid or "cp210" in desc or "silicon labs" in desc:
                return p.device

        # Second priority: configured port
        for p in ports:
            if p.device == self.configured_port:
                return p.device

        # Third priority: Linux /dev/ttyUSB0
        if not sys.platform.startswith("win"):
            for p in ports:
                if "ttyUSB" in p.device:
                    return p.device

        return None

    def connect(self, port_name: str) -> bool:
        """Opens serial port and verifies data stream."""
        try:
            self.ser = serial.Serial(
                port=port_name,
                baudrate=self.BAUD_RATE,
                timeout=1.0,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE
            )
            time.sleep(0.5)
            self.ser.reset_input_buffer()
            test_data = self.ser.read(20)
            if len(test_data) > 0:
                print(f"[YDLidarService] ✓ Receiving data from {port_name} ({len(test_data)} bytes)")
                return True
            else:
                self.disconnect()
                return False
        except Exception as e:
            self.disconnect()
            return False

    def disconnect(self):
        if self.ser and self.ser.is_open:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None

    def _parse_packet(self) -> Optional[List[tuple]]:
        """Parses one raw scan packet from the YDLidar X2 binary stream."""
        if not self.ser or not self.ser.is_open:
            return None

        # Sync to header 0xAA 0x55
        sync = b''
        attempts = 0
        while attempts < 2000:
            b = self.ser.read(1)
            if not b:
                return None
            sync += b
            if len(sync) >= 2 and sync[-2:] == self.HEADER:
                break
            if len(sync) > 2:
                sync = sync[-2:]
            attempts += 1

        if attempts >= 2000:
            return None

        # Read packet header (8 bytes)
        hdr = self.ser.read(8)
        if len(hdr) < 8:
            return None

        lsn = hdr[1]
        if lsn <= 0 or lsn > 40:
            return None

        fsa = struct.unpack('<H', hdr[2:4])[0]
        lsa = struct.unpack('<H', hdr[4:6])[0]

        # Read distance samples (lsn * 2 bytes)
        dist_data = self.ser.read(lsn * 2)
        if len(dist_data) < lsn * 2:
            return None

        start_angle = (fsa >> 1) / 64.0
        end_angle = (lsa >> 1) / 64.0

        if lsn > 1:
            diff = end_angle - start_angle
            if diff < 0: diff += 360.0
            angle_step = diff / (lsn - 1)
        else:
            angle_step = 0

        points = []
        for i in range(lsn):
            dist_mm = struct.unpack('<H', dist_data[i*2:i*2+2])[0]
            angle = (start_angle + i * angle_step) % 360.0
            if dist_mm > 0:
                points.append((int(round(angle)), dist_mm))

        return points

    def start(self):
        if not self.running:
            self.running = True
            self.thread = Thread(target=self._run_loop, daemon=True)
            self.thread.start()

    def stop(self):
        self.running = False
        self.disconnect()

    def _run_loop(self):
        """Continuously attempts connection and streams 360-degree point clouds."""
        while self.running:
            port = self.find_lidar_port()
            if not port or not self.connect(port):
                state.update_lidar([], connected=False)
                time.sleep(3.0)
                continue

            print(f"[YDLidarService] Connected and streaming on {port}!")
            state.update_lidar([], connected=True)

            scan_dict = {}
            packets_in_scan = 0

            try:
                while self.running:
                    pts = self._parse_packet()
                    if pts is None:
                        continue

                    for angle, dist in pts:
                        scan_dict[angle] = dist
                    packets_in_scan += 1

                    if len(scan_dict) >= 200 or packets_in_scan >= 60:
                        # Full 360-degree scan assembled
                        points_list = [[a, scan_dict[a]] for a in sorted(scan_dict.keys())]
                        state.update_lidar(points_list, connected=True)
                        scan_dict = {}
                        packets_in_scan = 0

            except Exception as e:
                print(f"[YDLidarService] Scan stream error: {e}")
            finally:
                self.disconnect()
                state.update_lidar([], connected=False)

            time.sleep(3.0)
