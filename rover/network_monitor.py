"""
Robo Rover — Raspberry Pi 5 Control-Room Heartbeat Monitor
Verifies local Wi-Fi/LAN reachability of the control-room Flask server
(GET /api/connection/health) with hysteresis before enabling video streaming.
"""

import json
import logging
import socket
import threading
import time
import urllib.request
from typing import Optional
from rover import rover_config

logger = logging.getLogger("roborover.rover_network")


def detect_local_ip(target_host: str, target_port: int) -> str:
    """Finds the local interface IP used to reach the control-room server without internet access."""
    if rover_config.ROVER_ADVERTISED_HOST:
        return rover_config.ROVER_ADVERTISED_HOST
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((target_host, target_port))
        return sock.getsockname()[0]
    except Exception:
        return ""
    finally:
        sock.close()


class RoverNetworkMonitor:
    def __init__(
        self,
        control_room_host: str = rover_config.CONTROL_ROOM_HOST,
        control_room_port: int = rover_config.CONTROL_ROOM_PORT,
    ):
        self.control_room_host = control_room_host
        self.control_room_port = control_room_port
        self.network_available = False
        self._ok_streak = 0
        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def check_once(self) -> bool:
        health_url = f"http://{self.control_room_host}:{self.control_room_port}/api/connection/health"
        reachable = False
        try:
            with urllib.request.urlopen(health_url, timeout=rover_config.HEARTBEAT_TIMEOUT_S) as resp:
                reachable = resp.status == 200
            if reachable:
                local_ip = detect_local_ip(self.control_room_host, self.control_room_port)
                if local_ip:
                    hb_url = f"http://{self.control_room_host}:{self.control_room_port}/api/connection/heartbeat"
                    payload = json.dumps({
                        "video_url": f"http://{local_ip}:{rover_config.VIDEO_BIND_PORT}/video_feed"
                    }).encode("utf-8")
                    req = urllib.request.Request(
                        hb_url,
                        data=payload,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    urllib.request.urlopen(req, timeout=rover_config.HEARTBEAT_TIMEOUT_S).close()
        except Exception:
            reachable = False

        with self._lock:
            if reachable:
                self._ok_streak += 1
                if self._ok_streak >= max(1, rover_config.HEARTBEAT_RECOVERY_HYSTERESIS):
                    if not self.network_available:
                        logger.info("[RoverNetwork] Control room reachable — enabling Wi-Fi video stream.")
                    self.network_available = True
            else:
                if self.network_available:
                    logger.warning("[RoverNetwork] Control room unreachable — pausing Wi-Fi video (LoRa stays active).")
                self._ok_streak = 0
                self.network_available = False
            return self.network_available

    def is_network_available(self) -> bool:
        with self._lock:
            return self.network_available

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="RoverNetworkMonitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run_loop(self) -> None:
        while self._running and not self._stop_event.is_set():
            self.check_once()
            self._stop_event.wait(rover_config.HEARTBEAT_INTERVAL_S)
