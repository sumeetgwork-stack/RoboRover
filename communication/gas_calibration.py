"""
Shared MQ-series ADC-to-physical gas concentration conversion using R0 calibration.
"""

import json
from typing import Dict, Tuple
import config


def load_r0_calibration() -> Tuple[float, float, float]:
    """Loads R0 resistance baselines (kOhms) for MQ-2, MQ-4, MQ-7."""
    r0_mq2, r0_mq4, r0_mq7 = 0.82, 4.55, 4.25
    if config.CALIBRATION_FILE.exists():
        try:
            with open(config.CALIBRATION_FILE, "r", encoding="utf-8") as f:
                cal = json.load(f)
                r0_mq2 = float(cal.get("R0_MQ2", r0_mq2))
                r0_mq4 = float(cal.get("R0_MQ4", r0_mq4))
                r0_mq7 = float(cal.get("R0_MQ7", r0_mq7))
        except Exception as exc:
            print(f"[GasCalibration] Calibration load warning: {exc}")
    return r0_mq2, r0_mq4, r0_mq7


def raw_to_physical_gas(
    raw_mq2: int,
    raw_mq4: int,
    raw_mq7: int,
    r0_mq2: float,
    r0_mq4: float,
    r0_mq7: float,
) -> Dict[str, float]:
    """Converts 10-bit raw ADC readings (0-1023) to ch4_pct, co_ppm, and smoke_obs."""
    v_mq2 = max(0.01, min(4.99, (raw_mq2 / 1023.0) * config.VCC))
    v_mq4 = max(0.01, min(4.99, (raw_mq4 / 1023.0) * config.VCC))
    v_mq7 = max(0.01, min(4.99, (raw_mq7 / 1023.0) * config.VCC))

    rs_mq2 = config.RL_MQ2 * (config.VCC - v_mq2) / v_mq2
    rs_mq4 = config.RL_MQ4 * (config.VCC - v_mq4) / v_mq4
    rs_mq7 = config.RL_MQ7 * (config.VCC - v_mq7) / v_mq7

    ratio_mq2 = rs_mq2 / max(0.01, r0_mq2)
    ratio_mq4 = rs_mq4 / max(0.01, r0_mq4)
    ratio_mq7 = rs_mq7 / max(0.01, r0_mq7)

    ppm_ch4 = config.MQ4_CURVE_A * (ratio_mq4 ** config.MQ4_CURVE_B) if ratio_mq4 > 0.05 else 50000.0
    ch4_pct = round(max(0.0, min(5.0, ppm_ch4 / 10000.0)), 3)

    ppm_co = config.MQ7_CURVE_A * (ratio_mq7 ** config.MQ7_CURVE_B) if ratio_mq7 > 0.05 else 1000.0
    co_ppm = round(max(0.0, min(1000.0, ppm_co)), 1)

    smoke_obs = round(max(0.0, min(1.0, 1.0 - (ratio_mq2 / config.CLEAN_AIR_RATIO_MQ2))), 3)

    return {
        "ch4_pct": ch4_pct,
        "co_ppm": co_ppm,
        "smoke_obs": smoke_obs,
    }
