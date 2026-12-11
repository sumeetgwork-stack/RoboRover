"""
Robo Rover — Safety & Hazard Assessment Engine
Preserved from Mine_Rescue_Deploy_RPi5.

Implements a dual-mechanism safety architecture for underground mine environments:
Mechanism 1: Rule-Based Immediate Alarm (MSHA / OSHA statutory thresholds)
Mechanism 2: ML-Based Predictive Early-Warning (+30s, +60s, +120s forecasts)

CORE SAFETY INVARIANT:
Machine learning predictions NEVER suppress, cancel, or downgrade an active rule-based alarm.
If actual sensor reading >= 1.0% or 1.5%, the Alarm is enforced unconditionally.
"""

import time
from enum import Enum
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field


class AlertLevel(Enum):
    NORMAL = 0
    PREDICTIVE_WATCH = 1
    WARNING = 2
    CRITICAL_ALARM = 3
    SENSOR_FAULT = 4


@dataclass
class SensorThresholds:
    """Standard mine safety limits for underground gas and environmental monitoring."""
    # Methane (CH4) in % by volume
    ch4_warning: float = 1.0     # 1.0% CH4: Increased ventilation, alert dispatch
    ch4_alarm: float = 1.5       # 1.5% CH4: Electrical power cut-off, withdrawal mandatory
    ch4_critical: float = 2.0    # 2.0% CH4: Explosive danger zone, emergency evacuation

    # Carbon Monoxide (CO) in PPM (MQ-7)
    co_warning: float = 35.0     # 35 ppm (OSHA PEL/TWA)
    co_alarm: float = 50.0       # 50 ppm (Immediate evacuation threshold)

    # Smoke / Obscuration (MQ-2)
    smoke_warning: float = 0.50
    smoke_alarm: float = 0.70

    # Temperature in Celsius
    temp_warning: float = 35.0   # Heat stress threshold
    temp_alarm: float = 45.0     # Thermal hazard / underground fire proximity

    # Gas surge rate (% CH4 per second)
    rapid_rise_slope: float = 0.003  # >0.003%/s (~0.18%/min) triggers surge warning


@dataclass
class AssessmentResult:
    alert_level: AlertLevel
    alert_level_name: str
    rule_level: AlertLevel
    predictive_level: AlertLevel
    primary_reason: str
    active_alarms: List[str] = field(default_factory=list)
    predictive_warnings: List[str] = field(default_factory=list)
    sensor_faults: List[str] = field(default_factory=list)
    trend_30s: str = "STABLE"
    trend_60s: str = "STABLE"
    trend_120s: str = "STABLE"
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'alert_level': self.alert_level.value,
            'alert_level_name': self.alert_level_name,
            'rule_level': self.rule_level.name,
            'predictive_level': self.predictive_level.name,
            'primary_reason': self.primary_reason,
            'active_alarms': list(self.active_alarms),
            'predictive_warnings': list(self.predictive_warnings),
            'sensor_faults': list(self.sensor_faults),
            'trend_30s': self.trend_30s,
            'trend_60s': self.trend_60s,
            'trend_120s': self.trend_120s,
            'timestamp': self.timestamp
        }


