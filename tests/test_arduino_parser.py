"""
Unit Tests for Arduino Mega USB Serial Parser & Electrical Gas Conversions
Verifies parsing of legacy strings, extended strings, JSON strings, and power-law formulas.
"""

import os
import sys
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from hardware.arduino_serial import ArduinoSerialService


class TestArduinoParser(unittest.TestCase):
    def setUp(self):
        self.service = ArduinoSerialService()

    def test_01_legacy_regex_line(self):
        """Parse original RoboRover format: 'MQ-2: 810 | MQ-4: 316 | MQ-7: 672'."""
        line = "MQ-2: 810 | MQ-4: 316 | MQ-7: 672"
        readings = self.service.parse_line(line)
        self.assertIsNotNone(readings)
        self.assertEqual(readings["mq2_raw"], 810)
        self.assertEqual(readings["mq4_raw"], 316)
        self.assertEqual(readings["mq7_raw"], 672)

        # Physical units calculated
        self.assertGreater(readings["ch4_pct"], 0.0)
        self.assertGreater(readings["co_ppm"], 0.0)
        self.assertGreaterEqual(readings["smoke_obs"], 0.0)

        # Unwired sensors remain None
        self.assertIsNone(readings["temp_c"])
        self.assertIsNone(readings["humidity_pct"])
        self.assertIsNone(readings["pressure_hpa"])

    def test_02_extended_line_with_env(self):
        """Parse extended format with temperature and humidity."""
        line = "MQ-2: 450 | MQ-4: 210 | MQ-7: 150 | TEMP: 28.5 | HUM: 62.0 | PRESS: 1014.2"
        readings = self.service.parse_line(line)
        self.assertIsNotNone(readings)
        self.assertEqual(readings["temp_c"], 28.5)
        self.assertEqual(readings["humidity_pct"], 62.0)
        self.assertEqual(readings["pressure_hpa"], 1014.2)

    def test_03_json_line(self):
        """Parse JSON formatted serial output."""
        line = '{"mq2": 500, "mq4": 250, "mq7": 180, "temp": 26.5, "hum": 55.0, "batt": 12.4}'
        readings = self.service.parse_line(line)
        self.assertIsNotNone(readings)
        self.assertEqual(readings["mq2_raw"], 500)
        self.assertEqual(readings["temp_c"], 26.5)
        self.assertEqual(readings["battery_v"], 12.4)

    def test_04_corrupted_lines(self):
        """Malformed or noise lines return None cleanly without crashing."""
        self.assertIsNone(self.service.parse_line(""))
        self.assertIsNone(self.service.parse_line("--- SERIAL INITIALIZING ---"))
        self.assertIsNone(self.service.parse_line("$$## corrupted byte noise @@"))


if __name__ == "__main__":
    unittest.main()
