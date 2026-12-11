"""
Unit Tests for RoboRover Integrated ML Engine
Validates:
  - All 7 Joblib models load correctly
  - 12-sample rolling buffer behavior (WARMING_UP -> OPERATIONAL)
  - Multi-horizon forecasts (+30s, +60s, +120s) for CH4 and CO
  - NIOSH Fire Source Classifier and Heat Release Rate (HRR)
  - Statutory MSHA / OSHA rule enforcement and safety invariant
"""

import os
import sys
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from ml.engine import IntegratedRescueEngine
from ml.hazard_assessment import HazardAssessmentEngine, AlertLevel


class TestIntegratedRescueEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = IntegratedRescueEngine()

    def test_01_models_loaded(self):
        """Verify all 7 models are loaded and mapped."""
        self.assertTrue(self.engine.is_ready)
        self.assertEqual(set(self.engine.ch4_models.keys()), {'30s', '60s', '120s'})
        self.assertEqual(set(self.engine.co_models.keys()), {'30s', '60s', '120s'})
        self.assertIsNotNone(self.engine.fire_model)
        self.assertGreater(len(self.engine.fire_labels), 0)

    def test_02_rolling_buffer_warmup(self):
        """Verify rolling buffer requires 12 readings before transitioning from WARMING_UP to OPERATIONAL."""
        engine = IntegratedRescueEngine()
        self.assertFalse(engine.is_warmed_up())

        # Feed 11 samples
        for i in range(11):
            res = engine.evaluate_cycle({"ch4_pct": 0.15, "co_ppm": 2.0, "smoke_obs": 0.02})
            self.assertEqual(res["status"], "WARMING_UP")
            self.assertEqual(res["buffer_count"], i + 1)
            self.assertFalse(engine.is_warmed_up())

        # 12th sample triggers OPERATIONAL state
        res_12 = engine.evaluate_cycle({"ch4_pct": 0.16, "co_ppm": 2.1, "smoke_obs": 0.02})
        self.assertEqual(res_12["status"], "OPERATIONAL")
        self.assertEqual(res_12["buffer_count"], 12)
        self.assertTrue(engine.is_warmed_up())

    def test_03_multi_horizon_predictions(self):
        """Verify predictions are generated for +30s, +60s, and +120s."""
        engine = IntegratedRescueEngine()
        # Prime buffer with 12 normal samples
        for i in range(12):
            res = engine.evaluate_cycle({
                "ch4_pct": 0.20 + (i * 0.01),
                "co_ppm": 5.0 + (i * 0.5),
                "smoke_obs": 0.02,
                "co2_ppm": 410.0,
                "airflow_ms": 1.3
            })

        self.assertEqual(res["status"], "OPERATIONAL")
        forecasts = res["forecasts"]

        # Check Methane horizons
        self.assertIn("30s", forecasts["methane"])
        self.assertIn("60s", forecasts["methane"])
        self.assertIn("120s", forecasts["methane"])
        self.assertIn(forecasts["methane"]["trend"], ["RISING", "FALLING", "STABLE"])
        self.assertGreaterEqual(forecasts["methane"]["30s"], 0.0)

        # Check CO horizons
        self.assertIn("30s", forecasts["co"])
        self.assertIn("60s", forecasts["co"])
        self.assertIn("120s", forecasts["co"])
        self.assertIn(forecasts["co"]["trend"], ["RISING", "FALLING", "STABLE"])
        self.assertGreaterEqual(forecasts["co"]["30s"], 0.0)

    def test_04_fire_diagnostics_and_hrr(self):
        """Verify NIOSH Fire Source classification and Heat Release Rate estimation."""
        engine = IntegratedRescueEngine()
        for i in range(12):
            res = engine.evaluate_cycle({
                "ch4_pct": 0.30,
                "co_ppm": 55.0,  # Smoldering fire level
                "smoke_obs": 0.65,
                "co2_ppm": 950.0,
                "airflow_ms": 1.3
            })

        fire = res["fire_diagnosis"]
        self.assertIn(fire["source"], engine.fire_labels)
        self.assertGreater(fire["confidence"], 0.0)
        self.assertGreater(fire["hrr_kw"], 0.0)

    def test_05_safety_invariant_enforcement(self):
        """Verify that ML predictions can never suppress an active statutory alarm."""
        hazard_engine = HazardAssessmentEngine()
        # High actual gas (1.6% CH4 >= 1.5% MSHA cutoff)
        res = hazard_engine.evaluate(
            current_readings={"ch4_pct": 1.60, "co_ppm": 10.0},
            predictions_ch4={"30s": 0.8, "60s": 0.5, "120s": 0.4},  # Falling forecast
            trends_ch4={"60s": "FALLING"}
        )
        self.assertEqual(res.alert_level, AlertLevel.CRITICAL_ALARM)
        self.assertTrue(any("MANDATORY" in a.upper() or "ALARM" in a.upper() for a in res.active_alarms))


if __name__ == "__main__":
    unittest.main()
