"""
Robo Rover — LoRa Telemetry Packet Parser
Decodes incoming telemetry lines bridged from the E220-400T30D LoRa receiver via ESP32 Wi-Fi.
Supports:
  1. Configurable CSV packets (with optional *XX XOR checksum suffix)
  2. JSON packets (matching RoboRover Arduino/LoRa keys)
  3. Legacy pipe-delimited Arduino Mega lines (MQ-2: ... | MQ-4: ... | MQ-7: ...)
Never fabricates missing sensor values: unavailable measurements remain None.
"""

from dataclasses import dataclass, field
import json
import math
import re
from typing import Any, Dict, List, Optional, Sequence
import config
from communication.gas_calibration import load_r0_calibration, raw_to_physical_gas


# Canonical field aliases -> (target_group, canonical_key, value_type)
FIELD_SPECS = {
    "seq": ("meta", "seq_num", int),
    "seq_num": ("meta", "seq_num", int),
    "ts": ("meta", "sender_timestamp", float),
    "ts_ms": ("meta", "sender_uptime_ms", float),
    "timestamp": ("meta", "sender_timestamp", float),
    "tag": ("ignore", "tag", str),
    "subtype": ("ignore", "subtype", str),
    "aux1": ("extras", "aux1", float),
    "aux2": ("extras", "aux2", float),
    "id": ("meta", "rover_id", str),
    "rover_id": ("meta", "rover_id", str),
    "mq2": ("sensors", "mq2_raw", int),
    "mq2_raw": ("sensors", "mq2_raw", int),
    "mq4": ("sensors", "mq4_raw", int),
    "mq4_raw": ("sensors", "mq4_raw", int),
    "mq7": ("sensors", "mq7_raw", int),
    "mq7_raw": ("sensors", "mq7_raw", int),
    "ch4_pct": ("sensors", "ch4_pct", float),
    "ch4": ("sensors", "ch4_pct", float),
    "co_ppm": ("sensors", "co_ppm", float),
    "co": ("sensors", "co_ppm", float),
    "smoke_obs": ("sensors", "smoke_obs", float),
    "smoke": ("sensors", "smoke_obs", float),
    "temp": ("sensors", "temp_c", float),
    "temp_c": ("sensors", "temp_c", float),
    "temperature": ("sensors", "temp_c", float),
    "hum": ("sensors", "humidity_pct", float),
    "humidity": ("sensors", "humidity_pct", float),
    "humidity_pct": ("sensors", "humidity_pct", float),
    "press": ("sensors", "pressure_hpa", float),
    "pressure": ("sensors", "pressure_hpa", float),
    "pressure_hpa": ("sensors", "pressure_hpa", float),
    "batt": ("sensors", "battery_v", float),
    "battery": ("sensors", "battery_v", float),
    "battery_v": ("sensors", "battery_v", float),
    "enc_l": ("encoder", "left_ticks", int),
    "encoder_left": ("encoder", "left_ticks", int),
    "left_ticks": ("encoder", "left_ticks", int),
    "enc_r": ("encoder", "right_ticks", int),
    "encoder_right": ("encoder", "right_ticks", int),
    "right_ticks": ("encoder", "right_ticks", int),
    "dist": ("encoder", "dist", float),
    "speed": ("encoder", "speed", float),
    "heading": ("encoder", "heading", float),
    "u_front": ("ultrasonic", "front", float),
    "u_left": ("ultrasonic", "left", float),
    "u_right": ("ultrasonic", "right", float),
    "u_rear": ("ultrasonic", "rear", float),
    "ch4_30": ("forecasts_ch4", "30s", float),
    "ch4_60": ("forecasts_ch4", "60s", float),
    "ch4_120": ("forecasts_ch4", "120s", float),
    "ch4_trend": ("forecasts_ch4", "trend", str),
    "co_30": ("forecasts_co", "30s", float),
    "co_60": ("forecasts_co", "60s", float),
    "co_120": ("forecasts_co", "120s", float),
    "co_trend": ("forecasts_co", "trend", str),
    "alert": ("hazard", "alert_level", int),
    "fire": ("hazard", "fire_source", str),
    "hrr": ("hazard", "hrr_kw", float),
}

