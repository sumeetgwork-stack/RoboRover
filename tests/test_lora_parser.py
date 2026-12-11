"""
Unit Tests for LoRa Telemetry Packet Parser, Validator, and Partial Stream Framing
Covers valid CSV/JSON/legacy packets, missing/extra fields, invalid values,
corrupted checksums, joystick frame isolation, partial reads, duplicate/lost sequence
numbers, and stale sender timestamps.
"""

import os
import sys
import time
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from communication.packet_parser import PacketParser
from communication.packet_validator import PacketValidator
from communication.esp32_wifi_receiver import ESP32WiFiReceiver
from communication.operator_serial_receiver import OperatorSerialReceiver
from core.telemetry_state import TelemetryState


def xor_checksum(payload: str) -> str:
    val = 0
    for b in payload.encode("utf-8"):
        val ^= b
    return f"{val:02X}"


class TestLoRaPacketParserAndValidator(unittest.TestCase):
    def setUp(self):
        self.parser = PacketParser(
            csv_fields=["seq", "ts", "mq2", "mq4", "mq7", "temp", "hum", "press", "batt", "enc_l", "enc_r"]
        )
        self.validator = PacketValidator(max_packet_age_s=60.0)

    def test_01_valid_csv_packet_with_checksum(self):
        now = int(time.time())
        body = f"10,{now},450,210,150,28.5,65.2,1012.4,12.1,1250,1280"
        line = f"{body}*{xor_checksum(body)}"
        parsed = self.parser.parse(line)
        self.assertEqual(parsed.status, "VALID")
        self.assertEqual(parsed.seq_num, 10)
        self.assertEqual(parsed.sensors["mq2_raw"], 450)
        self.assertEqual(parsed.sensors["temp_c"], 28.5)
        self.assertEqual(parsed.encoder["left_ticks"], 1250)
        self.assertGreater(parsed.sensors["ch4_pct"], 0.0)

        res = self.validator.validate(parsed, rx_time=float(now) + 1.0)
        self.assertTrue(res.valid)
        self.assertEqual(res.lost_delta, 0)

    def test_02_missing_column_vs_missing_value_none(self):
        # Fewer columns than schema -> INVALID
        short_parsed = self.parser.parse("10,1700000000,450,210,150")
        self.assertEqual(short_parsed.status, "INVALID")
        self.assertIn("MISSING_FIELDS", short_parsed.error)

        # Correct column count with NA/blank missing sensor -> VALID, missing stays None (never 0)
        now = int(time.time())
        na_parsed = self.parser.parse(f"11,{now},450,210,150,NA,,1012.4,12.1,10,20")
        self.assertEqual(na_parsed.status, "VALID")
        self.assertNotIn("temp_c", na_parsed.sensors)
        self.assertNotIn("humidity_pct", na_parsed.sensors)

    def test_03_extra_fields_rejected(self):
        parsed = self.parser.parse("10,1700000000,450,210,150,28.5,65.2,1012.4,12.1,1250,1280,999")
        self.assertEqual(parsed.status, "INVALID")
        self.assertIn("EXTRA_FIELDS", parsed.error)

    def test_04_invalid_numeric_value_rejected(self):
        parsed = self.parser.parse("10,1700000000,450,BAD_NUM,150,28.5,65.2,1012.4,12.1,1250,1280")
        self.assertEqual(parsed.status, "INVALID")
        self.assertIn("INVALID_NUMERIC_VALUE", parsed.error)

    def test_05_empty_and_corrupted_packets_rejected(self):
        for bad in ("", "   ", "$$##CORRUPTED@@", "10,1700000000,450,210,150,28.5,65.2,1012.4,12.1,1,2*FF"):
            parsed = self.parser.parse(bad)
            self.assertEqual(parsed.status, "INVALID")

    def test_06_joystick_control_frames_ignored_safely(self):
        for cmd in ("CMD:FWD:120", "JOY:X=512,Y=512"):
            parsed = self.parser.parse(cmd)
            self.assertEqual(parsed.status, "IGNORED")

    def test_07_partial_tcp_reads_reconstructed(self):
        state = TelemetryState()
        rx = ESP32WiFiReceiver(telemetry_state=state, parser=self.parser, validator=PacketValidator())
        now = int(time.time())
        pkt1 = f"1,{now},420,200,140,25.0,55.0,1013.0,12.2,100,100\n".encode("utf-8")
        pkt2 = f"2,{now},430,205,145,25.1,55.1,1013.1,12.2,105,105\n".encode("utf-8")

        # Split across 3 chunks
        self.assertEqual(rx.feed_bytes(pkt1[:12], rx_time=float(now)), 0)
        self.assertEqual(rx.feed_bytes(pkt1[12:] + pkt2[:10], rx_time=float(now)), 1)
        self.assertEqual(rx.feed_bytes(pkt2[10:], rx_time=float(now)), 1)
        self.assertEqual(state.sensors["mq2_raw"], 430)
        self.assertEqual(state.communication["packets_valid"], 2)

    def test_08_duplicate_and_lost_sequence_numbers(self):
        now = int(time.time())
        p1 = self.parser.parse(f"5,{now},450,210,150,28.0,60.0,1012.0,12.1,1,1")
        r1 = self.validator.validate(p1, rx_time=float(now))
        self.assertTrue(r1.valid)

        # Duplicate seq=5
        p_dup = self.parser.parse(f"5,{now},450,210,150,28.0,60.0,1012.0,12.1,1,1")
        r_dup = self.validator.validate(p_dup, rx_time=float(now))
        self.assertFalse(r_dup.valid)
        self.assertTrue(r_dup.duplicate)

        # Gap: 5 -> 8 means packets 6 and 7 lost (lost_delta=2)
        p_gap = self.parser.parse(f"8,{now},455,215,155,28.1,60.0,1012.0,12.1,2,2")
        r_gap = self.validator.validate(p_gap, rx_time=float(now))
        self.assertTrue(r_gap.valid)
        self.assertEqual(r_gap.lost_delta, 2)

    def test_09_stale_sender_timestamp_rejected(self):
        old_ts = int(time.time()) - 500
        parsed = self.parser.parse(f"1,{old_ts},450,210,150,28.0,60.0,1012.0,12.1,1,1")
        res = self.validator.validate(parsed, rx_time=time.time())
        self.assertFalse(res.valid)
        self.assertIn("STALE_SENDER_TIMESTAMP", res.error)

    def test_10_rpi_live_plus_predicted_json_packet(self):
        from rover.rover_service import build_final_lora_packet
        readings = {
            "mq2_raw": 450, "mq4_raw": 210, "mq7_raw": 150,
            "temp_c": 25.0, "humidity_pct": 55.0, "pressure_hpa": 1013.0, "battery_v": 12.1,
        }
        ml_res = {
            "forecasts": {
                "methane": {"30s": 0.21, "60s": 0.23, "120s": 0.25},
                "co": {"30s": 3.5, "60s": 4.0, "120s": 4.5},
            },
            "hazard_assessment": {"alert_level": 0},
            "fire_diagnosis": {"hrr_kw": 0.0},
        }
        pkt = build_final_lora_packet(7, readings, ml_res, pkt_format="JSON")
        self.assertLess(len(pkt.encode("utf-8")), 220)
        parsed = self.parser.parse(pkt)
        self.assertEqual(parsed.status, "VALID")
        self.assertEqual(parsed.seq_num, 7)
        self.assertEqual(parsed.sensors["mq2_raw"], 450)
        self.assertAlmostEqual(parsed.forecasts["methane"]["60s"], 0.23)
        self.assertAlmostEqual(parsed.forecasts["co"]["120s"], 4.5)

    def test_11_operator_esp32_pi_sens_and_espnow_logs(self):
        state = TelemetryState()
        op = OperatorSerialReceiver(telemetry_state=state, parser=self.parser, validator=PacketValidator())
        sample_stream = (
            b"ESP-NOW CMD #2594: 1796,1861,1843,1856\r\n"
            b"ESP-NOW CMD #2597: 1791,1863,1843,1867\r\n"
            b"PI DATA FROM ROVER: PI,SENS,144,290700,479,351,275,30.40,67.70,9.1250,20.41,0\r\n"
            b"ESP-NOW CMD #2598: 1808,1863,1855,1856\r\n"
        )
        valid_count = op.feed_bytes(sample_stream, rx_time=1700000000.0)
        self.assertEqual(valid_count, 1)
        self.assertEqual(state.sensors["mq2_raw"], 479)
        self.assertEqual(state.sensors["mq4_raw"], 351)
        self.assertEqual(state.sensors["mq7_raw"], 275)
        self.assertAlmostEqual(state.sensors["temp_c"], 30.40)
        self.assertAlmostEqual(state.sensors["humidity_pct"], 67.70)
        self.assertEqual(state.communication["last_seq_num"], 144)
        self.assertEqual(state.communication["invalid_packets"], 0)

    def test_12_pi_data_packet_fits_rover_esp32_limit(self):
        from rover.rover_service import build_final_lora_packet
        readings = {
            "mq2_raw": 479, "mq4_raw": 351, "mq7_raw": 275,
            "temp_c": 30.4, "humidity_pct": 67.7, "pressure_hpa": 1013.2, "battery_v": 12.1,
        }
        ml_res = {
            "forecasts": {
                "methane": {"30s": 0.21, "60s": 0.23, "120s": 0.25},
                "co": {"30s": 3.5, "60s": 4.0, "120s": 4.5},
            },
            "hazard_assessment": {"alert_level": 0},
            "fire_diagnosis": {"hrr_kw": 0.0},
        }
        pkt = build_final_lora_packet(144, readings, ml_res, pkt_format="PI_DATA")
        self.assertTrue(pkt.startswith("PI,DATA,"))
        self.assertLessEqual(len(pkt), 150)  # Matches MAX_PI_LINE = 150 in Rover_ESP_NOW_RX_LoRa_TX_CONFIGURED.ino
        parsed = self.parser.parse(pkt)
        self.assertEqual(parsed.status, "VALID")
        self.assertEqual(parsed.sensors["mq2_raw"], 479)
        self.assertAlmostEqual(parsed.forecasts["methane"]["30s"], 0.21)


if __name__ == "__main__":
    unittest.main()
