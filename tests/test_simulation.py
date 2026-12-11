"""
Unit Tests for RoboRover Simulation Engine & Scenarios
Verifies that all 5 required simulation scenarios produce realistic cycles
and trigger expected statutory alerts and forecasts.
"""

import os
import sys
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from simulation.scenarios import get_scenario_reading
from ml.engine import IntegratedRescueEngine


class TestSimulationScenarios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = IntegratedRescueEngine()

    def test_01_normal_scenario(self):
        """Normal scenario produces safe baseline gas levels."""
        for step in range(1, 15):
            readings = get_scenario_reading("normal", step)
            self.assertIsNotNone(readings["ch4_pct"])
            self.assertLess(readings["ch4_pct"], 0.30)
            self.assertLess(readings["co_ppm"], 10.0)
            res = self.engine.evaluate_cycle(readings)

        # Alert level should be NORMAL (0)
        self.assertEqual(res["hazard_assessment"]["alert_level"], 0)

    def test_02_rising_methane_scenario(self):
        """Rising methane breaches warning and alarm thresholds."""
        engine = IntegratedRescueEngine()
        max_alert = 0
        for step in range(1, 20):
            readings = get_scenario_reading("rising_methane", step)
            res = engine.evaluate_cycle(readings)
            lvl = res["hazard_assessment"]["alert_level"]
            max_alert = max(max_alert, lvl)

        # Must reach at least AlertLevel.WARNING (2) or CRITICAL_ALARM (3)
        self.assertGreaterEqual(max_alert, 2)

    def test_03_rising_co_scenario(self):
        """Rising CO breaches OSHA warning (35 ppm) and evacuation alarm (50 ppm)."""
        engine = IntegratedRescueEngine()
        alarms_triggered = []
        for step in range(1, 20):
            readings = get_scenario_reading("rising_co", step)
            res = engine.evaluate_cycle(readings)
            if res["hazard_assessment"]["active_alarms"]:
                alarms_triggered.extend(res["hazard_assessment"]["active_alarms"])

        self.assertTrue(len(alarms_triggered) > 0)
        self.assertTrue(any("CO" in a for a in alarms_triggered))

    def test_04_fire_scenario(self):
        """Fire scenario produces elevated HRR, heavy smoke, and fire classification."""
        engine = IntegratedRescueEngine()
        for step in range(1, 18):
            readings = get_scenario_reading("fire", step)
            res = engine.evaluate_cycle(readings)

        fire_diag = res["fire_diagnosis"]
        self.assertGreater(fire_diag["hrr_kw"], 10.0)
        self.assertTrue("FIRE" in fire_diag["source"].upper() or "COAL" in fire_diag["source"].upper())

    def test_05_disconnected_scenario(self):
        """Disconnected scenario returns None for hardware sensors."""
        readings = get_scenario_reading("disconnected", step=5)
        self.assertIsNone(readings["ch4_pct"])
        self.assertIsNone(readings["co_ppm"])
        self.assertIsNone(readings["temp_c"])
        self.assertIsNone(readings["humidity_pct"])


if __name__ == "__main__":
    unittest.main()
