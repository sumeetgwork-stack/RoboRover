"""
Robo Rover — SQLite Telemetry Storage Engine
Provides offline, resilient storage for 5-second summarized telemetry cycles.
"""

import sqlite3
import time
from typing import Dict, Any, List, Optional
import config


class TelemetryDatabase:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = str(db_path or config.SQLITE_DB_PATH)
        self._last_logged_rx_counter: Optional[int] = None
        self._init_db()

    def _get_connection(self):
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        """Creates table and indices if they do not exist."""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS telemetry_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp REAL NOT NULL,
                    mode TEXT NOT NULL,
                    scenario TEXT,
                    ch4_actual REAL,
                    ch4_pred_30s REAL,
                    ch4_pred_60s REAL,
                    ch4_pred_120s REAL,
                    ch4_trend TEXT,
                    co_actual REAL,
                    co_pred_30s REAL,
                    co_pred_60s REAL,
                    co_pred_120s REAL,
                    co_trend TEXT,
                    smoke_obs REAL,
                    temp_c REAL,
                    humidity_pct REAL,
                    pressure_hpa REAL,
                    alert_level INTEGER,
                    alert_name TEXT,
                    fire_source TEXT,
                    hrr_kw REAL
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry_records (timestamp)
            """)
            # Non-destructive schema migration for control-room communication metadata
            cursor.execute("PRAGMA table_info(telemetry_records)")
            existing_cols = {row[1] for row in cursor.fetchall()}
            migrations = {
                "rx_timestamp": "REAL",
                "sender_timestamp": "REAL",
                "seq_num": "INTEGER",
                "comm_mode": "TEXT",
                "packet_valid": "INTEGER",
                "packet_error": "TEXT",
                "lora_connected": "INTEGER",
                "video_connected": "INTEGER",
            }
            for col_name, col_type in migrations.items():
                if col_name not in existing_cols:
                    cursor.execute(f"ALTER TABLE telemetry_records ADD COLUMN {col_name} {col_type}")

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS communication_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rx_timestamp REAL NOT NULL,
                    comm_mode TEXT,
                    packet_valid INTEGER,
                    seq_num INTEGER,
                    error_message TEXT,
                    raw_payload TEXT
                )
            """)
            conn.commit()
        finally:
            conn.close()

    def log_cycle(self, telemetry_snapshot: Dict[str, Any], rx_counter: Optional[int] = None) -> bool:
        """
        Inserts a single telemetry cycle into the database.
        If rx_counter is provided, skips insertion if that packet cycle was already logged.
        """
        if rx_counter is not None:
            if self._last_logged_rx_counter is not None and rx_counter == self._last_logged_rx_counter:
                return False
            self._last_logged_rx_counter = rx_counter

        sensors = telemetry_snapshot.get("sensors", {})
        forecasts = telemetry_snapshot.get("forecasts", {})
        hazard = telemetry_snapshot.get("hazard_assessment", {})
        fire = hazard.get("fire_diagnosis", {})
        comm = telemetry_snapshot.get("communication", {})

        ch4_f = forecasts.get("methane", {})
        co_f = forecasts.get("co", {})

        ts = telemetry_snapshot.get("timestamp", time.time())
        mode = telemetry_snapshot.get("mode", "SIMULATION")
        scenario = telemetry_snapshot.get("simulation_scenario", "")

        rx_ts = comm.get("last_packet_rx_time")
        sender_ts = comm.get("last_sender_timestamp")
        seq_num = comm.get("last_seq_num")
        comm_mode = comm.get("communication_mode")
        packet_valid = 1 if comm.get("last_packet_valid", True) else 0
        packet_error = comm.get("last_error")
        lora_conn = 1 if comm.get("lora_connected") else 0
        video_conn = 1 if comm.get("video_connected") else 0

        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO telemetry_records (
                    timestamp, mode, scenario,
                    ch4_actual, ch4_pred_30s, ch4_pred_60s, ch4_pred_120s, ch4_trend,
                    co_actual, co_pred_30s, co_pred_60s, co_pred_120s, co_trend,
                    smoke_obs, temp_c, humidity_pct, pressure_hpa,
                    alert_level, alert_name, fire_source, hrr_kw,
                    rx_timestamp, sender_timestamp, seq_num, comm_mode,
                    packet_valid, packet_error, lora_connected, video_connected
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                ts, mode, scenario,
                sensors.get("ch4_pct"), ch4_f.get("30s"), ch4_f.get("60s"), ch4_f.get("120s"), ch4_f.get("trend"),
                sensors.get("co_ppm"), co_f.get("30s"), co_f.get("60s"), co_f.get("120s"), co_f.get("trend"),
                sensors.get("smoke_obs"), sensors.get("temp_c"), sensors.get("humidity_pct"), sensors.get("pressure_hpa"),
                hazard.get("alert_level", 0), hazard.get("alert_name", "NORMAL"),
                fire.get("source", "Normal Baseline"), fire.get("hrr_kw", 0.0),
                rx_ts, sender_ts, seq_num, comm_mode,
                packet_valid, packet_error, lora_conn, video_conn
            ))
            conn.commit()
            return True
        finally:
            conn.close()

    def log_communication_event(
        self,
        rx_timestamp: float,
        comm_mode: str,
        packet_valid: bool,
        seq_num: Optional[int] = None,
        error_message: Optional[str] = None,
        raw_payload: Optional[str] = None,
    ) -> None:
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO communication_events (
                    rx_timestamp, comm_mode, packet_valid, seq_num, error_message, raw_payload
                ) VALUES (?, ?, ?, ?, ?, ?)
            """, (rx_timestamp, comm_mode, 1 if packet_valid else 0, seq_num, error_message, raw_payload))
            conn.commit()
        finally:
            conn.close()

    def get_recent_history(self, limit: int = 60) -> List[Dict[str, Any]]:
        """Returns the most recent N telemetry records in chronological order."""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM telemetry_records
                ORDER BY timestamp DESC
                LIMIT ?
            """, (limit,))
            rows = cursor.fetchall()
            return [dict(r) for r in reversed(rows)]
        finally:
            conn.close()

    def get_summary_stats(self) -> Dict[str, Any]:
        """Calculates summary statistics across all recorded telemetry."""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT 
                    COUNT(*) as total_records,
                    MIN(timestamp) as start_time,
                    MAX(timestamp) as end_time,
                    MAX(ch4_actual) as max_ch4,
                    AVG(ch4_actual) as avg_ch4,
                    MAX(co_actual) as max_co,
                    AVG(co_actual) as avg_co,
                    MAX(hrr_kw) as max_hrr,
                    MAX(alert_level) as peak_alert_level
                FROM telemetry_records
            """)
            row = cursor.fetchone()
            return dict(row) if row else {}
        finally:
            conn.close()


# Global database instance
db = TelemetryDatabase()
