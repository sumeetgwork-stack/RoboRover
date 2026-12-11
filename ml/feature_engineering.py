"""
Robo Rover — Feature Engineering Pipeline
Preserves the exact feature engineering algorithms, rolling window statistics,
lag structures, and trend classifications from Mine_Rescue_Deploy_RPi5.
"""

import numpy as np
import pandas as pd
from typing import Dict, Any, List

SAMPLE_INTERVAL_SEC = 5
BUFFER_SIZE = 12  # 12 readings * 5s = 60s history

TREND_THRESHOLD_CH4 = 0.04  # > +0.04% is RISING, < -0.04% is FALLING
TREND_THRESHOLD_CO = 3.0    # > +3.0 ppm is RISING, < -3.0 ppm is FALLING


def classify_trend(current_val: float, predicted_val: float, threshold: float = 0.04) -> str:
    """Classifies gas trend into RISING, FALLING, or STABLE."""
    diff = predicted_val - current_val
    if diff > threshold:
        return "RISING"
    elif diff < -threshold:
        return "FALLING"
    else:
        return "STABLE"


def extract_methane_features(buffer_history: List[Dict[str, Any]], current_readings: Dict[str, float]) -> Dict[str, float]:
    """
    Computes exact lag, rolling statistical, slope, and interaction features
    for the 3 trained Methane XGBoost models (methane_30s, methane_60s, methane_120s).
    """
    df_buf = pd.DataFrame(buffer_history)
    ch4_curr = float(current_readings.get('ch4_pct', current_readings.get('MM264', 0.0)))
    air_curr = float(current_readings.get('airflow_ms', current_readings.get('AN311', 1.3)))

    ch4_series = None
    for col_cand in ['ch4_pct', 'MM264', 'ch4', 'CH4', 'methane']:
        if col_cand in df_buf.columns:
            ch4_series = df_buf[col_cand].dropna().values
            break

    if ch4_series is None or len(ch4_series) < BUFFER_SIZE:
        ch4_series = np.full(BUFFER_SIZE, ch4_curr)

    # Historical Lags:
    # index -1 = lag_0 (t0, current)
    # index -2 = lag_1 (t - 5s)
    # index -3 = lag_2 (t - 10s)
    # index -4 = lag_3 (t - 15s)
    # index -7 = lag_6 (t - 30s)
    # index 0  = lag_11 (t - 55s, 12th sample back)
    t0 = float(ch4_series[-1])
    t1 = float(ch4_series[-2])
    t2 = float(ch4_series[-3])
    t3 = float(ch4_series[-4])
    t6 = float(ch4_series[-7])
    t11 = float(ch4_series[0])

    roll_mean_60s = float(np.mean(ch4_series))
    roll_std_60s = float(np.std(ch4_series, ddof=1)) if len(ch4_series) > 1 else 0.0
    roll_min_60s = float(np.min(ch4_series))
    roll_max_60s = float(np.max(ch4_series))

    y_30s = ch4_series[-6:]
    roll_mean_30s = float(np.mean(y_30s))
    roll_std_30s = float(np.std(y_30s, ddof=1)) if len(y_30s) > 1 else 0.0

    diff_15s = float(t0 - t3)
    diff_30s = float(t0 - t6)
    diff_60s = float(t0 - t11)
    slope_30s = float(diff_30s / 30.0)
    slope_60s = float(diff_60s / 60.0)
    accel_30s = float(slope_30s - ((t6 - t11) / 30.0))

    # EWMA over 12 samples
    weights = np.exp(np.linspace(-1, 0, BUFFER_SIZE))
    weights /= weights.sum()
    ewma_60s = float(np.dot(weights, ch4_series))

    gas_vent_ratio = float(ch4_curr / max(abs(air_curr), 0.1))

    features = {
        'MM264_lag_0': t0,
        'MM264_lag_1': t1,
        'MM264_lag_2': t2,
        'MM264_lag_3': t3,
        'MM264_lag_6': t6,
        'MM264_lag_11': t11,
        'MM264_roll_mean_60s': roll_mean_60s,
        'MM264_roll_std_60s': roll_std_60s,
        'MM264_roll_min_60s': roll_min_60s,
        'MM264_roll_max_60s': roll_max_60s,
        'MM264_roll_mean_30s': roll_mean_30s,
        'MM264_roll_std_30s': roll_std_30s,
        'MM264_diff_15s': diff_15s,
        'MM264_diff_30s': diff_30s,
        'MM264_diff_60s': diff_60s,
        'MM264_slope_30s': slope_30s,
        'MM264_slope_60s': slope_60s,
        'MM264_accel_30s': accel_30s,
        'MM264_ewma_60s': ewma_60s,
        'gas_vent_ratio': gas_vent_ratio
    }

    # Auxiliary sensors (if present in readings)
    for aux in ['MM263', 'MM256', 'MM252', 'TP1711', 'RH1712', 'AN311', 'BA1713']:
        features[f'{aux}_current'] = float(current_readings.get(aux, 0.0))
        features[f'{aux}_diff_30s'] = 0.0

    return features


