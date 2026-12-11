"""
Robo Rover — Control-Room Wi-Fi Video Receiver
Pulls MJPEG video frames from the Raspberry Pi video sender over Wi-Fi/LAN,
optionally runs control-room HumanDetector overlays, exposes frames to /video_feed,
and immediately clears stale frames on disconnection without blocking Flask.
"""

import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Generator, Optional
import cv2
import numpy as np
import config
from core.telemetry_state import TelemetryState, state as default_state
from ml.human_detector import HumanDetector

logger = logging.getLogger("roborover.video_receiver")

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"
MAX_STREAM_BUFFER_BYTES = 2 * 1024 * 1024  # 2 MB cap prevents unbounded memory growth


class VideoReceiver:
    """Pulls MJPEG frames from the Raspberry Pi HTTP video stream over Wi-Fi/LAN."""

    def __init__(
        self,
        stream_url: Optional[str] = None,
        telemetry_state: TelemetryState = default_state,
        human_detector: Optional[HumanDetector] = None,
    ):
        self._url_lock = threading.Lock()
        self.stream_url = stream_url if stream_url is not None else config.get_rover_video_url()
        self.state = telemetry_state
        self.detector = human_detector

        self._frame_lock = threading.Lock()
        self._latest_jpeg: Optional[bytes] = None
        self.last_frame_time: Optional[float] = None
        self.last_connected_time: Optional[float] = None
        self.fps: float = 0.0

        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def set_stream_url(self, url: str) -> None:
        with self._url_lock:
            clean = (url or "").strip()
            if clean != self.stream_url:
                self.stream_url = clean
                self.state.update_communication(video_url=clean)
                logger.info("[VideoReceiver] Updated rover video URL: %s", clean or "<unconfigured>")

    def get_stream_url(self) -> str:
        with self._url_lock:
            return self.stream_url

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        if self.detector is not None:
            self.detector.start()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="RoverVideoReceiver",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        self.clear_frame()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def clear_frame(self) -> None:
        """Clears cached JPEG so stale frames are never displayed as live."""
        with self._frame_lock:
            self._latest_jpeg = None
        self.fps = 0.0
        self.state.update_communication(wifi_connected=False, video_connected=False)
        self.state.update_hardware_status(camera_active=False, camera_backend="Network Offline")

    def ingest_jpeg_frame(self, jpeg_bytes: bytes, now: Optional[float] = None) -> bool:
        """Processes a single received JPEG frame (with optional control-room HumanDetector overlay)."""
        if not jpeg_bytes or not jpeg_bytes.startswith(JPEG_SOI):
            return False

        ts = now if now is not None else time.time()
        output_jpeg = jpeg_bytes

        if self.detector is not None and self.detector.is_loaded:
            arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
            frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if frame is not None:
                self.detector.submit_frame(frame)
                annotated = self.detector.draw_overlays(frame, self.fps)
                ok, buf = cv2.imencode(
                    ".jpg",
                    annotated,
                    [cv2.IMWRITE_JPEG_QUALITY, config.VIDEO_JPEG_QUALITY],
                )
                if ok:
                    output_jpeg = buf.tobytes()

        with self._frame_lock:
            self._latest_jpeg = output_jpeg
            self.last_frame_time = ts
            self.last_connected_time = ts

        self.state.update_communication(
            wifi_connected=True,
            video_connected=True,
            last_video_frame_time=ts,
            last_video_connected_time=ts,
        )
        self.state.update_hardware_status(
            camera_active=True,
            camera_backend="WiFi MJPEG",
        )
        return True

    def is_stream_live(self, now: Optional[float] = None) -> bool:
        ts = now if now is not None else time.time()
        with self._frame_lock:
            if self._latest_jpeg is None or self.last_frame_time is None:
                return False
            return (ts - self.last_frame_time) <= config.VIDEO_STALE_FRAME_TIMEOUT_S

    def get_latest_jpeg(self, now: Optional[float] = None) -> Optional[bytes]:
        if not self.is_stream_live(now=now):
            return None
        with self._frame_lock:
            return self._latest_jpeg

    def generate_mjpeg_stream(self) -> Generator[bytes, None, None]:
        """Yields multipart MJPEG frames while live; exits cleanly if stream drops."""
        while self._running:
            frame_data = self.get_latest_jpeg()
            if frame_data is None:
                break
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame_data + b"\r\n"
            )
            time.sleep(max(0.02, 1.0 / max(1, config.VIDEO_FPS)))

    def _run_loop(self) -> None:
        while self._running and not self._stop_event.is_set():
            if config.CAMERA_SOURCE_MODE != "REMOTE_HTTP":
                self._stop_event.wait(1.0)
                continue

            url = self.get_stream_url()
            if not url:
                self.clear_frame()
                self._stop_event.wait(config.VIDEO_RECONNECT_INTERVAL_S)
                continue

            try:
                req = urllib.request.Request(url, headers={"User-Agent": "RoboRover-ControlRoom/1.0"})
                with urllib.request.urlopen(req, timeout=config.VIDEO_CONNECT_TIMEOUT_S) as resp:
                    if getattr(resp, "status", 200) >= 400:
                        raise urllib.error.HTTPError(url, resp.status, "Stream HTTP error", resp.headers, None)

                    # Set socket read timeout on underlying stream if supported
                    raw_sock = getattr(getattr(resp, "fp", None), "raw", None)
                    sock = getattr(raw_sock, "_sock", None)
                    if sock is not None and hasattr(sock, "settimeout"):
                        sock.settimeout(config.VIDEO_READ_TIMEOUT_S)

                    buf = bytearray()
                    fps_count = 0
                    fps_window_start = time.time()

                    logger.info("[VideoReceiver] Connected to rover MJPEG stream at %s", url)

                    while self._running and not self._stop_event.is_set():
                        if url != self.get_stream_url():
                            break
                        chunk = resp.read(16384)
                        if not chunk:
                            logger.warning("[VideoReceiver] Rover video stream ended.")
                            break

                        buf.extend(chunk)
                        if len(buf) > MAX_STREAM_BUFFER_BYTES:
                            # Trim up to latest SOI or drop stale buffer
                            last_soi = buf.rfind(JPEG_SOI)
                            if last_soi > 0:
                                del buf[:last_soi]
                            else:
                                buf.clear()

                        while True:
                            soi = buf.find(JPEG_SOI)
                            if soi == -1:
                                if len(buf) > 4:
                                    del buf[:-2]
                                break
                            if soi > 0:
                                del buf[:soi]

                            eoi = buf.find(JPEG_EOI, 2)
                            if eoi == -1:
                                break

                            jpeg_bytes = bytes(buf[: eoi + 2])
                            del buf[: eoi + 2]
                            if self.ingest_jpeg_frame(jpeg_bytes):
                                fps_count += 1
                                now = time.time()
                                elapsed = now - fps_window_start
                                if elapsed >= 1.0:
                                    self.fps = round(fps_count / elapsed, 1)
                                    fps_count = 0
                                    fps_window_start = now
                                    self.state.update_human_detection(
                                        count=self.state.human_detection["count"],
                                        last_seen=self.state.human_detection["last_seen"],
                                        fps=self.fps,
                                    )

            except Exception as exc:
                logger.warning("[VideoReceiver] Video stream unavailable (%s): %s", url, exc)

            self.clear_frame()
            self._stop_event.wait(config.VIDEO_RECONNECT_INTERVAL_S)
