"""
Robo Rover — LoRa Telemetry Packet Validator
Validates parsed sensor ranges, duplicate/lost sequence numbers,
and sender timestamp freshness without fabricating missing measurements.
"""

from dataclasses import dataclass
import time
from typing import Any, Dict, Optional, Tuple
import config
from communication.packet_parser import ParseResult


# Physical plausibility limits (min, max)
SENSOR_BOUNDS: Dict[str, Tuple[float, float]] = {
    "mq2_raw": (0, 4095),
    "mq4_raw": (0, 4095),
    "mq7_raw": (0, 4095),
    "ch4_pct": (0.0, 100.0),
    "co_ppm": (0.0, 10000.0),
    "smoke_obs": (0.0, 1.0),
    "temp_c": (-50.0, 150.0),
    "humidity_pct": (0.0, 100.0),
    "pressure_hpa": (300.0, 1300.0),
    "battery_v": (0.0, 30.0),
}

CORE_SENSOR_KEYS = (
    "mq2_raw", "mq4_raw", "mq7_raw",
    "ch4_pct", "co_ppm", "smoke_obs",
    "temp_c", "humidity_pct", "pressure_hpa",
)


@dataclass
class ValidationResult:
    valid: bool
    duplicate: bool = False
    lost_delta: int = 0
    error: Optional[str] = None


class PacketValidator:
    """Stateful validator tracking sequence continuity and rejecting corrupted/stale packets."""

    def __init__(self, max_packet_age_s: float = config.LORA_MAX_PACKET_AGE_S):
        self.max_packet_age_s = max_packet_age_s
        self.last_seq_num: Optional[int] = None

    def reset(self) -> None:
        self.last_seq_num = None

    def validate(self, parsed: ParseResult, rx_time: Optional[float] = None) -> ValidationResult:
        now = rx_time if rx_time is not None else time.time()

        if parsed.status != "VALID":
            return ValidationResult(valid=False, error=parsed.error or "PARSE_FAILED")

        # Require at least one valid core sensor value
        has_sensor = any(parsed.sensors.get(k) is not None for k in CORE_SENSOR_KEYS)
        if not has_sensor:
            return ValidationResult(valid=False, error="NO_SENSOR_MEASUREMENTS")

        # Validate physical bounds
        for key, (low, high) in SENSOR_BOUNDS.items():
            val = parsed.sensors.get(key)
            if val is not None and (val < low or val > high):
                return ValidationResult(
                    valid=False,
                    error=f"OUT_OF_RANGE_{key.upper()}: {val} not in [{low}, {high}]",
                )

        # Validate sender timestamp freshness if Unix epoch timestamp is present
        if parsed.sender_timestamp is not None and parsed.sender_timestamp >= 1_000_000_000:
            age = now - parsed.sender_timestamp
            if age > self.max_packet_age_s:
                return ValidationResult(
                    valid=False,
                    error=f"STALE_SENDER_TIMESTAMP: age={age:.1f}s > {self.max_packet_age_s:.1f}s",
                )

        # Sequence number duplicate & loss detection (only if seq_num provided)
        lost_delta = 0
        if parsed.seq_num is not None:
            if parsed.seq_num < 0:
                return ValidationResult(valid=False, error=f"INVALID_SEQ_NUM: {parsed.seq_num}")

            if self.last_seq_num is not None:
                if parsed.seq_num == self.last_seq_num:
                    return ValidationResult(
                        valid=False,
                        duplicate=True,
                        error=f"DUPLICATE_SEQ_NUM: {parsed.seq_num}",
                    )
                if parsed.seq_num > self.last_seq_num + 1:
                    lost_delta = parsed.seq_num - self.last_seq_num - 1
                elif parsed.seq_num < self.last_seq_num:
                    # Handle 16-bit wraparound vs rover reboot without negative counts
                    if self.last_seq_num > 65000 and parsed.seq_num < 500:
                        lost_delta = (65536 - self.last_seq_num) + parsed.seq_num - 1

            self.last_seq_num = parsed.seq_num

        return ValidationResult(valid=True, duplicate=False, lost_delta=lost_delta)