def extract_co_features(buffer_history: List[Dict[str, Any]], current_readings: Dict[str, float]) -> Dict[str, float]:
    """
    Computes exact lag, rolling statistical, slope, and ratio features
    for the Carbon Monoxide models (co_30s, co_60s, co_120s) and Fire Classifier.
    """
    df_buf = pd.DataFrame(buffer_history)
    co_curr = float(current_readings.get('co_ppm', current_readings.get('CO', 1.0)))
    smoke_curr = float(current_readings.get('smoke_obs', current_readings.get('SMOKE', 0.02)))
    co2_curr = float(current_readings.get('co2_ppm', current_readings.get('CO2', 400.0)))
    temp_curr = float(current_readings.get('temp_c', current_readings.get('TP1711', 23.0)))
    ch4_curr = float(current_readings.get('ch4_pct', current_readings.get('MM264', 0.20)))

    co_series = None
    for col_cand in ['co_ppm', 'CO', 'co']:
        if col_cand in df_buf.columns:
            co_series = df_buf[col_cand].dropna().values
            break

    if co_series is None or len(co_series) < BUFFER_SIZE:
        co_series = np.full(BUFFER_SIZE, co_curr)

    t0 = float(co_series[-1])
    t1 = float(co_series[-2])
    t2 = float(co_series[-3])
    t3 = float(co_series[-4])
    t6 = float(co_series[-7])
    t11 = float(co_series[0])

    co_mean_60s = float(np.mean(co_series))
    co_std_60s = float(np.std(co_series, ddof=1)) if len(co_series) > 1 else 0.0
    co_min_60s = float(np.min(co_series))
    co_max_60s = float(np.max(co_series))
    co_slope_30s = float((t0 - t6) / 30.0)
    co_slope_60s = float((t0 - t11) / 60.0)

    weights = np.exp(np.linspace(-1, 0, BUFFER_SIZE))
    weights /= weights.sum()
    co_ewma_60s = float(np.dot(weights, co_series))

    co_to_co2_ratio = float(co_curr / max(co2_curr, 100.0))

    features = {
        'co_lag_0': t0,
        'co_lag_1': t1,
        'co_lag_2': t2,
        'co_lag_3': t3,
        'co_lag_6': t6,
        'co_lag_11': t11,
        'co_mean_60s': co_mean_60s,
        'co_std_60s': co_std_60s,
        'co_min_60s': co_min_60s,
        'co_max_60s': co_max_60s,
        'co_slope_30s': co_slope_30s,
        'co_slope_60s': co_slope_60s,
        'co_ewma_60s': co_ewma_60s,
        'smoke_obs': smoke_curr,
        'co2_ppm': co2_curr,
        'temp_c': temp_curr,
        'ch4_pct': ch4_curr,
        'co_to_co2_ratio': co_to_co2_ratio
    }

    return features
