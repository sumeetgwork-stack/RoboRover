"""
Robo Rover — Communication State Machine & Failover Monitor
Coordinates automatic switching between:
  - NETWORK        (Wi-Fi video live; LoRa continues independently)
  - LORA_FALLBACK  (Wi-Fi video unavailable; valid LoRa telemetry active)
  - DISCONNECTED   (Neither Wi-Fi video nor fresh LoRa telemetry available)
Applies hysteresis on recovery to prevent rapid oscillation on unstable links.
"""

import logging
import threading
import time
from typing import Optional
import config
from core.telemetry_state import TelemetryState, state as default_state
from communication.video_receiver import VideoReceiver

logger = logging.getLogger("roborover.network_monitor")


class NetworkFailoverMonitor:
    """Monitors link freshness and transitions communication_mode with hysteresis."""

    def __init__(
        self,
        telemetry_state: TelemetryState = default_state,
        video_receiver: Optional[VideoReceiver] = None,
        poll_interval_s: float = 1.0,
    ):
        self.state = telemetry_state
        self.video_receiver = video_receiver
        self.poll_interval_s = poll_interval_s

        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._video_up_streak = 0
        self._video_down_streak = 0
        self._video_confirmed = False
        self._last_mode: Optional[str] = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="NetworkFailoverMonitor",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def evaluate(self, now: Optional[float] = None) -> str:
        """Evaluates current LoRa & Wi-Fi video health and updates TelemetryState."""
        ts = now if now is not None else time.time()
        comm = self.state.get_communication_status()

        # 1. Evaluate LoRa telemetry freshness based on actual packet reception timestamps
        rx_ts = comm.get("last_packet_rx_time")
        if rx_ts is None:
            lora_age = None
            lora_fresh = False
            freshness = "MISSING"
        else:
            lora_age = max(0.0, ts - rx_ts)
            lora_fresh = lora_age <= config.LORA_DISCONNECT_TIMEOUT_S
            if lora_age <= config.TELEMETRY_DELAYED_TIMEOUT_S:
                freshness = "LIVE"
            elif lora_age <= config.TELEMETRY_STALE_TIMEOUT_S:
                freshness = "DELAYED"
            else:
                freshness = "STALE"

        data_stale = freshness in ("STALE", "MISSING")

        # 2. Evaluate Wi-Fi video stream health (with hysteresis)
        if self.video_receiver is not None and config.CAMERA_SOURCE_MODE == "REMOTE_HTTP":
            raw_video_up = self.video_receiver.is_stream_live(now=ts)
        else:
            raw_video_up = bool(self.state.hardware_status.get("camera_active", False))

        if raw_video_up:
            self._video_up_streak += 1
            self._video_down_streak = 0
            if self._video_up_streak >= max(1, config.NETWORK_RECOVERY_HYSTERESIS):
                self._video_confirmed = True
        else:
            self._video_down_streak += 1
            self._video_up_streak = 0
            if self._video_down_streak >= max(1, config.NETWORK_DROP_HYSTERESIS):
                self._video_confirmed = False

        # 3. Determine communication state
        if self._video_confirmed:
            new_mode = "NETWORK"
        elif lora_fresh:
            new_mode = "LORA_FALLBACK"
        else:
            new_mode = "DISCONNECTED"

        if new_mode != self._last_mode:
            logger.info(
                "[NetworkMonitor] Communication mode transition: %s -> %s (video=%s, lora_fresh=%s, freshness=%s)",
                self._last_mode,
                new_mode,
                self._video_confirmed,
                lora_fresh,
                freshness,
            )
            self._last_mode = new_mode

        self.state.update_communication(
            communication_mode=new_mode,
            lora_connected=lora_fresh,
            wifi_connected=self._video_confirmed,
            video_connected=self._video_confirmed,
            last_packet_age_s=round(lora_age, 1) if lora_age is not None else None,
            data_freshness=freshness,
            data_stale=data_stale,
        )

        # In HARDWARE + LoRa modes, reflect real link status in hardware_status
        if self.state.mode == "HARDWARE" and config.TELEMETRY_SOURCE in ("OPERATOR_SERIAL", "LORA_WIFI"):
            self.state.update_hardware_status(arduino_connected=lora_fresh)

        return new_mode

    def _run_loop(self) -> None:
        while self._running and not self._stop_event.is_set():
            try:
                self.evaluate()
            except Exception as exc:
                logger.error("[NetworkMonitor] Evaluation error: %s", exc)
            self._stop_event.wait(self.poll_interval_s)
