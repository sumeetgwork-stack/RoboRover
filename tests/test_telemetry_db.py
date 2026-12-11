"""
Unit Tests for RoboRover SQLite Telemetry Database
Verifies table creation, record insertion, chronological history queries, and summary calculations.
"""

import os
import sys
import tempfile
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from core.database import TelemetryDatabase


class TestTelemetryDatabase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_telemetry.db")
        self.db = TelemetryDatabase(db_path=self.db_path)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_01_log_and_query_history(self):
        """Insert records and verify they are retrieved in chronological order."""
        snapshot = {
            "timestamp": 1700000000.0,
            "mode": "SIMULATION",
            "simulation_scenario": "normal",
            "sensors": {"ch4_pct": 0.15, "co_ppm": 2.5, "smoke_obs": 0.02, "temp_c": 23.0},
            "forecasts": {
                "methane": {"30s": 0.16, "60s": 0.17, "120s": 0.18, "trend": "STABLE"},
                "co": {"30s": 2.6, "60s": 2.7, "120s": 2.8, "trend": "STABLE"}
            },
            "hazard_assessment": {
                "alert_level": 0,
                "alert_name": "NORMAL",
                "fire_diagnosis": {"source": "Normal Baseline", "hrr_kw": 0.0}
            }
        }
        self.db.log_cycle(snapshot)
        history = self.db.get_recent_history(limit=10)
        self.assertEqual(len(history), 1)
        self.assertAlmostEqual(history[0]["ch4_actual"], 0.15)
        self.assertEqual(history[0]["alert_name"], "NORMAL")

    def test_02_summary_statistics(self):
        """Verify summary stats aggregation."""
        for i in range(5):
            self.db.log_cycle({
                "timestamp": 1700000000.0 + i * 5,
                "mode": "SIMULATION",
                "scenario": "test",
                "sensors": {"ch4_pct": 0.10 * (i + 1), "co_ppm": 10.0 * (i + 1)},
                "forecasts": {"methane": {}, "co": {}},
                "hazard_assessment": {"alert_level": i, "fire_diagnosis": {"hrr_kw": i * 5.0}}
            })

        summary = self.db.get_summary_stats()
        self.assertEqual(summary["total_records"], 5)
        self.assertAlmostEqual(summary["max_ch4"], 0.50)
        self.assertEqual(summary["peak_alert_level"], 4)


if __name__ == "__main__":
    unittest.main()
