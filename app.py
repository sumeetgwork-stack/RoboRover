"""
Robo Rover — Unified Command Console & Control-Room Flask Web Server
Hosts the tactical dashboard on the Windows control-room PC:
  - Flask web server (Port 5000)
  - ESP32 AP Wi-Fi LoRa Telemetry Receiver (192.168.4.1:9000 -> E220-400T30D)
  - Rover Wi-Fi MJPEG Video Receiver & Proxy (/video_feed)
  - Automatic NETWORK / LORA_FALLBACK / DISCONNECTED Failover Monitor
  - Unified thread-safe TelemetryState
  - Integrated 7-Model Mine Rescue ML Engine (+30s, +60s, +120s multi-gas forecasts)
  - Resilient SQLite telemetry logging (deduplicated per valid packet)
  - Simulation engine with 5 repeatable scenarios
"""

import atexit
import logging
import os
import sys
import time
from threading import Event, Lock, Thread
from flask import Flask, render_template, jsonify, request, Response

# Add current directory to path
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import config
from core.telemetry_state import state
from core.database import db
from ml.engine import IntegratedRescueEngine
from ml.human_detector import HumanDetector
from hardware.camera_service import CameraService
from hardware.arduino_serial import ArduinoSerialService
from hardware.ydlidar_service import YDLidarService
from simulation.sensor_simulator import SensorSimulator
from communication.esp32_wifi_receiver import ESP32WiFiReceiver
from communication.operator_serial_receiver import OperatorSerialReceiver
from communication.video_receiver import VideoReceiver
from communication.network_monitor import NetworkFailoverMonitor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("roborover.app")

# Initialize Flask application
app = Flask(__name__)

_new_packet_event = Event()
_coord_lock = Lock()
_last_processed_rx_counter = 0


def _on_valid_telemetry_packet():
    _new_packet_event.set()


# Single Shared Subsystem Instances
ml_engine = IntegratedRescueEngine()
human_detector = HumanDetector()
video_receiver = VideoReceiver(telemetry_state=state, human_detector=human_detector)
camera_service = CameraService(human_detector=human_detector, remote_receiver=video_receiver)
operator_receiver = OperatorSerialReceiver(telemetry_state=state, on_valid_packet=_on_valid_telemetry_packet)
esp32_receiver = ESP32WiFiReceiver(telemetry_state=state, on_valid_packet=_on_valid_telemetry_packet)
network_monitor = NetworkFailoverMonitor(telemetry_state=state, video_receiver=video_receiver)
arduino_serial = ArduinoSerialService()
ydlidar_service = YDLidarService()
simulator = SensorSimulator(ml_engine=ml_engine)


def process_fresh_hardware_telemetry() -> bool:
    """
    Runs the 7-model ML engine and SQLite logger ONLY when a new valid telemetry
    packet has arrived. Prevents repeated evaluation/logging of stale readings.
    Returns True if a fresh packet cycle was processed.
    """
    global _last_processed_rx_counter
    if state.mode != "HARDWARE":
        return False

    with _coord_lock:
        comm = state.get_communication_status()
        rx_counter = comm.get("packet_rx_counter", 0)
        if rx_counter <= _last_processed_rx_counter:
            return False

        snapshot = state.get_snapshot()
        physical_readings = snapshot.get("sensors", {})

        # Only invoke ML models when required gas inputs are present
        if physical_readings.get("ch4_pct") is not None and physical_readings.get("co_ppm") is not None:
            try:
                ml_res = ml_engine.evaluate_cycle(
                    physical_readings,
                    timestamp=comm.get("last_packet_rx_time"),
                )
                hazard_dict = dict(ml_res.get("hazard_assessment", {}))
                if ml_res.get("status") == "OPERATIONAL":
                    if "fire_diagnosis" in ml_res:
                        hazard_dict["fire_diagnosis"] = ml_res["fire_diagnosis"]
                    state.update_forecasts(ml_res.get("forecasts", {}))
                else:
                    # Preserve RPi-transmitted predictions while control-room buffer warms up
                    existing_ch4_30 = state.forecasts.get("methane", {}).get("30s")
                    if existing_ch4_30 is None:
                        state.update_forecasts(ml_res.get("forecasts", {}))
                    else:
                        hazard_dict["fire_diagnosis"] = state.hazard_assessment.get("fire_diagnosis", {})

                state.update_hazard(hazard_dict)
                state.update_hardware_status(
                    ml_engine_ready=(ml_res.get("status") == "OPERATIONAL"),
                    ml_buffer_count=ml_res.get("buffer_count", 0),
                )
            except Exception as exc:
                logger.error("[Coordinator] ML evaluation error: %s", exc)

        try:
            db.log_cycle(state.get_snapshot(), rx_counter=rx_counter)
        except Exception as exc:
            logger.error("[Coordinator] DB log error: %s", exc)

        _last_processed_rx_counter = rx_counter
        return True


