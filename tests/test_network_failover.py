"""
Integration Tests for ESP32 TCP Bridge, Video Receiver, Failover Monitor,
Event-Driven ML Coordination, Database Migration/Deduplication, and Flask API.
"""

import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import config
from core.telemetry_state import TelemetryState
from core.database import TelemetryDatabase
from communication.esp32_wifi_receiver import ESP32WiFiReceiver
from communication.video_receiver import VideoReceiver
from communication.network_monitor import NetworkFailoverMonitor
import app as rover_app


class TestControlRoomIntegration(unittest.TestCase):
    def test_01_esp32_tcp_disconnect_and_auto_reconnect(self):
        """Mock ESP32 AP TCP server drops and recovers; Python receiver reconnects automatically."""
        state = TelemetryState()
        state.set_mode("HARDWARE")
        received_event = threading.Event()

        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(2)
        port = server.getsockname()[1]

        def serve_once(payload: bytes):
            conn, _ = server.accept()
            conn.sendall(payload)
            time.sleep(0.1)
            conn.close()

        orig_source = config.TELEMETRY_SOURCE
        orig_initial = config.ESP32_RECONNECT_INITIAL_S
        config.TELEMETRY_SOURCE = "LORA_WIFI"
        config.ESP32_RECONNECT_INITIAL_S = 0.2

        receiver = ESP32WiFiReceiver(
            host="127.0.0.1",
            port=port,
            telemetry_state=state,
            on_valid_packet=received_event.set,
        )
        try:
            now = int(time.time())
            t1 = threading.Thread(
                target=serve_once,
                args=(f"1,{now},450,210,150,26.5,55.0,1013.0,12.1,10,10\n".encode("utf-8"),),
                daemon=True,
            )
            t1.start()
            receiver.start()
            self.assertTrue(received_event.wait(timeout=3.0))
            self.assertEqual(state.sensors["mq2_raw"], 450)

            # Second connection after drop
            received_event.clear()
            t2 = threading.Thread(
                target=serve_once,
                args=(f"2,{now},480,220,160,27.0,56.0,1013.0,12.0,15,15\n".encode("utf-8"),),
                daemon=True,
            )
            t2.start()
            self.assertTrue(received_event.wait(timeout=4.0))
            self.assertEqual(state.sensors["mq2_raw"], 480)
            self.assertEqual(state.communication["packets_valid"], 2)
        finally:
            receiver.stop()
            server.close()
            config.TELEMETRY_SOURCE = orig_source
            config.ESP32_RECONNECT_INITIAL_S = orig_initial

    def test_02_failover_state_machine_and_video_recovery(self):
        """Verify NETWORK -> LORA_FALLBACK -> DISCONNECTED -> NETWORK with hysteresis."""
        state = TelemetryState()
        state.set_mode("HARDWARE")
        vr = VideoReceiver(stream_url="", telemetry_state=state, human_detector=None)
        mon = NetworkFailoverMonitor(telemetry_state=state, video_receiver=vr)

        t0 = 1700000100.0
        # 1. Valid LoRa + 2 valid video frames (hysteresis=2) -> NETWORK
        state.record_packet_received(valid=True, rx_time=t0, seq_num=1)
        fake_jpg = b"\xff\xd8\xff\xe0MOCKJPEG\xff\xd9"
        vr.ingest_jpeg_frame(fake_jpg, now=t0)
        mon.evaluate(now=t0)
        self.assertEqual(mon.evaluate(now=t0 + 0.5), "NETWORK")
        self.assertIsNotNone(vr.get_latest_jpeg(now=t0 + 0.5))

        # 2. Video drops, LoRa still fresh -> LORA_FALLBACK
        vr.clear_frame()
        self.assertIsNone(vr.get_latest_jpeg(now=t0 + 1.0))
        self.assertEqual(mon.evaluate(now=t0 + 1.0), "LORA_FALLBACK")
        self.assertTrue(state.get_communication_status()["lora_connected"])
        self.assertFalse(state.get_communication_status()["video_connected"])

        # 3. LoRa times out -> DISCONNECTED & STALE
        self.assertEqual(mon.evaluate(now=t0 + config.LORA_DISCONNECT_TIMEOUT_S + 5.0), "DISCONNECTED")
        comm = state.get_communication_status()
        self.assertTrue(comm["data_stale"])
        self.assertEqual(comm["data_freshness"], "STALE")

        # 4. Network video returns -> recovers NETWORK automatically after hysteresis
        t_rec = t0 + 40.0
        vr.ingest_jpeg_frame(fake_jpg, now=t_rec)
        mon.evaluate(now=t_rec)
        self.assertEqual(mon.evaluate(now=t_rec + 0.2), "NETWORK")

    def test_03_partial_packet_preserves_existing_valid_fields(self):
        state = TelemetryState()
        state.update_sensors_partial({"temp_c": 29.5, "humidity_pct": 60.0}, rx_time=100.0)
        state.update_sensors_partial({"temp_c": None, "ch4_pct": 0.25}, rx_time=105.0)
        self.assertEqual(state.sensors["temp_c"], 29.5)
        self.assertEqual(state.sensors["ch4_pct"], 0.25)

    def test_04_database_migration_and_deduplication(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy.db")
            # Create legacy table without new columns
            conn = sqlite3.connect(db_path)
            conn.execute("""
                CREATE TABLE telemetry_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp REAL NOT NULL,
                    mode TEXT NOT NULL,
                    scenario TEXT,
                    ch4_actual REAL, ch4_pred_30s REAL, ch4_pred_60s REAL, ch4_pred_120s REAL, ch4_trend TEXT,
                    co_actual REAL, co_pred_30s REAL, co_pred_60s REAL, co_pred_120s REAL, co_trend TEXT,
                    smoke_obs REAL, temp_c REAL, humidity_pct REAL, pressure_hpa REAL,
                    alert_level INTEGER, alert_name TEXT, fire_source TEXT, hrr_kw REAL
                )
            """)
            conn.execute("INSERT INTO telemetry_records (timestamp, mode, ch4_actual) VALUES (1000.0, 'HARDWARE', 0.1)")
            conn.commit()
            conn.close()

            migrated_db = TelemetryDatabase(db_path=db_path)
            snap = {
                "timestamp": 2000.0,
                "mode": "HARDWARE",
                "sensors": {"ch4_pct": 0.3, "co_ppm": 5.0},
                "forecasts": {"methane": {}, "co": {}},
                "hazard_assessment": {"alert_level": 0, "alert_name": "NORMAL", "fire_diagnosis": {"source": "Normal Baseline", "hrr_kw": 0.0}},
                "communication": {"last_packet_rx_time": 2000.0, "seq_num": 7, "communication_mode": "LORA_FALLBACK", "lora_connected": True, "video_connected": False},
            }
            self.assertTrue(migrated_db.log_cycle(snap, rx_counter=1))
            # Duplicate rx_counter=1 must not insert a second row
            self.assertFalse(migrated_db.log_cycle(snap, rx_counter=1))
            self.assertEqual(len(migrated_db.get_recent_history(limit=10)), 2)

    def test_05_ml_only_evaluates_on_fresh_packets_and_flask_routes(self):
        client = rover_app.app.test_client()
        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/api/telemetry").status_code, 200)
        self.assertEqual(client.get("/api/history").status_code, 200)
        self.assertEqual(client.get("/api/camera_status").status_code, 200)
        self.assertEqual(client.get("/api/connection/health").status_code, 200)
        self.assertEqual(client.post("/api/control/light_on").status_code, 200)

        # Remote video unavailable -> 503 (never frozen frame)
        if config.CAMERA_SOURCE_MODE == "REMOTE_HTTP" and not rover_app.camera_service.is_live():
            self.assertEqual(client.get("/video_feed").status_code, 503)

        # Fresh packet gating
        rover_app.state.set_mode("HARDWARE")
        before_buf = len(rover_app.ml_engine.buffer_history)
        self.assertFalse(rover_app.process_fresh_hardware_telemetry())
        self.assertEqual(len(rover_app.ml_engine.buffer_history), before_buf)

    def test_06_esp32_wifi_receives_operator_pi_sens_sequence(self):
        """Verify ESP32WiFiReceiver over TCP decodes the exact PI,SENS sequence from Operator ESP32."""
        state = TelemetryState()
        state.set_mode("HARDWARE")
        rx = ESP32WiFiReceiver(telemetry_state=state)
        chunk = b"PI,SENS,144,290700,479,351,275,30.40,67.70,9.1250,20.41,0\n"
        self.assertEqual(rx.feed_bytes(chunk, rx_time=1700000000.0), 1)
        self.assertEqual(state.sensors["mq2_raw"], 479)
        self.assertEqual(state.sensors["mq4_raw"], 351)
        self.assertEqual(state.sensors["mq7_raw"], 275)
        self.assertAlmostEqual(state.sensors["temp_c"], 30.40)
        self.assertAlmostEqual(state.sensors["humidity_pct"], 67.70)
        self.assertEqual(state.communication["last_seq_num"], 144)


if __name__ == "__main__":
    unittest.main()
