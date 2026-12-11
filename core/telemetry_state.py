"""
Robo Rover — Thread-Safe Unified Telemetry State
Single Source of Truth across Flask, Background Hardware Readers, ML Engine, and Simulation.
"""

import time
import threading
from typing import Dict, Any, List, Optional
import config


class TelemetryState:
    def __init__(self):
        self._lock = threading.RLock()

        self.mode = config.CURRENT_MODE
        self.simulation_scenario = config.CURRENT_SCENARIO
        self.timestamp = time.time()

        # Hardware connection health
        self.hardware_status = {
            "arduino_connected": False,
            "arduino_port": config.ARDUINO_PORT,
            "camera_active": False,
            "camera_backend": "Offline",
            "lidar_connected": False,
            "lidar_points": 0,
            "ml_engine_ready": False,
            "ml_buffer_count": 0
        }

        # Live physical sensor readings (None = unavailable / N/A)
        self.sensors = {
            "mq2_raw": None,
            "mq4_raw": None,
            "mq7_raw": None,
            "ch4_pct": None,
            "co_ppm": None,
            "smoke_obs": None,
            "temp_c": None,
            "humidity_pct": None,
            "pressure_hpa": None,
            "battery_v": 12.0
        }

        # Multi-Horizon ML Forecasts (+30s, +60s, +120s)
        self.forecasts = {
            "methane": {"30s": None, "60s": None, "120s": None, "trend": "STABLE"},
            "co": {"30s": None, "60s": None, "120s": None, "trend": "STABLE"}
        }

        # Dual-Mechanism Hazard Assessment & Fire Classification
        self.hazard_assessment = {
            "alert_level": 0,
            "alert_name": "NORMAL",
            "primary_reason": "All environmental metrics nominal.",
            "active_alarms": [],
            "predictive_warnings": [],
            "sensor_faults": [],
            "fire_diagnosis": {
                "source": "Normal Baseline",
                "confidence": 1.0,
                "hrr_kw": 0.0
            }
        }

        # Peripherals & Actuators
        self.peripherals = {
            "light": False,
            "fan": False,
            "siren": False,
            "pan": 90,
            "tilt": 90
        }

        # Odometry / Wheel Encoders (for Subterranean Map)
        self.encoder = {
            "dist": 0.0,
            "speed": 0.0,
            "heading": 90,
            "left_ticks": 0,
            "right_ticks": 0
        }

        # Ultrasonic Bump Sensors (cm) (None = N/A)
        self.ultrasonic = {
            "front": None,
            "left": None,
            "right": None,
            "rear": None
        }

        # LiDAR point cloud [[angle, dist_mm], ...]
        self.lidar = []

        # Human detection metadata
        self.human_detection = {
            "count": 0,
            "last_seen": None,
            "fps": 0.0
        }

        # Control-Room Communication & Failover State
        self.communication = {
            "communication_mode": "DISCONNECTED",  # NETWORK | LORA_FALLBACK | DISCONNECTED
            "telemetry_source": config.TELEMETRY_SOURCE,
            "esp32_socket_connected": False,
            "esp32_endpoint": f"{config.ESP32_AP_HOST}:{config.ESP32_TCP_PORT}",
            "lora_connected": False,
            "wifi_connected": False,
            "video_connected": False,
            "video_url": config.get_rover_video_url(),
            "last_packet_rx_time": None,
            "last_sender_timestamp": None,
            "last_packet_age_s": None,
            "last_video_frame_time": None,
            "last_video_connected_time": None,
            "last_rover_heartbeat_time": None,
            "packets_received": 0,
            "packets_valid": 0,
            "invalid_packets": 0,
            "duplicate_packets": 0,
            "packets_lost": None,  # Populated only when sequence numbers are present
            "last_seq_num": None,
            "packet_rx_counter": 0,
            "data_freshness": "MISSING",  # LIVE | DELAYED | STALE | MISSING
            "data_stale": True,
            "last_packet_valid": None,
            "last_error": None,
            "last_telemetry_source": None,
        }

    def set_mode(self, mode: str):
        with self._lock:
            if mode in ("HARDWARE", "SIMULATION"):
                self.mode = mode

    def set_scenario(self, scenario: str):
        with self._lock:
            self.simulation_scenario = scenario

    def update_hardware_status(self, **kwargs):
        with self._lock:
            self.hardware_status.update(kwargs)

    def update_sensors(self, sensor_dict: Dict[str, Any]):
        with self._lock:
            self.sensors.update(sensor_dict)
            self.timestamp = time.time()

    def update_sensors_partial(self, sensor_dict: Dict[str, Any], rx_time: Optional[float] = None):
        """Updates only sensor keys present and non-None so partial packets never clobber valid readings."""
        with self._lock:
            for k, v in sensor_dict.items():
                if k in self.sensors and v is not None:
                    self.sensors[k] = v
            self.timestamp = rx_time if rx_time is not None else time.time()

    def update_communication(self, **kwargs):
        with self._lock:
            self.communication.update(kwargs)

    def record_packet_received(
        self,
        valid: bool,
        rx_time: Optional[float] = None,
        sender_ts: Optional[float] = None,
        seq_num: Optional[int] = None,
        duplicate: bool = False,
        lost_delta: int = 0,
        error: Optional[str] = None,
        source: Optional[str] = None,
    ) -> int:
        """Thread-safely updates packet counters and sequence tracking. Returns current packet_rx_counter."""
        now = rx_time if rx_time is not None else time.time()
        with self._lock:
            self.communication["packets_received"] += 1
            self.communication["last_packet_valid"] = valid

            if duplicate:
                self.communication["duplicate_packets"] += 1
                if error:
                    self.communication["last_error"] = error
                return self.communication["packet_rx_counter"]

            if not valid:
                self.communication["invalid_packets"] += 1
                self.communication["last_error"] = error or "Invalid packet"
                return self.communication["packet_rx_counter"]

            self.communication["packets_valid"] += 1
            self.communication["packet_rx_counter"] += 1
            self.communication["last_packet_rx_time"] = now
            self.communication["last_packet_age_s"] = 0.0
            self.communication["lora_connected"] = True
            self.communication["data_freshness"] = "LIVE"
            self.communication["data_stale"] = False
            self.communication["last_error"] = None
            if source:
                self.communication["last_telemetry_source"] = source
            if sender_ts is not None:
                self.communication["last_sender_timestamp"] = sender_ts
            if seq_num is not None:
                self.communication["last_seq_num"] = seq_num
                if self.communication["packets_lost"] is None:
                    self.communication["packets_lost"] = 0
                if lost_delta > 0:
                    self.communication["packets_lost"] += lost_delta

            return self.communication["packet_rx_counter"]

    def get_communication_status(self) -> Dict[str, Any]:
        with self._lock:
            comm = dict(self.communication)
            rx_ts = comm.get("last_packet_rx_time")
            comm["last_packet_age_s"] = round(max(0.0, time.time() - rx_ts), 1) if rx_ts is not None else None
            return comm

    def update_forecasts(self, forecasts_dict: Dict[str, Any]):
        with self._lock:
            self.forecasts.update(forecasts_dict)

    def update_hazard(self, hazard_dict: Dict[str, Any]):
        with self._lock:
            self.hazard_assessment.update(hazard_dict)

    def update_lidar(self, points: List[List[float]], connected: bool):
        with self._lock:
            self.lidar = points
            self.hardware_status["lidar_connected"] = connected
            self.hardware_status["lidar_points"] = len(points)

    def update_human_detection(self, count: int, last_seen: Optional[str], fps: float):
        with self._lock:
            self.human_detection["count"] = count
            self.human_detection["last_seen"] = last_seen
            self.human_detection["fps"] = fps

    def update_encoder(self, **kwargs):
        with self._lock:
            self.encoder.update(kwargs)

    def update_ultrasonic(self, **kwargs):
        with self._lock:
            self.ultrasonic.update(kwargs)

    def update_peripheral(self, name: str, value: Any):
        with self._lock:
            if name in self.peripherals:
                self.peripherals[name] = value

    def get_snapshot(self) -> Dict[str, Any]:
        """
        Returns full telemetry snapshot formatted for the frontend.
        Provides both new unified keys and backward-compatible keys for dashboard.js.
        """
        with self._lock:
            alert_name = self.hazard_assessment["alert_name"]
            alert_level = self.hazard_assessment["alert_level"]
            level_to_risk = {0: "LOW", 1: "MEDIUM", 2: "HIGH", 3: "CRITICAL", 4: "WARNING"}
            risk_str = level_to_risk.get(alert_level, "LOW")

            # Format sensor values for frontend
            # In hardware mode, if None, keep as None (frontend displays N/A)
            # In simulation, numerical values are populated
            ch4_val = self.sensors["ch4_pct"]
            co_val = self.sensors["co_ppm"]
            mq2_val = self.sensors["mq2_raw"]
            mq4_val = self.sensors["mq4_raw"]
            mq7_val = self.sensors["mq7_raw"]

            # If raw integers are missing but physical % is known, or vice versa:
            display_mq2 = mq2_val if mq2_val is not None else (int(self.sensors["smoke_obs"] * 1000) if self.sensors["smoke_obs"] is not None else None)
            display_mq4 = mq4_val if mq4_val is not None else (int(ch4_val * 10000) if ch4_val is not None else None)
            display_mq7 = mq7_val if mq7_val is not None else (int(co_val) if co_val is not None else None)

            # Map alert probabilities for backward compatibility modal
            probs = {"SAFE": 0.0, "WARNING": 0.0, "DANGER": 0.0, "CRITICAL": 0.0}
            if alert_level == 0:
                probs["SAFE"] = 0.98
                probs["WARNING"] = 0.02
            elif alert_level == 1:
                probs["SAFE"] = 0.15
                probs["WARNING"] = 0.80
                probs["DANGER"] = 0.05
            elif alert_level == 2:
                probs["WARNING"] = 0.20
                probs["DANGER"] = 0.75
                probs["CRITICAL"] = 0.05
            elif alert_level >= 3:
                probs["DANGER"] = 0.15
                probs["CRITICAL"] = 0.85

            snapshot = {
                # System Mode & Status
                "mode": self.mode,
                "simulation_scenario": self.simulation_scenario,
                "timestamp": self.timestamp,
                "hardware_status": dict(self.hardware_status),

                # Unified Sensors (None = N/A)
                "sensors": dict(self.sensors),

                # Backward-Compatible Keys for existing dashboard.js
                "gas": {
                    "mq2": display_mq2,
                    "mq4": display_mq4,
                    "mq7": display_mq7
                },
                "env": {
                    "temp": self.sensors["temp_c"],
                    "hum": self.sensors["humidity_pct"],
                    "pressure": self.sensors["pressure_hpa"]
                },
                "bat": self.sensors["battery_v"] if self.sensors["battery_v"] is not None else 12.0,
                "risk": risk_str,
                "ai_prediction": {
                    "label": alert_name,
                    "level": alert_level,
                    "confidence": self.hazard_assessment["fire_diagnosis"]["confidence"],
                    "probabilities": probs
                },

                # 7-Model Multi-Horizon Forecasts
                "forecasts": {
                    "methane": dict(self.forecasts["methane"]),
                    "co": dict(self.forecasts["co"])
                },

                # Hazard Assessment & Fire Classification
                "hazard_assessment": {
                    "alert_level": self.hazard_assessment["alert_level"],
                    "alert_name": self.hazard_assessment["alert_name"],
                    "primary_reason": self.hazard_assessment["primary_reason"],
                    "active_alarms": list(self.hazard_assessment["active_alarms"]),
                    "predictive_warnings": list(self.hazard_assessment["predictive_warnings"]),
                    "sensor_faults": list(self.hazard_assessment["sensor_faults"]),
                    "fire_diagnosis": dict(self.hazard_assessment["fire_diagnosis"])
                },

                # Subsystems
                "encoder": dict(self.encoder),
                "dist": dict(self.ultrasonic),
                "lidar": list(self.lidar),
                "lidar_connected": self.hardware_status["lidar_connected"],
                "human_detection": dict(self.human_detection),
                "peripherals": dict(self.peripherals),
                "communication": self.get_communication_status(),
            }
            return snapshot


# Global Singleton Instance
state = TelemetryState()
