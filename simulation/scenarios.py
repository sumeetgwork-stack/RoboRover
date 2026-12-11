"""
Robo Rover — Simulation Scenarios Definition
Defines the 5 mandatory testing scenarios:
  1. normal: Baseline safe underground coal mine environment.
  2. rising_methane: Progressive methane gas release breaching 1.0% (Warning) and 1.5% (Critical Cut-Off).
  3. rising_co: Carbon monoxide surge breaching 35 ppm (OSHA Warning) and 50 ppm (Evacuation Alarm).
  4. fire: Evolving smoldering coal fire with heavy smoke, rising CO/CO2, thermal surge, and high HRR.
  5. disconnected: Hardware communication failure / missing sensor signals.
"""

import math
from typing import Dict, Any


def get_scenario_reading(scenario: str, step: int) -> Dict[str, Any]:
    """
    Returns sensor readings for the specified scenario at time step 'step' (each step = 5 seconds).
    """
    scenario = (scenario or "normal").lower()

    if scenario == "disconnected":
        # Disconnected scenario: All hardware sensors report None / unavailable
        return {
            "mq2_raw": None,
            "mq4_raw": None,
            "mq7_raw": None,
            "ch4_pct": None,
            "co_ppm": None,
            "smoke_obs": None,
            "temp_c": None,
            "humidity_pct": None,
            "pressure_hpa": None,
            "battery_v": 11.8,
            "co2_ppm": 400.0,
            "airflow_ms": 1.3
        }

    elif scenario == "rising_methane":
        # Baseline for first 3 cycles, then climbs steadily past 1.0% and 1.6%
        if step < 4:
            ch4 = 0.20 + (step * 0.02)
        else:
            # Ramps up +0.08% every 5s
            ch4 = min(2.40, 0.28 + ((step - 3) * 0.085))

        co = 2.0 + (math.sin(step * 0.2) * 0.5)
        smoke = 0.03
        temp = 23.0 + (step * 0.05)
        hum = 55.0
        press = 1013.2

        raw_mq4 = int(min(1023, 200 + (ch4 * 350)))
        raw_mq7 = int(min(1023, 100 + (co * 2)))
        raw_mq2 = int(min(1023, 150 + (smoke * 400)))

        return {
            "mq2_raw": raw_mq2,
            "mq4_raw": raw_mq4,
            "mq7_raw": raw_mq7,
            "ch4_pct": round(ch4, 3),
            "co_ppm": round(co, 1),
            "smoke_obs": round(smoke, 3),
            "temp_c": round(temp, 1),
            "humidity_pct": round(hum, 1),
            "pressure_hpa": round(press, 1),
            "battery_v": 12.1,
            "co2_ppm": 420.0,
            "airflow_ms": 1.25
        }

    elif scenario == "rising_co":
        # Baseline for 3 cycles, then CO builds up rapidly past 35 ppm (Warning) and 50 ppm (Alarm)
        if step < 4:
            co = 4.0 + (step * 1.5)
        else:
            co = min(120.0, 10.0 + ((step - 3) * 4.5))

        ch4 = 0.18 + (math.sin(step * 0.15) * 0.02)
        smoke = min(0.60, 0.04 + (step * 0.015))
        temp = 24.0 + (step * 0.1)
        hum = 58.0
        press = 1012.8

        raw_mq4 = int(min(1023, 200 + (ch4 * 350)))
        raw_mq7 = int(min(1023, 120 + (co * 6)))
        raw_mq2 = int(min(1023, 160 + (smoke * 500)))

        return {
            "mq2_raw": raw_mq2,
            "mq4_raw": raw_mq4,
            "mq7_raw": raw_mq7,
            "ch4_pct": round(ch4, 3),
            "co_ppm": round(co, 1),
            "smoke_obs": round(smoke, 3),
            "temp_c": round(temp, 1),
            "humidity_pct": round(hum, 1),
            "pressure_hpa": round(press, 1),
            "battery_v": 12.0,
            "co2_ppm": round(400.0 + (co * 5.0), 1),
            "airflow_ms": 1.1
        }

    elif scenario == "fire":
        # Full Developing Coal Fire Event:
        # CO surges to >60 ppm, Smoke Obscuration rises to >0.70, CO2 rises, HRR climbs to >35 kW
        dt = max(0, step - 3)
        ch4 = 0.22 + (dt * 0.04)
        co = min(95.0, 6.0 + (dt * 5.5))
        smoke = min(0.85, 0.05 + (dt * 0.065))
        temp = min(48.0, 23.0 + (dt * 1.2))
        hum = max(30.0, 55.0 - (dt * 1.0))
        press = 1011.5

        raw_mq4 = int(min(1023, 220 + (ch4 * 300)))
        raw_mq7 = int(min(1023, 130 + (co * 7)))
        raw_mq2 = int(min(1023, 180 + (smoke * 700)))

        return {
            "mq2_raw": raw_mq2,
            "mq4_raw": raw_mq4,
            "mq7_raw": raw_mq7,
            "ch4_pct": round(ch4, 3),
            "co_ppm": round(co, 1),
            "smoke_obs": round(smoke, 3),
            "temp_c": round(temp, 1),
            "humidity_pct": round(hum, 1),
            "pressure_hpa": round(press, 1),
            "battery_v": 11.9,
            "co2_ppm": round(420.0 + (co * 12.0), 1),
            "airflow_ms": 1.3
        }

    else:
        # "normal" baseline
        ch4 = 0.12 + (math.sin(step * 0.3) * 0.03)
        co = 1.8 + (math.cos(step * 0.3) * 0.4)
        smoke = 0.02 + (math.sin(step * 0.2) * 0.005)
        temp = 22.5 + (math.sin(step * 0.1) * 0.5)
        hum = 52.0 + (math.cos(step * 0.1) * 2.0)
        press = 1013.25 + (math.sin(step * 0.05) * 0.8)

        raw_mq4 = 185 + int(ch4 * 250)
        raw_mq7 = 85 + int(co * 4)
        raw_mq2 = 140 + int(smoke * 300)

        return {
            "mq2_raw": raw_mq2,
            "mq4_raw": raw_mq4,
            "mq7_raw": raw_mq7,
            "ch4_pct": round(ch4, 3),
            "co_ppm": round(co, 1),
            "smoke_obs": round(smoke, 3),
            "temp_c": round(temp, 1),
            "humidity_pct": round(hum, 1),
            "pressure_hpa": round(press, 1),
            "battery_v": 12.2,
            "co2_ppm": 410.0,
            "airflow_ms": 1.3
        }
