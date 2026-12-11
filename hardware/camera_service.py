"""
Robo Rover — Unified Camera Service & Vision Pipeline
Abstracts camera hardware across:
  - Windows webcams (OpenCV DirectShow / MSMF)
  - Raspberry Pi 5 CSI camera (Picamera2)
  - Synthetic offline / test pattern frames
Pipes frames through HumanDetector to generate real-time MJPEG streams with AI HUD overlays.
"""

import sys
import time
import cv2
import numpy as np
from threading import Thread, Lock
from typing import Generator, Optional
import config
from core.telemetry_state import state
from ml.human_detector import HumanDetector


class CameraService:
    def __init__(self, human_detector: Optional[HumanDetector] = None, remote_receiver=None):
        self.detector = human_detector or HumanDetector()
        self.remote_receiver = remote_receiver
        self.cap = None
        self.backend_name = "Offline"
        self.running = False
        self.capture_thread: Optional[Thread] = None

        self.latest_jpeg: Optional[bytes] = None
        self.jpeg_lock = Lock()
        self.fps = 0.0

    def init_camera(self) -> bool:
        """Attempts to open physical camera device with platform-appropriate backend."""
        # 1. On Raspberry Pi / Linux, check for Picamera2
        if not sys.platform.startswith("win"):
            try:
                from picamera2 import Picamera2
                picam = Picamera2()
                config_cam = picam.create_video_configuration(main={"size": (640, 480), "format": "RGB888"})
                picam.configure(config_cam)
                picam.start()
                self.cap = picam
                self.backend_name = "Picamera2"
                state.update_hardware_status(camera_active=True, camera_backend="Picamera2")
                print("[CameraService] ✓ Opened Raspberry Pi CSI Camera via Picamera2.")
                return True
            except Exception:
                pass

        # 2. On Windows: Try DirectShow (highest performance on Windows webcams)
        if sys.platform.startswith("win"):
            try:
                temp_cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
                if temp_cap.isOpened():
                    temp_cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
                    temp_cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                    temp_cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                    temp_cap.set(cv2.CAP_PROP_FPS, 30)
                    ret, _ = temp_cap.read()
                    if ret:
                        self.cap = temp_cap
                        self.backend_name = "DirectShow"
                        state.update_hardware_status(camera_active=True, camera_backend="DirectShow")
                        print("[CameraService] ✓ Opened Windows Webcam via DirectShow.")
                        return True
                    temp_cap.release()
            except Exception:
                pass

        # 3. Generic OpenCV fallback (V4L2 on Linux, MSMF on Windows)
        try:
            temp_cap = cv2.VideoCapture(0)
            if temp_cap.isOpened():
                temp_cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                temp_cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                temp_cap.set(cv2.CAP_PROP_FPS, 30)
                ret, _ = temp_cap.read()
                if ret:
                    self.cap = temp_cap
                    self.backend_name = "OpenCV-Default"
                    state.update_hardware_status(camera_active=True, camera_backend="OpenCV")
                    print("[CameraService] ✓ Opened Camera via default OpenCV backend.")
                    return True
                temp_cap.release()
        except Exception:
            pass

        self.cap = None
        self.backend_name = "Offline"
        state.update_hardware_status(camera_active=False, camera_backend="Offline")
        return False

    def start(self):
        """Starts the capture (local) or remote Wi-Fi MJPEG receiver and inference services."""
        if not self.running:
            self.running = True
            if self.remote_receiver is not None and config.CAMERA_SOURCE_MODE == "REMOTE_HTTP":
                self.backend_name = "WiFi MJPEG"
                self.remote_receiver.start()
                return
            self.detector.start()
            self.capture_thread = Thread(target=self._capture_worker, daemon=True)
            self.capture_thread.start()

    def stop(self):
        self.running = False
        if self.remote_receiver is not None and config.CAMERA_SOURCE_MODE == "REMOTE_HTTP":
            self.remote_receiver.stop()
        self.detector.stop()
        if self.cap:
            try:
                if hasattr(self.cap, "release"):
                    self.cap.release()
                elif hasattr(self.cap, "stop"):
                    self.cap.stop()
            except Exception:
                pass
            self.cap = None

    def is_live(self) -> bool:
        if self.remote_receiver is not None and config.CAMERA_SOURCE_MODE == "REMOTE_HTTP":
            return self.remote_receiver.is_stream_live()
        return bool(state.hardware_status.get("camera_active", False))

    def _render_synthetic_standby_frame(self) -> np.ndarray:
        """Generates a high-tech tactical standby frame when no physical camera is plugged in."""
        blank = np.zeros((480, 640, 3), dtype=np.uint8)
        # Background subtle subterranean grid
        cv2.rectangle(blank, (0, 0), (640, 480), (8, 12, 18), -1)
        for y in range(0, 480, 40):
            cv2.line(blank, (0, y), (640, y), (14, 22, 32), 1)
        for x in range(0, 640, 40):
            cv2.line(blank, (x, 0), (x, 480), (14, 22, 32), 1)

        cv2.rectangle(blank, (50, 130), (590, 350), (15, 23, 42), cv2.FILLED)
        cv2.rectangle(blank, (50, 130), (590, 350), (6, 182, 212), 2)

        cv2.putText(blank, "ROBOROVER TACTICAL CAMERA STANDBY", (80, 175),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.70, (6, 182, 212), 2)
        cv2.putText(blank, f"Operating Mode: {state.mode} | Vision AI Ready", (80, 215),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.50, (200, 200, 200), 1)
        cv2.putText(blank, "Physical camera device not detected or privacy shutter closed.", (80, 250),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.46, (148, 163, 184), 1)
        cv2.putText(blank, "Plug in USB webcam or CSI camera to stream live feed.", (80, 280),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.46, (148, 163, 184), 1)

        ts = time.strftime('%H:%M:%S')
        cv2.putText(blank, f"STANDBY HEARTBEAT: {ts}", (80, 325),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.52, (16, 185, 129), 1)

        return blank

    def _capture_worker(self):
        """Continuously captures frames at ~30 FPS, applies AI overlays, and buffers JPEGs."""
        prev_time = time.time()
        frame_count = 0
        last_reconnect = 0.0

        while self.running:
            frame = None

            # 1. Attempt read from physical camera if open
            if self.cap is not None:
                try:
                    if hasattr(self.cap, "capture_array"):
                        # Picamera2
                        frame_rgb = self.cap.capture_array()
                        frame = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
                    else:
                        ret, f = self.cap.read()
                        if ret and f is not None:
                            frame = f
                        else:
                            try: self.cap.release()
                            except Exception: pass
                            self.cap = None
                            state.update_hardware_status(camera_active=False)
                except Exception:
                    self.cap = None
                    state.update_hardware_status(camera_active=False)

            # 2. Reconnection check every 4 seconds if camera offline
            if frame is None:
                now = time.time()
                if now - last_reconnect > 4.0:
                    last_reconnect = now
                    if self.init_camera():
                        continue
                # Use synthetic tactical frame
                frame = self._render_synthetic_standby_frame()

            # FPS calculation
            frame_count += 1
            now = time.time()
            elapsed = now - prev_time
            if elapsed >= 1.0:
                self.fps = frame_count / elapsed
                frame_count = 0
                prev_time = now
                state.update_human_detection(
                    count=state.human_detection["count"],
                    last_seen=state.human_detection["last_seen"],
                    fps=round(self.fps, 1)
                )

            # Submit frame for asynchronous TFLite AI inference
            self.detector.submit_frame(frame)

            # Render tactical HUD overlays
            annotated_frame = self.detector.draw_overlays(frame, self.fps)

            # Encode to JPEG
            ret, buf = cv2.imencode('.jpg', annotated_frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ret:
                with self.jpeg_lock:
                    self.latest_jpeg = buf.tobytes()

            time.sleep(0.03)  # ~30 FPS cap

    def generate_mjpeg_stream(self) -> Generator[bytes, None, None]:
        """Generator that yields multipart MJPEG frames to connected browser clients."""
        if self.remote_receiver is not None and config.CAMERA_SOURCE_MODE == "REMOTE_HTTP":
            yield from self.remote_receiver.generate_mjpeg_stream()
            return
        while self.running:
            with self.jpeg_lock:
                frame_data = self.latest_jpeg

            if frame_data is not None:
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + frame_data + b'\r\n')
            time.sleep(0.04)  # ~25 FPS stream delivery
