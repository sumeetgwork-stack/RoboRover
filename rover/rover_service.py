"""
Robo Rover — Unified Raspberry Pi 5 Onboard Service
Auto-started on power-on via systemd:
  1. Reads live sensor lines from Arduino Mega (USB serial /dev/ttyACM0)
  2. Runs the 7-model ML prediction engine (+30s/+60s/+120s CH4 & CO, fire source, HRR)
  3. Builds a compact packet (<200 bytes) with BOTH live data and predicted values
  4. Sends the final packet over serial/USB to the Rover ESP32 -> E220-400T30D LoRa
  5. Concurrently runs Wi-Fi heartbeat monitor + MJPEG video sender (:8080/video_feed)
"""

from http.server import HTTPServer
import json
import logging
import os
import sys
import threading
import time
from typing import Any, Dict, Optional
import serial
import serial.tools.list_ports as list_ports

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import config
from hardware.arduino_serial import ArduinoSerialService
from ml.engine import IntegratedRescueEngine
from rover import rover_config
from rover.network_monitor import RoverNetworkMonitor
from rover.video_sender import RoverCameraStreamer, ThreadingHTTPServer, create_handler

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("roborover.rover_service")


def build_final_lora_packet(
    seq: int,
    readings: Dict[str, Any],
    ml_res: Dict[str, Any],
    pkt_format: str = rover_config.ROVER_PACKET_FORMAT,
) -> str:
    """
    Formats a compact (<200 bytes) telemetry packet containing both live sensor values
    and ML predictions for transmission over E220-400T30D LoRa.
    """
    forecasts = ml_res.get("forecasts", {})
    ch4_f = forecasts.get("methane", {})
    co_f = forecasts.get("co", {})
    hazard = ml_res.get("hazard_assessment", {})
    fire = ml_res.get("fire_diagnosis", {})

    if pkt_format in ("CSV", "PI_DATA"):
        def fmt(v: Any) -> str:
            return "" if v is None else str(v)

        if pkt_format == "PI_DATA":
            # Matches Rover_ESP_NOW_RX_LoRa_TX_CONFIGURED.ino (starts with "PI,", <= 150 bytes)
            fields = [
                "PI",
                "DATA",
                str(seq),
                fmt(readings.get("mq2_raw")),
                fmt(readings.get("mq4_raw")),
                fmt(readings.get("mq7_raw")),
                fmt(round(float(readings["temp_c"]), 1) if readings.get("temp_c") is not None else None),
                fmt(round(float(readings["humidity_pct"]), 1) if readings.get("humidity_pct") is not None else None),
                fmt(round(float(readings["pressure_hpa"]), 1) if readings.get("pressure_hpa") is not None else None),
                fmt(round(float(readings["battery_v"]), 2) if readings.get("battery_v") is not None else None),
                fmt(round(float(ch4_f["30s"]), 3) if ch4_f.get("30s") is not None else None),
                fmt(round(float(ch4_f["60s"]), 3) if ch4_f.get("60s") is not None else None),
                fmt(round(float(ch4_f["120s"]), 3) if ch4_f.get("120s") is not None else None),
                fmt(round(float(co_f["30s"]), 1) if co_f.get("30s") is not None else None),
                fmt(round(float(co_f["60s"]), 1) if co_f.get("60s") is not None else None),
                fmt(round(float(co_f["120s"]), 1) if co_f.get("120s") is not None else None),
                fmt(hazard.get("alert_level", 0)),
                fmt(round(float(fire["hrr_kw"]), 1) if fire.get("hrr_kw") is not None else 0.0),
            ]
        else:
            fields = [
                str(seq),
                str(int(time.time())),
                fmt(readings.get("mq2_raw")),
                fmt(readings.get("mq4_raw")),
                fmt(readings.get("mq7_raw")),
                fmt(readings.get("temp_c")),
                fmt(readings.get("humidity_pct")),
                fmt(readings.get("pressure_hpa")),
                fmt(readings.get("battery_v")),
                fmt(ch4_f.get("30s")),
                fmt(ch4_f.get("60s")),
                fmt(ch4_f.get("120s")),
                fmt(co_f.get("30s")),
                fmt(co_f.get("60s")),
                fmt(co_f.get("120s")),
                fmt(hazard.get("alert_level", 0)),
                fmt(fire.get("hrr_kw", 0.0)),
            ]
        body = ",".join(fields)
        chk = 0
        for b in body.encode("utf-8"):
            chk ^= b
        return f"{body}*{chk:02X}"

    # Compact JSON (auto-parsed by control-room PacketParser with checksum verification)
    payload: Dict[str, Any] = {
        "seq": seq,
        "ts": int(time.time()),
    }
    if readings.get("mq2_raw") is not None: payload["mq2"] = readings["mq2_raw"]
    if readings.get("mq4_raw") is not None: payload["mq4"] = readings["mq4_raw"]
    if readings.get("mq7_raw") is not None: payload["mq7"] = readings["mq7_raw"]
    if readings.get("temp_c") is not None: payload["temp"] = round(float(readings["temp_c"]), 1)
    if readings.get("humidity_pct") is not None: payload["hum"] = round(float(readings["humidity_pct"]), 1)
    if readings.get("pressure_hpa") is not None: payload["press"] = round(float(readings["pressure_hpa"]), 1)
    if readings.get("battery_v") is not None: payload["batt"] = round(float(readings["battery_v"]), 2)

    if ch4_f.get("30s") is not None: payload["ch4_30"] = round(float(ch4_f["30s"]), 3)
    if ch4_f.get("60s") is not None: payload["ch4_60"] = round(float(ch4_f["60s"]), 3)
    if ch4_f.get("120s") is not None: payload["ch4_120"] = round(float(ch4_f["120s"]), 3)
    if co_f.get("30s") is not None: payload["co_30"] = round(float(co_f["30s"]), 1)
    if co_f.get("60s") is not None: payload["co_60"] = round(float(co_f["60s"]), 1)
    if co_f.get("120s") is not None: payload["co_120"] = round(float(co_f["120s"]), 1)

    payload["alert"] = int(hazard.get("alert_level", 0))
    if fire.get("hrr_kw") is not None:
        payload["hrr"] = round(float(fire["hrr_kw"]), 1)

    body_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    payload["chk"] = sum(body_bytes) % 256
    return json.dumps(payload, separators=(",", ":"))