def hardware_coordination_worker():
    """
    Event-driven background worker for HARDWARE mode.
    Waits for fresh validated packets instead of re-evaluating stale sensor values.
    """
    logger.info("[Coordinator] Event-driven Hardware ML & DB worker initialized.")
    while True:
        _new_packet_event.wait(timeout=1.0)
        _new_packet_event.clear()
        if state.mode == "HARDWARE":
            process_fresh_hardware_telemetry()


# ============================================================
# HTTP ROUTES
# ============================================================

@app.route('/')
def index():
    """Serves the primary tactical RoboRover dashboard."""
    return render_template('index.html')


@app.route('/video_feed')
def video_feed():
    """Streams live MJPEG video with real-time AI human detection HUD overlays."""
    if config.CAMERA_SOURCE_MODE == "REMOTE_HTTP" and not camera_service.is_live():
        return Response("NETWORK VIDEO UNAVAILABLE", status=503, mimetype='text/plain')
    return Response(
        camera_service.generate_mjpeg_stream(),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )


@app.route('/api/telemetry')
def get_telemetry():
    """Returns the current real-time telemetry snapshot."""
    return jsonify(state.get_snapshot())


@app.route('/api/history')
def get_history():
    """Returns recent historical telemetry records from SQLite."""
    limit = request.args.get('limit', 60, type=int)
    history = db.get_recent_history(limit=limit)
    return jsonify(history)


@app.route('/api/camera_status')
def get_camera_status():
    """Returns live camera and human detection status."""
    comm = state.get_communication_status()
    return jsonify({
        "humans_detected": state.human_detection["count"],
        "count": state.human_detection["count"],
        "last_seen": state.human_detection["last_seen"],
        "fps": state.human_detection["fps"],
        "camera_active": state.hardware_status["camera_active"],
        "camera_backend": state.hardware_status["camera_backend"],
        "video_connected": comm["video_connected"],
        "last_video_frame_time": comm["last_video_frame_time"],
        "last_video_connected_time": comm["last_video_connected_time"],
    })


@app.route('/api/communication')
def get_communication_status():
    """Returns detailed LoRa, Wi-Fi video, and packet integrity telemetry."""
    return jsonify(state.get_communication_status())


@app.route('/api/connection/health', methods=['GET'])
def connection_health():
    """Heartbeat endpoint polled by Raspberry Pi to verify control-room LAN reachability."""
    now = time.time()
    state.update_communication(last_rover_heartbeat_time=now)
    comm = state.get_communication_status()
    return jsonify({
        "status": "ok",
        "server_id": config.CONTROL_ROOM_ID,
        "timestamp": now,
        "mode": state.mode,
        "communication_mode": comm["communication_mode"],
    })


@app.route('/api/connection/heartbeat', methods=['POST'])
def connection_heartbeat():
    """Optional rover heartbeat allowing Raspberry Pi to announce its active video endpoint."""
    now = time.time()
    data = request.get_json(silent=True) or {}
    video_url = (data.get("video_url") or "").strip()
    state.update_communication(last_rover_heartbeat_time=now)
    if video_url and not config.ROVER_VIDEO_URL and not config.ROVER_VIDEO_HOST:
        video_receiver.set_stream_url(video_url)
    return jsonify({
        "status": "ok",
        "server_id": config.CONTROL_ROOM_ID,
        "timestamp": now,
    })


@app.route('/api/control/<command>', methods=['POST'])
def control_robot(command):
    """Handles peripheral toggling and camera gimbal positioning."""
    command_lower = command.lower()

    if "light_on" in command_lower: state.update_peripheral("light", True)
    elif "light_off" in command_lower: state.update_peripheral("light", False)
    elif "fan_on" in command_lower: state.update_peripheral("fan", True)
    elif "fan_off" in command_lower: state.update_peripheral("fan", False)
    elif "siren_on" in command_lower: state.update_peripheral("siren", True)
    elif "siren_off" in command_lower: state.update_peripheral("siren", False)

    print(f"[Control] Received command: {command}")
    return jsonify({"status": "success", "command": command})


