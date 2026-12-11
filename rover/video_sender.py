"""
Robo Rover — Raspberry Pi 5 MJPEG Video Sender
Captures camera frames (Picamera2 or OpenCV) and streams MJPEG over Wi-Fi/LAN
ONLY when the control-room server is reachable. Never touches LoRa telemetry.
"""

from http.server import BaseHTTPRequestHandler, HTTPServer
import logging
import os
from socketserver import ThreadingMixIn
import sys
import threading
import time
from typing import Optional
import cv2

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from rover import rover_config
from rover.network_monitor import RoverNetworkMonitor

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("roborover.video_sender")


class RoverCameraStreamer:
    def __init__(self, network_monitor: RoverNetworkMonitor):
        self.network_monitor = network_monitor
        self.cap = None
        self.latest_jpeg: Optional[bytes] = None
        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def _open_camera(self) -> bool:
        try:
            from picamera2 import Picamera2
            picam = Picamera2()
            cfg = picam.create_video_configuration(
                main={"size": (rover_config.VIDEO_WIDTH, rover_config.VIDEO_HEIGHT), "format": "RGB888"}
            )
            picam.configure(cfg)
            picam.start()
            self.cap = picam
            logger.info("[VideoSender] Picamera2 initialized (%dx%d).", rover_config.VIDEO_WIDTH, rover_config.VIDEO_HEIGHT)
            return True
        except Exception:
            pass

        try:
            cap = cv2.VideoCapture(0)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, rover_config.VIDEO_WIDTH)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, rover_config.VIDEO_HEIGHT)
                cap.set(cv2.CAP_PROP_FPS, rover_config.VIDEO_FPS)
                self.cap = cap
                logger.info("[VideoSender] OpenCV camera initialized.")
                return True
            cap.release()
        except Exception:
            pass
        return False

    def _close_camera(self) -> None:
        if self.cap is not None:
            try:
                if hasattr(self.cap, "release"):
                    self.cap.release()
                elif hasattr(self.cap, "stop"):
                    self.cap.stop()
            except Exception:
                pass
            self.cap = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, name="RoverVideoCapture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._close_camera()

    def _capture_loop(self) -> None:
        frame_interval = 1.0 / max(1, rover_config.VIDEO_FPS)
        while self._running:
            if not self.network_monitor.is_network_available():
                with self._lock:
                    self.latest_jpeg = None
                time.sleep(0.5)
                continue

            if self.cap is None and not self._open_camera():
                time.sleep(2.0)
                continue

            frame = None
            try:
                if hasattr(self.cap, "capture_array"):
                    rgb = self.cap.capture_array()
                    frame = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                else:
                    ret, f = self.cap.read()
                    if ret and f is not None:
                        frame = f
                    else:
                        self._close_camera()
            except Exception:
                self._close_camera()

            if frame is not None:
                ok, buf = cv2.imencode(
                    ".jpg",
                    frame,
                    [cv2.IMWRITE_JPEG_QUALITY, rover_config.VIDEO_JPEG_QUALITY],
                )
                if ok:
                    with self._lock:
                        self.latest_jpeg = buf.tobytes()

            time.sleep(frame_interval)


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def create_handler(streamer: RoverCameraStreamer):
    class VideoHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            if self.path == "/health":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}')
                return

            if self.path.startswith("/video_feed"):
                if not streamer.network_monitor.is_network_available():
                    self.send_error(503, "Control room unreachable")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                try:
                    while streamer._running and streamer.network_monitor.is_network_available():
                        with streamer._lock:
                            jpg = streamer.latest_jpeg
                        if jpg is not None:
                            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n")
                            self.wfile.flush()
                        time.sleep(1.0 / max(1, rover_config.VIDEO_FPS))
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return

            self.send_error(404, "Not Found")

    return VideoHandler


def main() -> None:
    monitor = RoverNetworkMonitor()
    streamer = RoverCameraStreamer(monitor)
    monitor.start()
    streamer.start()

    server = ThreadingHTTPServer(
        (rover_config.VIDEO_BIND_HOST, rover_config.VIDEO_BIND_PORT),
        create_handler(streamer),
    )
    logger.info(
        "[VideoSender] Serving rover MJPEG stream on http://%s:%d/video_feed",
        rover_config.VIDEO_BIND_HOST,
        rover_config.VIDEO_BIND_PORT,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        streamer.stop()
        monitor.stop()


if __name__ == "__main__":
    main()