class RoverTelemetryBridge:
    """Reads Arduino Mega -> runs ML engine -> transmits final packet to Rover ESP32."""

    def __init__(self):
        self.arduino_parser = ArduinoSerialService(
            port=rover_config.ROVER_ARDUINO_PORT,
            baud=rover_config.ROVER_ARDUINO_BAUD,
        )
        self.ml_engine = IntegratedRescueEngine()
        self.seq = 0
        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._esp32_ser: Optional[serial.Serial] = None

    def _find_arduino_port(self) -> Optional[str]:
        ports = list(list_ports.comports())
        for p in ports:
            if p.device == rover_config.ROVER_ARDUINO_PORT and p.device != rover_config.ROVER_ESP32_PORT:
                return p.device
        for p in ports:
            if p.device == rover_config.ROVER_ESP32_PORT:
                continue
            desc = (p.description or "").lower()
            hwid = (p.hwid or "").lower()
            if "arduino" in desc or "mega" in desc or "2341:" in hwid or "ttyACM" in p.device:
                return p.device
        return None

    def _find_esp32_port(self, arduino_port: Optional[str]) -> Optional[str]:
        ports = list(list_ports.comports())
        for p in ports:
            if p.device == rover_config.ROVER_ESP32_PORT and p.device != arduino_port:
                return p.device
        for p in ports:
            if p.device == arduino_port:
                continue
            desc = (p.description or "").lower()
            if "cp210" in desc or "ch340" in desc or "uart" in desc or "ttyUSB" in p.device:
                return p.device
        return None

    def _send_to_esp32(
        self,
        line: str,
        arduino_port: Optional[str],
        arduino_ser: Optional[serial.Serial] = None,
    ) -> None:
        if self._esp32_ser is None or not self._esp32_ser.is_open:
            esp_port = self._find_esp32_port(arduino_port)
            if esp_port:
                try:
                    self._esp32_ser = serial.Serial(esp_port, rover_config.ROVER_ESP32_BAUD, timeout=1.0)
                    time.sleep(0.5)
                    logger.info("[RoverBridge] Connected to Rover ESP32 on %s @ %d baud", esp_port, rover_config.ROVER_ESP32_BAUD)
                except Exception as exc:
                    logger.warning("[RoverBridge] Failed opening ESP32 port %s: %s", esp_port, exc)
                    self._esp32_ser = None
            elif arduino_ser is not None and arduino_ser.is_open:
                # Fallback: forward PI,... line via Arduino Mega Serial -> Serial1 -> Rover ESP32 ToMega
                try:
                    arduino_ser.write((line + "\n").encode("utf-8"))
                    arduino_ser.flush()
                    return
                except Exception as exc:
                    logger.warning("[RoverBridge] Arduino Mega passthrough write error: %s", exc)
                    return
            else:
                logger.warning("[RoverBridge] Neither ESP32 port nor Mega passthrough available.")
                return

        try:
            self._esp32_ser.write((line + "\n").encode("utf-8"))
            self._esp32_ser.flush()
        except Exception as exc:
            logger.warning("[RoverBridge] ESP32 write error (%s); will reconnect.", exc)
            try:
                self._esp32_ser.close()
            except Exception:
                pass
            self._esp32_ser = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="RoverTelemetryBridge", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        if self._esp32_ser and self._esp32_ser.is_open:
            try:
                self._esp32_ser.close()
            except Exception:
                pass

    def _run_loop(self) -> None:
        arduino_ser: Optional[serial.Serial] = None
        last_tx_time = 0.0

        while self._running and not self._stop_event.is_set():
            arduino_port = self._find_arduino_port()
            if not arduino_port:
                logger.warning("[RoverBridge] Arduino Mega not found; retrying in 3s...")
                self._stop_event.wait(3.0)
                continue

            try:
                arduino_ser = serial.Serial(arduino_port, rover_config.ROVER_ARDUINO_BAUD, timeout=2.0)
                time.sleep(2.0)
                arduino_ser.reset_input_buffer()
                logger.info("[RoverBridge] Connected to Arduino Mega on %s", arduino_port)

                while self._running and not self._stop_event.is_set():
                    raw = arduino_ser.readline()
                    if not raw:
                        continue
                    line = raw.decode("utf-8", errors="replace").strip()
                    readings = self.arduino_parser.parse_line(line)
                    if not readings:
                        continue

                    now = time.time()
                    if (now - last_tx_time) < max(0.5, rover_config.ROVER_TX_INTERVAL_S - 0.5):
                        continue

                    ml_res = self.ml_engine.evaluate_cycle(readings, timestamp=now)
                    self.seq = (self.seq + 1) % 65536
                    packet = build_final_lora_packet(self.seq, readings, ml_res)
                    self._send_to_esp32(packet, arduino_port, arduino_ser=arduino_ser)
                    last_tx_time = now
                    logger.info("[RoverBridge] Sent LoRa packet seq=%d (%d bytes)", self.seq, len(packet))

            except Exception as exc:
                logger.warning("[RoverBridge] Arduino serial error (%s); retrying in 4s...", exc)
            finally:
                if arduino_ser and arduino_ser.is_open:
                    try:
                        arduino_ser.close()
                    except Exception:
                        pass
                arduino_ser = None

            self._stop_event.wait(4.0)


def main() -> None:
    monitor = RoverNetworkMonitor()
    streamer = RoverCameraStreamer(monitor)
    bridge = RoverTelemetryBridge()

    monitor.start()
    streamer.start()
    bridge.start()

    server = ThreadingHTTPServer(
        (rover_config.VIDEO_BIND_HOST, rover_config.VIDEO_BIND_PORT),
        create_handler(streamer),
    )
    logger.info(
        "[RoverService] Booted on Raspberry Pi 5 (Video: http://%s:%d/video_feed | Control Room: %s:%d)",
        rover_config.VIDEO_BIND_HOST,
        rover_config.VIDEO_BIND_PORT,
        rover_config.CONTROL_ROOM_HOST,
        rover_config.CONTROL_ROOM_PORT,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        bridge.stop()
        streamer.stop()
        monitor.stop()


if __name__ == "__main__":
    main()
