"""
Robo Rover — Unified Machine Learning Engine
Integrates all 7 production Joblib models from Mine_Rescue_Deploy_RPi5:
  1. methane_30s.joblib   (+30s CH4 forecast)
  2. methane_60s.joblib   (+60s CH4 forecast)
  3. methane_120s.joblib  (+120s CH4 forecast)
  4. co_30s.joblib        (+30s CO forecast)
  5. co_60s.joblib        (+60s CO forecast)
  6. co_120s.joblib       (+120s CO forecast)
  7. fire_classifier.joblib (NIOSH Fire Source Classifier)

Maintains a 12-sample rolling buffer (60s history at 5s/sample)
and evaluates statutory safety rules with dual-mechanism arbitration.
"""

import os
import sys
import time
import joblib
import numpy as np
import pandas as pd
from typing import Dict, Any, Optional, List
import config

from ml.feature_engineering import (
    extract_methane_features,
    extract_co_features,
    classify_trend,
    BUFFER_SIZE
)
from ml.hazard_assessment import HazardAssessmentEngine, AlertLevel


class IntegratedRescueEngine:
    def __init__(self, models_dir: Optional[str] = None):
        self.models_dir = str(models_dir or config.MODELS_DIR)
        self.ch4_models = {}
        self.co_models = {}
        self.fire_model = None
        self.fire_features = []
        self.fire_labels = []
        
        self.buffer_history: List[Dict[str, Any]] = []
        self.hazard_engine = HazardAssessmentEngine()
        self.is_ready = False

        self._load_models()

    def _load_models(self):
        """Loads all 7 pre-trained Joblib models from disk."""
        print(f"[ML Engine] Loading 7 Joblib models from {self.models_dir}...")
        
        # Load Methane models
        for h in ['30s', '60s', '120s']:
            path = os.path.join(self.models_dir, f"methane_{h}.joblib")
            if not os.path.exists(path):
                raise FileNotFoundError(f"Missing Methane model: {path}")
            pkg = joblib.load(path)
            self.ch4_models[h] = (pkg['model'], pkg['features'])
            print(f"  ✓ Loaded Methane (+{h}) Model (Features: {len(pkg['features'])})")

        # Load Carbon Monoxide models
        for h in ['30s', '60s', '120s']:
            path = os.path.join(self.models_dir, f"co_{h}.joblib")
            if not os.path.exists(path):
                raise FileNotFoundError(f"Missing CO model: {path}")
            pkg = joblib.load(path)
            self.co_models[h] = (pkg['model'], pkg['features'])
            print(f"  ✓ Loaded CO (+{h}) Model (Features: {len(pkg['features'])})")

        # Load NIOSH Fire Classifier
        fire_path = os.path.join(self.models_dir, "fire_classifier.joblib")
        if not os.path.exists(fire_path):
            raise FileNotFoundError(f"Missing Fire Classifier model: {fire_path}")
        fire_pkg = joblib.load(fire_path)
        self.fire_model = fire_pkg['model']
        self.fire_features = fire_pkg['features']
        self.fire_labels = fire_pkg.get('target_names', ['Coal Fire', 'Conveyor Belt', 'Diesel Fuel', 'Normal Baseline'])
        print(f"  ✓ Loaded NIOSH Fire Classifier (Classes: {len(self.fire_labels)})")

        self.is_ready = True
        print("[ML Engine] All 7 Joblib models successfully initialized.")

    def add_sample(self, reading: Dict[str, Any], timestamp: Optional[float] = None):
        """Appends a 5-second reading to the 12-sample (60s) buffer."""
        record = reading.copy()
        record['timestamp'] = timestamp or time.time()
        self.buffer_history.append(record)
        if len(self.buffer_history) > BUFFER_SIZE:
            self.buffer_history.pop(0)

    def is_warmed_up(self) -> bool:
        """Requires 12 samples (60s history) before full inference can execute."""
        return len(self.buffer_history) >= BUFFER_SIZE

    def calculate_niosh_hrr(self, co_ppm: float, co2_ppm: float, airflow_ms: float = 1.3, entry_area_m2: float = 8.5) -> float:
        """
        Calculates Heat Release Rate (HRR in kW) using NIOSH / Tewarson species generation equation:
        HRR = rho * V * A * [ (Delta H / y_CO2) * Delta CO2 + (Delta H / y_CO) * Delta CO ]
        """
        rho = 1.2  # Air density kg/m3
        delta_co = max(0.0, co_ppm) * 1e-6
        delta_co2 = max(0.0, co2_ppm - 400.0) * 1e-6
        mass_flux = rho * max(0.1, airflow_ms) * entry_area_m2

        # Species mass generation rates
        m_co2 = mass_flux * delta_co2 * (44.01 / 28.97)
        m_co = mass_flux * delta_co * (28.01 / 28.97)

        # Effective heats of combustion for coal/hydrocarbon (Tewarson: ~13,300 kJ/kg CO2, ~11,100 kJ/kg CO)
        hrr_kw = (13300.0 * m_co2) + (11100.0 * m_co)
        return float(max(0.0, hrr_kw))

    def evaluate_cycle(self, live_readings: Dict[str, Any], timestamp: Optional[float] = None) -> Dict[str, Any]:
        """
        Executes one 5-second inference and safety cycle.
        """
        t0 = time.perf_counter()
        now = timestamp or time.time()
        self.add_sample(live_readings, now)

        ch4_curr = float(live_readings.get('ch4_pct', live_readings.get('MM264', 0.0)) or 0.0)
        co_curr = float(live_readings.get('co_ppm', live_readings.get('CO', 0.0)) or 0.0)
        smoke_curr = float(live_readings.get('smoke_obs', live_readings.get('SMOKE', 0.0)) or 0.0)
        co2_curr = float(live_readings.get('co2_ppm', live_readings.get('CO2', 400.0)) or 400.0)
        temp_curr = live_readings.get('temp_c', live_readings.get('TP1711', 23.0))
        air_curr = float(live_readings.get('airflow_ms', live_readings.get('AN311', 1.3)) or 1.3)

        # Pre-warmup state (accumulating initial 12 readings)
        if not self.is_warmed_up():
            assessment = self.hazard_engine.evaluate(live_readings, timestamp=now)
            latency = (time.perf_counter() - t0) * 1000.0
            return {
                "status": "WARMING_UP",
                "buffer_count": len(self.buffer_history),
                "buffer_needed": BUFFER_SIZE,
                "current_gases": {"ch4_pct": ch4_curr, "co_ppm": co_curr, "smoke_obs": smoke_curr},
                "forecasts": {
                    "methane": {"30s": ch4_curr, "60s": ch4_curr, "120s": ch4_curr, "trend": "STABLE"},
                    "co": {"30s": co_curr, "60s": co_curr, "120s": co_curr, "trend": "STABLE"}
                },
                "hazard_assessment": assessment.to_dict(),
                "fire_diagnosis": {"source": "Normal Baseline", "confidence": 1.0, "hrr_kw": 0.0},
                "latency_ms": latency
            }

        # 1. Feature Extraction
        ch4_features = extract_methane_features(self.buffer_history, live_readings)
        co_features = extract_co_features(self.buffer_history, live_readings)

        # 2. Multi-Horizon Methane (CH4) Forecasts
        ch4_preds = {}
        ch4_trends = {}
        for h in ['30s', '60s', '120s']:
            model, expected_cols = self.ch4_models[h]
            feat_vec = np.array([[ch4_features.get(c, 0.0) for c in expected_cols]])
            val = float(max(0.0, model.predict(feat_vec)[0]))
            ch4_preds[h] = round(val, 3)
            ch4_trends[h] = classify_trend(ch4_curr, val, threshold=0.04)

        # 3. Multi-Horizon Carbon Monoxide (CO) Forecasts
        co_preds = {}
        co_trends = {}
        for h in ['30s', '60s', '120s']:
            model, expected_cols = self.co_models[h]
            feat_vec = np.array([[co_features.get(c, 0.0) for c in expected_cols]])
            val = float(max(0.0, model.predict(feat_vec)[0]))
            co_preds[h] = round(val, 1)
            co_trends[h] = classify_trend(co_curr, val, threshold=3.0)

        # 4. NIOSH Fire Source Classification
        fire_vec = np.array([[co_features.get(c, 0.0) for c in self.fire_features]])
        fire_probs = self.fire_model.predict_proba(fire_vec)[0]
        fire_idx = int(np.argmax(fire_probs))
        diagnosed_source = self.fire_labels[fire_idx] if fire_idx < len(self.fire_labels) else "Unknown"
        fire_confidence = float(round(fire_probs[fire_idx], 4))

        # Calculate Real-Time NIOSH Heat Release Rate (HRR)
        est_hrr_kw = round(self.calculate_niosh_hrr(co_curr, co2_curr, air_curr), 1)

        # 5. Dual-Mechanism Hazard Assessment
        assessment = self.hazard_engine.evaluate(
            current_readings=live_readings,
            predictions_ch4=ch4_preds,
            trends_ch4=ch4_trends,
            predictions_co=co_preds,
            trends_co=co_trends,
            timestamp=now
        )

        latency = (time.perf_counter() - t0) * 1000.0

        return {
            "status": "OPERATIONAL",
            "timestamp": now,
            "buffer_count": len(self.buffer_history),
            "buffer_needed": BUFFER_SIZE,
            "current_gases": {"ch4_pct": ch4_curr, "co_ppm": co_curr, "smoke_obs": smoke_curr},
            "forecasts": {
                "methane": {
                    "30s": ch4_preds['30s'],
                    "60s": ch4_preds['60s'],
                    "120s": ch4_preds['120s'],
                    "trend": ch4_trends['60s']
                },
                "co": {
                    "30s": co_preds['30s'],
                    "60s": co_preds['60s'],
                    "120s": co_preds['120s'],
                    "trend": co_trends['60s']
                }
            },
            "fire_diagnosis": {
                "source": diagnosed_source,
                "confidence": fire_confidence,
                "hrr_kw": est_hrr_kw
            },
            "hazard_assessment": assessment.to_dict(),
            "latency_ms": latency
        }
