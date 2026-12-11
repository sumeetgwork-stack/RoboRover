"""
Robo Rover — Operator ESP32 USB Serial Receiver
Connects to the Operator ESP32 (Operator_ESP_NOW_Control_LoRa_RX_CONFIGURED.ino)
plugged into the Windows control-room PC at 115200 baud.
Filters ESP-NOW joystick log lines, extracts 'PI DATA FROM ROVER: ...' LoRa packets,
validates/parses them, and updates TelemetryState thread-safely.
"""

import logging
import threading
import time
from typing import Callable, Optional
import serial
import serial.tools.list_ports as list_ports
import config
from core.telemetry_state import TelemetryState, state as default_state
from communication.packet_parser import PacketParser
from communication.packet_validator import PacketValidator

logger = logging.getLogger("roborover.operator_serial")


class OperatorSerialReceiver:
    """Reads LoRa-received rover telemetry from Operator ESP32 over USB Serial (115200 baud)."""

    def __init__(
        self,
        port: str = config.OPERATOR_ESP32_PORT,
        baud: int = config.OPERATOR_ESP32_BAUD,
        telemetry_state: TelemetryState = default_state,
        parser: Optional[PacketParser] = None,
        validator: Optional[PacketValidator] = None,
        on_valid_packet: Optional[Callable[[], None]] = None,
    ):
        self.configured_port = port
        self.baud = baud
        self.state = telemetry_state
        self.parser = parser or PacketParser()
        self.validator = validator or PacketValidator()
        self.on_valid_packet = on_valid_packet

        self._ser: Optional[serial.Serial] = None
        self._rx_buffer = bytearray()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def find_operator_port(self) -> Optional[str]:
        ports = list(list_ports.comports())
        if self.configured_port and self.configured_port.upper() != "AUTO":
            for p in ports:
                if p.device == self.configured_port:
                    return p.device
            return None

        # Auto-detect ESP32 USB-UART bridges (CP210x, CH340, CH9102, FTDI, USB JTAG)
        for p in ports:
            desc = (p.description or "").lower()
            hwid = (p.hwid or "").upper()
            if (
                "cp210" in desc
                or "ch340" in desc
                or "ch910" in desc
                or "silicon labs" in desc
                or "usb serial" in desc
                or "uart" in desc
                or "10C4:EA60" in hwid
                or "1A86:7523" in hwid
                or "303A:" in hwid
            ):
                return p.device

        for p in ports:
            if p.device.startswith("COM") or "ttyUSB" in p.device or "ttyACM" in p.device:
                return p.device
        return None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="OperatorSerialReceiver",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        self._close_serial()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _close_serial(self) -> None:
        if self._ser is not None:
            try:
                if self._ser.is_open:
                    self._ser.close()
            except Exception:
                pass
            self._ser = None
        self.state.update_communication(esp32_socket_connected=False)

    def feed_bytes(self, chunk: bytes, rx_time: Optional[float] = None) -> int:
        """Reconstructs partial serial reads across chunks and processes complete lines."""
        if not chunk:
            return 0
        self._rx_buffer.extend(chunk)
        valid_count = 0
        while True:
            idx = self._rx_buffer.find(b"\n")
            if idx == -1:
                if len(self._rx_buffer) > config.ESP32_MAX_LINE_BYTES:
                    self._rx_buffer.clear()
                break
            raw_line = bytes(self._rx_buffer[:idx]).decode("utf-8", errors="replace").rstrip("\r")
            del self._rx_buffer[: idx + 1]
            if self.process_line(raw_line, rx_time=rx_time):
                valid_count += 1
        return valid_count

    def process_line(self, line: str, rx_time: Optional[float] = None) -> bool:
        now = rx_time if rx_time is not None else time.time()
        parsed = self.parser.parse(line)

        if parsed.status == "IGNORED":
            return False

        # Accept PI,PRED forecast-only packets without requiring gas sensor fields
        if parsed.packet_format == "pi_pred" and parsed.status == "VALID" and parsed.forecasts:
            merged_forecasts = {
                "methane": dict(self.state.forecasts.get("methane", {})),
                "co": dict(self.state.forecasts.get("co", {})),
            }
            for gas_key in ("methane", "co"):
                if gas_key in parsed.forecasts:
                    merged_forecasts[gas_key].update(parsed.forecasts[gas_key])
            self.state.update_forecasts(merged_forecasts)
            if parsed.hazard and "hrr_kw" in parsed.hazard:
                fire_diag = dict(self.state.hazard_assessment.get("fire_diagnosis", {}))
                fire_diag["hrr_kw"] = parsed.hazard["hrr_kw"]
                self.state.update_hazard({"fire_diagnosis": fire_diag})
            self.state.record_packet_received(
                valid=True,
                rx_time=now,
                sender_ts=parsed.sender_timestamp,
                seq_num=parsed.seq_num,
                source="OPERATOR_SERIAL",
            )
            return True

        validation = self.validator.validate(parsed, rx_time=now)
        if not validation.valid:
            logger.warning("[OperatorSerial] Rejected packet (%s): %r", validation.error, line[:120])
            self.state.record_packet_received(
                valid=False,
                rx_time=now,
                duplicate=validation.duplicate,
                error=validation.error,
                source="OPERATOR_SERIAL",
            )
            return False

        self.state.update_sensors_partial(parsed.sensors, rx_time=now)
        if parsed.encoder:
            self.state.update_encoder(**parsed.encoder)
        if parsed.ultrasonic:
            self.state.update_ultrasonic(**parsed.ultrasonic)
        if parsed.forecasts:
            merged_forecasts = {
                "methane": dict(self.state.forecasts.get("methane", {})),
                "co": dict(self.state.forecasts.get("co", {})),
            }
            for gas_key in ("methane", "co"):
                if gas_key in parsed.forecasts:
                    merged_forecasts[gas_key].update(parsed.forecasts[gas_key])
            self.state.update_forecasts(merged_forecasts)
        if parsed.hazard:
            fire_diag = dict(self.state.hazard_assessment.get("fire_diagnosis", {}))
            if "fire_source" in parsed.hazard:
                fire_diag["source"] = parsed.hazard["fire_source"]
            if "hrr_kw" in parsed.hazard:
                fire_diag["hrr_kw"] = parsed.hazard["hrr_kw"]
            self.state.update_hazard({"fire_diagnosis": fire_diag})

        self.state.record_packet_received(
            valid=True,
            rx_time=now,
            sender_ts=parsed.sender_timestamp,
            seq_num=parsed.seq_num,
            lost_delta=validation.lost_delta,
            source="OPERATOR_SERIAL",
        )
        self.state.update_hardware_status(
            arduino_connected=True,
            arduino_port=f"Operator ESP32 ({self.configured_port})",
        )

        if self.on_valid_packet:
            try:
                self.on_valid_packet()
            except Exception as exc:
                logger.error("[OperatorSerial] on_valid_packet callback error: %s", exc)
        return True

    def _run_loop(self) -> None:
        while self._running and not self._stop_event.is_set():
            if self.state.mode != "HARDWARE" or config.TELEMETRY_SOURCE != "OPERATOR_SERIAL":
                self._close_serial()
                self._stop_event.wait(1.0)
                continue

            port = self.find_operator_port()
            if not port:
                self.state.update_communication(
                    esp32_socket_connected=False,
                    esp32_endpoint="USB Not Found",
                )
                self._stop_event.wait(3.0)
                continue

            try:
                logger.info("[OperatorSerial] Connecting to Operator ESP32 on %s @ %d baud...", port, self.baud)
                self._ser = serial.Serial(port, self.baud, timeout=1.0)
                time.sleep(0.5)
                self._ser.reset_input_buffer()
                self._rx_buffer.clear()
                self.state.update_communication(
                    esp32_socket_connected=True,
                    esp32_endpoint=f"{port} @ {self.baud}",
                )
                self.state.update_hardware_status(arduino_port=f"Operator ESP32 ({port})")
                logger.info("[OperatorSerial] Connected to Operator ESP32 on %s!", port)

                while (
                    self._running
                    and not self._stop_event.is_set()
                    and self.state.mode == "HARDWARE"
                    and config.TELEMETRY_SOURCE == "OPERATOR_SERIAL"
                ):
                    waiting = self._ser.in_waiting
                    chunk = self._ser.read(waiting if waiting > 0 else 1)
                    if chunk:
                        self.feed_bytes(chunk)

            except Exception as exc:
                logger.warning("[OperatorSerial] Serial error on %s (%s). Retrying in 3s...", port, exc)
                self.state.update_communication(
                    esp32_socket_connected=False,
                    last_error=f"OPERATOR_SERIAL_ERROR: {exc}",
                )
            finally:
                self._close_serial()

            self._stop_event.wait(3.0)