# Prefixes reserved for joystick / control / ESP32 status lines (ignored without error)
IGNORED_PREFIXES = (
    "CMD:",
    "JOY:",
    "CTRL:",
    "[ESP32]",
    "---",
    "ESP-NOW",
    "OPERATOR ",
    "ROVER ",
    "ERROR:",
)

OPERATOR_PREFIX = "PI DATA FROM ROVER:"


@dataclass
class ParseResult:
    status: str  # "VALID" | "INVALID" | "IGNORED"
    packet_format: str = "unknown"
    sensors: Dict[str, Any] = field(default_factory=dict)
    encoder: Dict[str, Any] = field(default_factory=dict)
    ultrasonic: Dict[str, Any] = field(default_factory=dict)
    forecasts: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    hazard: Dict[str, Any] = field(default_factory=dict)
    extras: Dict[str, Any] = field(default_factory=dict)
    seq_num: Optional[int] = None
    sender_timestamp: Optional[float] = None
    rover_id: Optional[str] = None
    error: Optional[str] = None
    raw_line: str = ""


class PacketParser:
    """Thread-safe stateless parser for incoming LoRa telemetry lines."""

    LEGACY_GAS_RE = re.compile(
        r"MQ-2:\s*(-?\d+)\s*\|\s*MQ-4:\s*(-?\d+)\s*\|\s*MQ-7:\s*(-?\d+)",
        re.IGNORECASE,
    )
    LEGACY_TAGS = {
        "TEMP": ("sensors", "temp_c", float),
        "HUM": ("sensors", "humidity_pct", float),
        "PRESS": ("sensors", "pressure_hpa", float),
        "BATT": ("sensors", "battery_v", float),
        "SEQ": ("meta", "seq_num", int),
        "TS": ("meta", "sender_timestamp", float),
        "ENC_L": ("encoder", "left_ticks", int),
        "ENC_R": ("encoder", "right_ticks", int),
    }

    def __init__(
        self,
        csv_fields: Optional[Sequence[str]] = None,
        delimiter: str = config.LORA_PACKET_DELIMITER,
    ):
        self.csv_fields = list(csv_fields) if csv_fields is not None else list(config.LORA_CSV_FIELDS)
        self.delimiter = delimiter
        self.r0_mq2, self.r0_mq4, self.r0_mq7 = load_r0_calibration()

    @staticmethod
    def _is_missing(token: str) -> bool:
        return token.strip().lower() in config.LORA_MISSING_TOKENS

    @staticmethod
    def _cast_value(raw_val: Any, target_type: type) -> Any:
        if raw_val is None or isinstance(raw_val, bool):
            raise ValueError("Invalid numeric value")
        if target_type is str:
            val = str(raw_val).strip()
            return val if val else None
        if target_type is int:
            if isinstance(raw_val, float):
                if not math.isfinite(raw_val) or not raw_val.is_integer():
                    raise ValueError(f"Expected integer, got {raw_val}")
                return int(raw_val)
            text = str(raw_val).strip()
            if "." in text:
                fval = float(text)
                if not math.isfinite(fval) or not fval.is_integer():
                    raise ValueError(f"Expected integer, got {text}")
                return int(fval)
            return int(text)
        fval = float(str(raw_val).strip())
        if not math.isfinite(fval):
            raise ValueError(f"Non-finite float: {raw_val}")
        return fval

    @staticmethod
    def _verify_xor_checksum(payload: str, checksum_hex: str) -> bool:
        try:
            expected = int(checksum_hex.strip(), 16)
        except ValueError:
            return False
        calc = 0
        for byte in payload.encode("utf-8", errors="ignore"):
            calc ^= byte
        return calc == expected

    def _populate_derived_gas(self, sensors: Dict[str, Any]) -> None:
        mq2 = sensors.get("mq2_raw")
        mq4 = sensors.get("mq4_raw")
        mq7 = sensors.get("mq7_raw")
        if mq2 is not None and mq4 is not None and mq7 is not None:
            if 0 <= mq2 <= 1023 and 0 <= mq4 <= 1023 and 0 <= mq7 <= 1023:
                phys = raw_to_physical_gas(
                    mq2, mq4, mq7,
                    self.r0_mq2, self.r0_mq4, self.r0_mq7,
                )
                sensors.setdefault("ch4_pct", phys["ch4_pct"])
                sensors.setdefault("co_ppm", phys["co_ppm"])
                sensors.setdefault("smoke_obs", phys["smoke_obs"])

    def _assign_field(self, result: ParseResult, field_name: str, raw_val: Any) -> None:
        spec = FIELD_SPECS.get(field_name.lower())
        if spec is None:
            return
        group, canonical, typ = spec
        if isinstance(raw_val, str) and self._is_missing(raw_val):
            return
        if raw_val is None:
            return
        val = self._cast_value(raw_val, typ)
        if group == "ignore":
            return
        if group == "meta":
            if canonical == "sender_uptime_ms":
                result.sender_timestamp = float(val) / 1000.0
                result.extras["uptime_ms"] = val
            else:
                setattr(result, canonical, val)
        elif group == "extras":
            result.extras[canonical] = val
        elif group == "sensors":
            result.sensors[canonical] = val
        elif group == "encoder":
            result.encoder[canonical] = val
        elif group == "ultrasonic":
            result.ultrasonic[canonical] = val
        elif group == "forecasts_ch4":
            result.forecasts.setdefault("methane", {})[canonical] = val
        elif group == "forecasts_co":
            result.forecasts.setdefault("co", {})[canonical] = val
        elif group == "hazard":
            result.hazard[canonical] = val

    def parse(self, raw_line: str) -> ParseResult:
        if raw_line is None:
            return ParseResult(status="INVALID", error="EMPTY_PACKET", raw_line="")
        line = raw_line.strip()
        if not line:
            return ParseResult(status="INVALID", error="EMPTY_PACKET", raw_line=raw_line)

        upper = line.upper()
        if upper.startswith(OPERATOR_PREFIX):
            line = line[len(OPERATOR_PREFIX):].strip()
            if not line:
                return ParseResult(status="INVALID", error="EMPTY_PACKET", raw_line=raw_line)
            upper = line.upper()

        if any(upper.startswith(prefix) for prefix in IGNORED_PREFIXES):
            return ParseResult(status="IGNORED", packet_format="control_or_log", raw_line=line)

        # Strip optional AT+RCV / +RCV=<addr>,<len>,<payload>,<rssi>,<snr> wrapper if present
        if upper.startswith("+RCV="):
            parts = line[5:].split(",", 2)
            if len(parts) < 3:
                return ParseResult(status="INVALID", error="MALFORMED_RCV_FRAME", raw_line=line)
            # Remainder may end with ,<rssi>,<snr>
            body_and_tail = parts[2]
            tail_parts = body_and_tail.rsplit(",", 2)
            if len(tail_parts) == 3 and tail_parts[1].lstrip("-").isdigit() and tail_parts[2].lstrip("-").isdigit():
                line = tail_parts[0].strip()
            else:
                line = body_and_tail.strip()

        # 1. JSON format
        if line.startswith("{") and line.endswith("}"):
            return self._parse_json(line)

        # 2. Legacy Arduino pipe format ("MQ-2: ... | MQ-4: ... | MQ-7: ...")
        if self.LEGACY_GAS_RE.search(line):
            return self._parse_legacy(line)

        # 3. CSV format (supports PI,SENS / PI,PRED / PI,DATA schemas + generic LORA_CSV_FIELDS)
        if self.delimiter in line:
            upper_line = line.upper()
            if upper_line.startswith("PI,SENS,"):
                return self._parse_csv(line, field_schema=config.PI_SENS_FIELDS, fmt_name="pi_sens")
            if upper_line.startswith("PI,PRED,"):
                return self._parse_csv(line, field_schema=config.PI_PRED_FIELDS, fmt_name="pi_pred")
            if upper_line.startswith("PI,DATA,"):
                return self._parse_csv(line, field_schema=config.PI_DATA_FIELDS, fmt_name="pi_data")
            return self._parse_csv(line)

        return ParseResult(status="INVALID", error="UNRECOGNIZED_PACKET_FORMAT", raw_line=line)

    def _parse_json(self, line: str) -> ParseResult:
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            return ParseResult(status="INVALID", packet_format="json", error=f"JSON_DECODE_ERROR: {exc}", raw_line=line)

        if not isinstance(data, dict):
            return ParseResult(status="INVALID", packet_format="json", error="JSON_NOT_OBJECT", raw_line=line)

        # Optional checksum validation if 'chk' key is present (matches SensorSimulator/LoRaPayloadFormatter style)
        if "chk" in data:
            provided_chk = data.get("chk")
            payload_copy = {k: v for k, v in data.items() if k != "chk"}
            calc_chk = sum(json.dumps(payload_copy, separators=(",", ":")).encode("utf-8")) % 256
            if provided_chk != calc_chk:
                return ParseResult(status="INVALID", packet_format="json", error="CHECKSUM_MISMATCH", raw_line=line)

        result = ParseResult(status="VALID", packet_format="json", raw_line=line)
        try:
            for key, val in data.items():
                if key == "chk":
                    continue
                self._assign_field(result, key, val)
        except ValueError as exc:
            return ParseResult(status="INVALID", packet_format="json", error=f"INVALID_FIELD_VALUE: {exc}", raw_line=line)

        self._populate_derived_gas(result.sensors)
        return result

    def _parse_legacy(self, line: str) -> ParseResult:
        match = self.LEGACY_GAS_RE.search(line)
        result = ParseResult(status="VALID", packet_format="legacy", raw_line=line)
        try:
            result.sensors["mq2_raw"] = int(match.group(1))
            result.sensors["mq4_raw"] = int(match.group(2))
            result.sensors["mq7_raw"] = int(match.group(3))

            for tag, (group, canonical, typ) in self.LEGACY_TAGS.items():
                tag_match = re.search(rf"\b{tag}\s*:\s*([^\s|]+)", line, re.IGNORECASE)
                if tag_match:
                    raw_tok = tag_match.group(1)
                    if not self._is_missing(raw_tok):
                        val = self._cast_value(raw_tok, typ)
                        if group == "meta":
                            setattr(result, canonical, val)
                        elif group == "sensors":
                            result.sensors[canonical] = val
                        elif group == "encoder":
                            result.encoder[canonical] = val
        except ValueError as exc:
            return ParseResult(status="INVALID", packet_format="legacy", error=f"INVALID_FIELD_VALUE: {exc}", raw_line=line)

        self._populate_derived_gas(result.sensors)
        return result

    def _parse_csv(
        self,
        line: str,
        field_schema: Optional[Sequence[str]] = None,
        fmt_name: str = "csv",
    ) -> ParseResult:
        schema = list(field_schema) if field_schema is not None else self.csv_fields
        payload = line
        if "*" in line:
            body, chk_hex = line.rsplit("*", 1)
            if len(chk_hex) in (1, 2) and all(c in "0123456789abcdefABCDEF" for c in chk_hex):
                if not self._verify_xor_checksum(body, chk_hex):
                    return ParseResult(status="INVALID", packet_format=fmt_name, error="CHECKSUM_MISMATCH", raw_line=line)
                payload = body

        tokens = [t.strip() for t in payload.split(self.delimiter)]
        if len(tokens) < len(schema):
            return ParseResult(
                status="INVALID",
                packet_format=fmt_name,
                error=f"MISSING_FIELDS: expected {len(schema)}, got {len(tokens)}",
                raw_line=line,
            )
        if len(tokens) > len(schema):
            return ParseResult(
                status="INVALID",
                packet_format=fmt_name,
                error=f"EXTRA_FIELDS: expected {len(schema)}, got {len(tokens)}",
                raw_line=line,
            )

        result = ParseResult(status="VALID", packet_format=fmt_name, raw_line=line)
        try:
            for field_name, tok in zip(schema, tokens):
                self._assign_field(result, field_name, tok)
        except ValueError as exc:
            return ParseResult(status="INVALID", packet_format=fmt_name, error=f"INVALID_NUMERIC_VALUE: {exc}", raw_line=line)

        self._populate_derived_gas(result.sensors)
        return result