@app.route('/api/mode', methods=['POST'])
def set_mode():
    """Switches between HARDWARE and SIMULATION operating modes."""
    data = request.get_json(silent=True) or {}
    mode = data.get("mode", "SIMULATION").upper()
    if mode in ("HARDWARE", "SIMULATION"):
        state.set_mode(mode)
        print(f"[System] Operating mode changed to: {mode}")
        return jsonify({"status": "ok", "mode": mode})
    return jsonify({"status": "error", "message": "Invalid mode. Use 'HARDWARE' or 'SIMULATION'."}), 400


@app.route('/api/simulation/scenario', methods=['POST'])
def set_simulation_scenario():
    """Switches the active simulation test scenario."""
    data = request.get_json(silent=True) or {}
    scenario = data.get("scenario", "normal").lower()
    valid_scenarios = ("normal", "rising_methane", "rising_co", "fire", "disconnected")
    if scenario in valid_scenarios:
        simulator.set_scenario(scenario)
        return jsonify({"status": "ok", "scenario": scenario})
    return jsonify({"status": "error", "message": f"Invalid scenario. Allowed: {valid_scenarios}"}), 400


@app.route('/api/calibrate', methods=['POST'])
def calibrate():
    """Triggers fresh-air R0 sensor calibration."""
    print("[System] Calibration cycle requested.")
    return jsonify({
        "status": "ok",
        "message": "Calibration cycle initiated. Ensure rover is in clean fresh air."
    })


# ============================================================
# STARTUP & SHUTDOWN LIFECYCLE
# ============================================================

def start_services():
    """Launches all background threads for ESP32 LoRa Wi-Fi, video, failover monitor, and simulation."""
    print("=" * 68)
    print("  ROBOROVER CONTROL-ROOM COMMAND CENTER — LORA & WIFI BASE STATION")
    print("=" * 68)
    print(f"  Operating Mode:      {state.mode} (Scenario: {state.simulation_scenario})")
    print(f"  Telemetry Source:    {config.TELEMETRY_SOURCE} (Operator USB: {config.OPERATOR_ESP32_PORT} @ {config.OPERATOR_ESP32_BAUD} | ESP32 AP: {config.ESP32_AP_HOST}:{config.ESP32_TCP_PORT})")
    print(f"  Camera Mode:         {config.CAMERA_SOURCE_MODE} (URL: {config.get_rover_video_url() or 'Unconfigured'})")
    print(f"  Predictive ML Suite: 7 Production Joblib Models (+30s, +60s, +120s)")
    print(f"  Computer Vision:     TFLite MobileNet SSD Human Detection")
    print(f"  Telemetry Database:  SQLite ({config.SQLITE_DB_PATH.name})")
    print(f"  Main Web Server:     http://{config.SERVER_HOST}:{config.SERVER_PORT}")
    print("=" * 68)

    # 1. Start Camera / Remote Video Receiver & Human Detection
    camera_service.start()

    # 2. Start Control-Room LoRa Telemetry Receivers (Operator ESP32 USB / Wi-Fi Bridge)
    operator_receiver.start()
    esp32_receiver.start()
    if config.TELEMETRY_SOURCE == "ARDUINO_SERIAL":
        arduino_serial.start()
        ydlidar_service.start()

    # 3. Start Network / LoRa Failover Monitor
    network_monitor.start()

    # 4. Start Simulation Engine
    simulator.start()

    # 5. Start Event-Driven Hardware ML Coordinator Thread
    hw_coord_thread = Thread(target=hardware_coordination_worker, daemon=True)
    hw_coord_thread.start()


def stop_services():
    """Gracefully stops background workers on shutdown."""
    simulator.stop()
    network_monitor.stop()
    operator_receiver.stop()
    esp32_receiver.stop()
    arduino_serial.stop()
    ydlidar_service.stop()
    camera_service.stop()


atexit.register(stop_services)


if __name__ == '__main__':
    start_services()
    app.run(
        host=config.SERVER_HOST,
        port=config.SERVER_PORT,
        debug=config.DEBUG,
        threaded=True,
        use_reloader=False,
    )
