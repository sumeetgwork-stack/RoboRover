"""
Robo Rover — Control-Room ESP32 Wi-Fi LoRa Receiver
Connects via TCP to the control-room ESP32 DevKit V1 Access Point (192.168.4.1:9000),
reconstructs line-framed packets from partial TCP reads, decodes & validates telemetry,
and updates TelemetryState thread-safely without blocking Flask.
"""

import logging
import socket
import threading
import time
from typing import Callable, Optional
import config
from core.telemetry_state import TelemetryState, state as default_state
from communication.packet_parser import PacketParser
from communication.packet_validator import PacketValidator

logger = logging.getLogger("roborover.esp32_receiver")


class ESP32WiFiReceiver:
    """Persistent TCP telemetry client for the control-room ESP32 LoRa-to-WiFi bridge."""

    def __init__(
        self,
        host: str = config.ESP32_AP_HOST,
        port: int = config.ESP32_TCP_PORT,
        telemetry_state: TelemetryState = default_state,
        parser: Optional[PacketParser] = None,
        validator: Optional[PacketValidator] = None,
        on_valid_packet: Optional[Callable[[], None]] = None,
    ):
        self.host = host
        self.port = port
        self.state = telemetry_state
        self.parser = parser or PacketParser()
        self.validator = validator or PacketValidator()
        self.on_valid_packet = on_valid_packet

        self._sock: Optional[socket.socket] = None
        self._sock_lock = threading.Lock()
        self._rx_buffer = bytearray()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="ESP32WiFiReceiver",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        self._close_socket()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _close_socket(self) -> None:
        with self._sock_lock:
            if self._sock is not None:
                try:
                    self._sock.close()
                except Exception:
                    pass
                self._sock = None
        self.state.update_communication(esp32_socket_connected=False)

    def feed_bytes(self, chunk: bytes, rx_time: Optional[float] = None) -> int:
        """
        Appends raw bytes from TCP socket, handles partial reads across calls,
        and processes every complete terminated line. Returns count of valid packets processed.
        """
        if not chunk:
            return 0

        self._rx_buffer.extend(chunk)
        terminator = config.LORA_PACKET_TERMINATOR.encode("utf-8")
        valid_count = 0

        while True:
            idx = self._rx_buffer.find(terminator)
            if idx == -1:
                if len(self._rx_buffer) > config.ESP32_MAX_LINE_BYTES:
                    dropped = len(self._rx_buffer)
                    self._rx_buffer.clear()
                    self.state.record_packet_received(
                        valid=False,
                        rx_time=rx_time,
                        error=f"LINE_OVERFLOW_DROPPED_{dropped}_BYTES",
                        source="LORA_WIFI",
                    )
                break

            raw_line = bytes(self._rx_buffer[:idx]).decode("utf-8", errors="replace").rstrip("\r")
            del self._rx_buffer[: idx + len(terminator)]
            if self.process_line(raw_line, rx_time=rx_time):
                valid_count += 1

        return valid_count

    def process_line(self, line: str, rx_time: Optional[float] = None) -> bool:
        """Parses, validates, and applies a single complete telemetry line."""
        now = rx_time if rx_time is not None else time.time()
        parsed = self.parser.parse(line)

        if parsed.status == "IGNORED":
            return False

        validation = self.validator.validate(parsed, rx_time=now)
        if not validation.valid:
            logger.warning("[ESP32Receiver] Rejected packet (%s): %r", validation.error, line[:120])
            self.state.record_packet_received(
                valid=False,
                rx_time=now,
                duplicate=validation.duplicate,
                error=validation.error,
                source="LORA_WIFI",
            )
            return False

        # Valid telemetry packet: update only non-None fields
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
            source="LORA_WIFI",
        )
        self.state.update_hardware_status(
            arduino_connected=True,
            arduino_port=f"LoRa Bridge ({self.host}:{self.port})",
        )

        if self.on_valid_packet:
            try:
                self.on_valid_packet()
            except Exception as exc:
                logger.error("[ESP32Receiver] on_valid_packet callback error: %s", exc)

        return True

    def _connect(self) -> bool:
        try:
            sock = socket.create_connection(
                (self.host, self.port),
                timeout=config.ESP32_CONNECT_TIMEOUT,
            )
            sock.settimeout(config.ESP32_READ_TIMEOUT)
            with self._sock_lock:
                self._sock = sock
            self._rx_buffer.clear()
            self.state.update_communication(
                esp32_socket_connected=True,
                esp32_endpoint=f"{self.host}:{self.port}",
            )
            logger.info("[ESP32Receiver] Connected to ESP32 LoRa bridge at %s:%s", self.host, self.port)
            return True
        except OSError as exc:
            self.state.update_communication(
                esp32_socket_connected=False,
                last_error=f"ESP32_CONNECT_ERROR: {exc}",
            )
            return False

    def _run_loop(self) -> None:
        backoff = config.ESP32_RECONNECT_INITIAL_S
        while self._running and not self._stop_event.is_set():
            if self.state.mode != "HARDWARE" or config.TELEMETRY_SOURCE != "LORA_WIFI":
                self._close_socket()
                self._stop_event.wait(1.0)
                continue

            if not self._connect():
                self._stop_event.wait(backoff)
                backoff = min(config.ESP32_RECONNECT_MAX_S, backoff * 2.0)
                continue

            backoff = config.ESP32_RECONNECT_INITIAL_S
            try:
                while (
                    self._running
                    and not self._stop_event.is_set()
                    and self.state.mode == "HARDWARE"
                    and config.TELEMETRY_SOURCE == "LORA_WIFI"
                ):
                    with self._sock_lock:
                        sock = self._sock
                    if sock is None:
                        break
                    try:
                        chunk = sock.recv(1024)
                    except socket.timeout:
                        # Timeout is normal during quiet intervals; stay connected unless closed
                        continue

                    if not chunk:
                        logger.warning("[ESP32Receiver] ESP32 bridge closed connection.")
                        break

                    self.feed_bytes(chunk)
            except OSError as exc:
                logger.warning("[ESP32Receiver] TCP read error (%s). Reconnecting...", exc)
                self.state.update_communication(last_error=f"ESP32_READ_ERROR: {exc}")
            finally:
                self._close_socket()

            self._stop_event.wait(backoff)