class HazardAssessmentEngine:
    def __init__(self, thresholds: Optional[SensorThresholds] = None):
        self.thresh = thresholds or SensorThresholds()
        self.last_reading_time = time.time()
        self.recent_ch4_history: List[float] = []

    def check_sensor_health(self, current_readings: Dict[str, Any], timestamp: Optional[float] = None) -> List[str]:
        """
        Validates telemetry integrity:
        - Stale data detection.
        - Physical out-of-range bounds.
        - Frozen/stuck sensor detection.
        """
        faults = []
        now = timestamp or time.time()

        if (now - self.last_reading_time) > 20.0:
            faults.append(f"STALE_TELEMETRY: {now - self.last_reading_time:.1f}s since last packet")
        self.last_reading_time = now

        ch4 = current_readings.get('ch4_pct', current_readings.get('MM264'))
        if ch4 is not None:
            if ch4 < 0.0:
                faults.append(f"SENSOR_FAULT_CH4: Negative zero-drift reading ({ch4:.2f}%)")
            elif ch4 > 25.0:
                faults.append(f"SENSOR_FAULT_CH4: Out of physical bounds ({ch4:.2f}%)")

            self.recent_ch4_history.append(ch4)
            if len(self.recent_ch4_history) > 12:
                self.recent_ch4_history.pop(0)
                if len(self.recent_ch4_history) == 12:
                    if len(set(self.recent_ch4_history)) == 1 and ch4 > 0.05:
                        faults.append(f"SENSOR_FROZEN_CH4: Constant reading {ch4:.2f}% across 60 seconds")

        co = current_readings.get('co_ppm', current_readings.get('CO'))
        if co is not None and (co < 0 or co > 1000):
            faults.append(f"SENSOR_FAULT_CO: Reading {co:.1f} ppm out of valid range")

        return faults

    def evaluate(
        self,
        current_readings: Dict[str, Any],
        predictions_ch4: Optional[Dict[str, float]] = None,
        trends_ch4: Optional[Dict[str, str]] = None,
        predictions_co: Optional[Dict[str, float]] = None,
        trends_co: Optional[Dict[str, str]] = None,
        timestamp: Optional[float] = None
    ) -> AssessmentResult:
        """
        Executes dual-mechanism safety assessment:
        1. Evaluates Rule-Based threshold checks (MSHA & OSHA limits).
        2. Evaluates ML-Based predictive forecasts (+30s, +60s, +120s).
        3. Enforces that ML CANNOT suppress rule-based alarms.
        """
        sensor_faults = self.check_sensor_health(current_readings, timestamp)
        active_alarms = []
        predictive_warnings = []

        rule_level = AlertLevel.NORMAL
        predictive_level = AlertLevel.NORMAL

        ch4_curr = float(current_readings.get('ch4_pct', current_readings.get('MM264', 0.0)) or 0.0)
        co_curr = float(current_readings.get('co_ppm', current_readings.get('CO', 0.0)) or 0.0)
        smoke_curr = float(current_readings.get('smoke_obs', current_readings.get('SMOKE', 0.0)) or 0.0)
        temp_curr = current_readings.get('temp_c', current_readings.get('TP1711'))

        # ----------------------------------------------------
        # MECHANISM 1: RULE-BASED IMMEDIATE SAFETY EVALUATION
        # ----------------------------------------------------
        # Methane rules
        if ch4_curr >= self.thresh.ch4_critical:
            rule_level = AlertLevel.CRITICAL_ALARM
            active_alarms.append(f"CRITICAL CH4 LEVEL: {ch4_curr:.2f}% >= {self.thresh.ch4_critical}% (Explosive Hazard!)")
        elif ch4_curr >= self.thresh.ch4_alarm:
            rule_level = AlertLevel.CRITICAL_ALARM
            active_alarms.append(f"ALARM CH4 LEVEL: {ch4_curr:.2f}% >= {self.thresh.ch4_alarm}% (Power Cut-Off Mandatory)")
        elif ch4_curr >= self.thresh.ch4_warning:
            rule_level = AlertLevel.WARNING
            active_alarms.append(f"WARNING CH4 LEVEL: {ch4_curr:.2f}% >= {self.thresh.ch4_warning}%")

        # Carbon Monoxide rules
        if co_curr >= self.thresh.co_alarm:
            rule_level = max(rule_level, AlertLevel.CRITICAL_ALARM, key=lambda x: x.value)
            active_alarms.append(f"CO EVACUATION ALARM: {co_curr:.1f} ppm >= {self.thresh.co_alarm} ppm (Asphyxiation Hazard)")
        elif co_curr >= self.thresh.co_warning:
            rule_level = max(rule_level, AlertLevel.WARNING, key=lambda x: x.value)
            active_alarms.append(f"CO WARNING: {co_curr:.1f} ppm >= {self.thresh.co_warning} ppm (OSHA TWA)")

        # Smoke rules
        if smoke_curr >= self.thresh.smoke_alarm:
            rule_level = max(rule_level, AlertLevel.CRITICAL_ALARM, key=lambda x: x.value)
            active_alarms.append(f"HEAVY SMOKE ALARM: Obscuration {smoke_curr:.2f} >= {self.thresh.smoke_alarm}")
        elif smoke_curr >= self.thresh.smoke_warning:
            rule_level = max(rule_level, AlertLevel.WARNING, key=lambda x: x.value)
            active_alarms.append(f"SMOKE DETECTED: Obscuration {smoke_curr:.2f} >= {self.thresh.smoke_warning}")

        # Temperature rules
        if temp_curr is not None:
            temp_curr = float(temp_curr)
            if temp_curr >= self.thresh.temp_alarm:
                rule_level = max(rule_level, AlertLevel.CRITICAL_ALARM, key=lambda x: x.value)
                active_alarms.append(f"HIGH THERMAL HAZARD: {temp_curr:.1f}°C >= {self.thresh.temp_alarm}°C")
            elif temp_curr >= self.thresh.temp_warning:
                rule_level = max(rule_level, AlertLevel.WARNING, key=lambda x: x.value)
                active_alarms.append(f"TEMPERATURE WARNING: {temp_curr:.1f}°C >= {self.thresh.temp_warning}°C")

        # ----------------------------------------------------
        # MECHANISM 2: ML-BASED PREDICTIVE EARLY WARNING
        # ----------------------------------------------------
        trend_30s = (trends_ch4 or {}).get('30s', 'STABLE')
        trend_60s = (trends_ch4 or {}).get('60s', 'STABLE')
        trend_120s = (trends_ch4 or {}).get('120s', 'STABLE')

        if predictions_ch4:
            p30 = predictions_ch4.get('30s', ch4_curr)
            p60 = predictions_ch4.get('60s', ch4_curr)
            p120 = predictions_ch4.get('120s', ch4_curr)

            if p60 >= self.thresh.ch4_alarm or p120 >= self.thresh.ch4_alarm:
                predictive_level = AlertLevel.WARNING
                predictive_warnings.append(
                    f"PREDICTIVE CH4 CUT-OFF: Forecast anticipates {max(p60, p120):.2f}% CH4 within 120s"
                )
            elif p30 >= self.thresh.ch4_warning or p60 >= self.thresh.ch4_warning or p120 >= self.thresh.ch4_warning:
                predictive_level = AlertLevel.PREDICTIVE_WATCH
                predictive_warnings.append(
                    f"PREDICTIVE CH4 WATCH: Forecast anticipates warning threshold breach ({max(p30, p60, p120):.2f}% CH4)"
                )

            slope_60s = (p60 - ch4_curr) / 60.0
            if slope_60s >= self.thresh.rapid_rise_slope and trend_60s == "RISING":
                predictive_level = max(predictive_level, AlertLevel.PREDICTIVE_WATCH, key=lambda x: x.value)
                predictive_warnings.append(
                    f"RAPID CH4 SURGE: Rising at {slope_60s*60.0:+.2f}% CH4/min (+{p60 - ch4_curr:.2f}% in 60s)"
                )

        if predictions_co:
            co_p30 = predictions_co.get('30s', co_curr)
            co_p60 = predictions_co.get('60s', co_curr)
            co_p120 = predictions_co.get('120s', co_curr)

            if co_p60 >= self.thresh.co_alarm or co_p120 >= self.thresh.co_alarm:
                predictive_level = max(predictive_level, AlertLevel.WARNING, key=lambda x: x.value)
                predictive_warnings.append(
                    f"PREDICTIVE CO EVACUATION: Forecast anticipates {max(co_p60, co_p120):.1f} ppm CO within 120s"
                )
            elif co_p30 >= self.thresh.co_warning or co_p60 >= self.thresh.co_warning:
                predictive_level = max(predictive_level, AlertLevel.PREDICTIVE_WATCH, key=lambda x: x.value)
                predictive_warnings.append(
                    f"PREDICTIVE CO WATCH: Forecast anticipates {max(co_p30, co_p60):.1f} ppm CO in 60s"
                )

        # ----------------------------------------------------
        # ARBITRATION & INVARIANT ENFORCEMENT
        # ----------------------------------------------------
        # INVARIANT: ML predictions CANNOT suppress or lower rule_level.
        final_level = max(rule_level, predictive_level, key=lambda x: x.value)

        if sensor_faults and final_level.value < AlertLevel.WARNING.value:
            final_level = AlertLevel.SENSOR_FAULT

        if active_alarms:
            primary_reason = f"ACTIVE RULE ALARM: {active_alarms[0]}"
        elif predictive_warnings:
            primary_reason = f"PREDICTIVE ADVISORY: {predictive_warnings[0]}"
        elif sensor_faults:
            primary_reason = f"TELEMETRY FAULT: {sensor_faults[0]}"
        else:
            primary_reason = f"All environmental metrics normal (CH4: {ch4_curr:.2f}%, CO: {co_curr:.1f} ppm)"

        return AssessmentResult(
            alert_level=final_level,
            alert_level_name=final_level.name,
            rule_level=rule_level,
            predictive_level=predictive_level,
            primary_reason=primary_reason,
            active_alarms=active_alarms,
            predictive_warnings=predictive_warnings,
            sensor_faults=sensor_faults,
            trend_30s=trend_30s,
            trend_60s=trend_60s,
            trend_120s=trend_120s,
            timestamp=timestamp or time.time()
        )
