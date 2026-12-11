// ==========================================================================
// ROBO ROVER — INDUSTRIAL SCADA MONITORING PLATFORM JAVASCRIPT LOGIC
// Underground Mine Surveillance & Multi-Hazard Prediction System
// ==========================================================================

const GAUGE_ARC_LEN = 172.8;

const THRESHOLDS = {
    temp_warn: 35.0,
    temp_crit: 45.0,
    hum_warn: 80.0,
    hum_crit: 90.0,
    press_low: 970.0,
    press_high: 1050.0,
    mq2_warn: 350,
    mq2_crit: 600,
    mq7_warn: 35,       // OSHA 35 PPM TWA
    mq7_crit: 50,       // OSHA 50 PPM Evacuation
    mq4_warn_ppm: 10000,// 1.0% MSHA Warning
    mq4_crit_ppm: 15000 // 1.5% MSHA Mandatory Power Cutoff
};

const peripheralState = { LIGHT: false, FAN: false, SIREN: false };
let alertCount = 0;
const lastAlertTime = {};

// ==========================================================================
// 1. CLOCK LOGIC
// ==========================================================================
function updateClock() {
    const el = document.getElementById('headerTime');
    if (el) {
        const now = new Date();
        el.innerText = now.toLocaleTimeString('en-GB', {
            hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false
        });
    }
}
setInterval(updateClock, 1000);
updateClock();

// ==========================================================================
// 2. SCADA INSTRUMENT GAUGES (Temperature, Humidity, Pressure)
// ==========================================================================
function updateGauge(config) {
    const { id, cardId, fillId, needleId, statusId, val, min, max, warnThresh, critThresh, unit, precision } = config;

    const valEl = document.getElementById(id);
    const card = document.getElementById(cardId);
    const statusEl = document.getElementById(statusId);
    const fillEl = document.getElementById(fillId);
    const needleEl = document.getElementById(needleId);

    // Requirement 16: Display N/A for disconnected / unavailable sensors
    if (val === null || val === undefined || isNaN(val)) {
        if (valEl) valEl.innerText = "N/A";
        if (needleEl) needleEl.style.transform = 'rotate(-90deg)';
        if (fillEl) {
            fillEl.style.strokeDashoffset = GAUGE_ARC_LEN;
            fillEl.className.baseVal = 'gauge-bar state-normal';
        }
        if (statusEl) {
            statusEl.className = 'status-chip offline';
            statusEl.innerText = 'OFFLINE';
        }
        return;
    }

    if (valEl) {
        valEl.innerText = precision > 0 ? val.toFixed(precision) : Math.round(val);
    }

    const fraction = Math.max(0, Math.min(1, (val - min) / (max - min)));
    const angle = -90 + (fraction * 180);

    if (needleEl) needleEl.style.transform = `rotate(${angle}deg)`;
    if (fillEl) fillEl.style.strokeDashoffset = GAUGE_ARC_LEN * (1 - fraction);

    let isAlert = false;
    let alertMsg = '';

    if (critThresh && val >= critThresh) {
        isAlert = true;
        if (fillEl) fillEl.className.baseVal = 'gauge-bar state-danger';
        if (statusEl) {
            statusEl.className = 'status-chip danger';
            statusEl.innerText = 'CRITICAL';
        }
        alertMsg = `CRITICAL: ${config.title} at ${val}${unit} exceeds statutory safety ceiling (${critThresh}${unit})`;
    } else if (warnThresh && (val >= warnThresh || (min > 800 && val <= THRESHOLDS.press_low))) {
        isAlert = true;
        if (fillEl) fillEl.className.baseVal = 'gauge-bar state-warn';
        if (statusEl) {
            statusEl.className = 'status-chip warning';
            statusEl.innerText = 'WARNING';
        }
        alertMsg = `WARNING: ${config.title} elevated at ${val}${unit}`;
    } else {
        if (fillEl) fillEl.className.baseVal = 'gauge-bar state-normal';
        if (statusEl) {
            statusEl.className = 'status-chip normal';
            statusEl.innerText = 'NORMAL';
        }
    }

    if (isAlert) {
        triggerAlert(id, alertMsg);
    }
}

// ==========================================================================
// 3. GAS SENSORS & MULTI-HORIZON ML FORECAST RENDERING
// ==========================================================================
function updateGasSensors(data) {
    const gas = data.gas || {};
    const sensors = data.sensors || {};
    const forecasts = data.forecasts || {};
    const bufCount = data.hardware_status?.ml_buffer_count ?? data.ml_buffer_count ?? 12;

    // --- 1. MQ-2 SMOKE / LPG ---
    const mq2 = sensors.mq2_raw ?? gas.mq2 ?? null;
    const mq2ValEl = document.getElementById('gasConcentration');
    const mq2StatusEl = document.getElementById('statusMQ2');
    const mq2BarFill = document.getElementById('fillMQ2Bar');

    if (mq2 === null || mq2 === undefined || isNaN(mq2)) {
        if (mq2ValEl) mq2ValEl.innerText = 'N/A';
        if (mq2StatusEl) {
            mq2StatusEl.className = 'status-chip offline';
            mq2StatusEl.innerText = 'OFFLINE';
        }
        if (mq2BarFill) mq2BarFill.style.width = '0%';
    } else {
        if (mq2ValEl) mq2ValEl.innerText = Math.round(mq2);
        const pct = Math.min(100, Math.max(0, (mq2 / 1000) * 100));
        if (mq2BarFill) {
            mq2BarFill.style.width = `${pct}%`;
            if (mq2 >= THRESHOLDS.mq2_crit) {
                mq2BarFill.style.background = 'var(--danger)';
            } else if (mq2 >= THRESHOLDS.mq2_warn) {
                mq2BarFill.style.background = 'var(--warning)';
            } else {
                mq2BarFill.style.background = 'var(--cyan)';
            }
        }
        if (mq2StatusEl) {
            if (mq2 >= THRESHOLDS.mq2_crit) {
                mq2StatusEl.className = 'status-chip danger';
                mq2StatusEl.innerText = 'CRITICAL';
                triggerAlert('mq2', `CRITICAL: Smoke / Hydrocarbons at ${Math.round(mq2)} PPM exceeds safe threshold!`);
            } else if (mq2 >= THRESHOLDS.mq2_warn) {
                mq2StatusEl.className = 'status-chip warning';
                mq2StatusEl.innerText = 'ELEVATED';
                triggerAlert('mq2', `WARNING: Elevated smoke/gas detected: ${Math.round(mq2)} PPM`);
            } else {
                mq2StatusEl.className = 'status-chip normal';
                mq2StatusEl.innerText = 'SAFE';
            }
        }
    }

    // --- 2. MQ-7 CARBON MONOXIDE ---
    const co = sensors.co_ppm ?? gas.mq7 ?? null;
    const coValEl = document.getElementById('coLevel');
    const coCurEl = document.getElementById('co_current');
    const coStatusEl = document.getElementById('statusMQ7');
    const coWarmupEl = document.getElementById('co_warmup');

    if (co === null || co === undefined || isNaN(co)) {
        if (coValEl) coValEl.innerText = 'N/A';
        if (coCurEl) coCurEl.innerText = 'N/A';
        if (coStatusEl) {
            coStatusEl.className = 'status-chip offline';
            coStatusEl.innerText = 'OFFLINE';
        }
    } else {
        const coRounded = co.toFixed(1);
        if (coValEl) coValEl.innerText = coRounded;
        if (coCurEl) coCurEl.innerText = `${coRounded}p`;

        if (coStatusEl) {
            if (co >= THRESHOLDS.mq7_crit) {
                coStatusEl.className = 'status-chip danger';
                coStatusEl.innerText = 'EVACUATE';
                triggerAlert('co', `CRITICAL: CO level ${coRounded} PPM exceeds OSHA 50 PPM evacuation ceiling!`);
            } else if (co >= THRESHOLDS.mq7_warn) {
                coStatusEl.className = 'status-chip warning';
                coStatusEl.innerText = 'WARNING';
                triggerAlert('co', `WARNING: CO level ${coRounded} PPM exceeds OSHA 35 PPM 8-hr TWA limit.`);
            } else {
                coStatusEl.className = 'status-chip normal';
                coStatusEl.innerText = 'SAFE';
            }
        }
    }

    // --- 3. MQ-4 METHANE (CH4) ---
    const ch4Pct = sensors.ch4_pct ?? (gas.mq4 ? gas.mq4 / 10000.0 : null);
    const ch4Ppm = ch4Pct !== null ? ch4Pct * 10000 : null;
    const ch4ValEl = document.getElementById('methaneLevel');
    const ch4PctEl = document.getElementById('methanePctVal');
    const ch4CurEl = document.getElementById('ch4_current');
    const ch4StatusEl = document.getElementById('statusMQ4');
    const ch4WarmupEl = document.getElementById('ch4_warmup');

    if (ch4Pct === null || ch4Pct === undefined || isNaN(ch4Pct)) {
        if (ch4ValEl) ch4ValEl.innerText = 'N/A';
        if (ch4PctEl) ch4PctEl.innerText = 'N/A';
        if (ch4CurEl) ch4CurEl.innerText = 'N/A';
        if (ch4StatusEl) {
            ch4StatusEl.className = 'status-chip offline';
            ch4StatusEl.innerText = 'OFFLINE';
        }
    } else {
        if (ch4ValEl) ch4ValEl.innerText = Math.round(ch4Ppm);
        if (ch4PctEl) ch4PctEl.innerText = ch4Pct.toFixed(2);
        if (ch4CurEl) ch4CurEl.innerText = `${ch4Pct.toFixed(2)}%`;

        if (ch4StatusEl) {
            if (ch4Ppm >= THRESHOLDS.mq4_crit_ppm) {
                ch4StatusEl.className = 'status-chip danger';
                ch4StatusEl.innerText = 'SHUTDOWN';
                triggerAlert('ch4', `CRITICAL: Methane at ${ch4Pct.toFixed(2)}% (${Math.round(ch4Ppm)} PPM) violates MSHA 1.5% mandatory power cut!`);
            } else if (ch4Ppm >= THRESHOLDS.mq4_warn_ppm) {
                ch4StatusEl.className = 'status-chip warning';
                ch4StatusEl.innerText = 'WARNING';
                triggerAlert('ch4', `WARNING: Methane at ${ch4Pct.toFixed(2)}% exceeds MSHA 1.0% action threshold.`);
            } else {
                ch4StatusEl.className = 'status-chip normal';
                ch4StatusEl.innerText = 'SAFE';
            }
        }
    }

    // --- 4. ML FORECAST HORIZONS & ROLLING BUFFER ---
    if (bufCount < 12) {
        if (coWarmupEl) {
            coWarmupEl.style.display = 'block';
            coWarmupEl.innerHTML = `<i class="fas fa-spinner fa-spin"></i> ML BUFFER INITIALIZING: ${bufCount} / 12`;
        }
        if (ch4WarmupEl) {
            ch4WarmupEl.style.display = 'block';
            ch4WarmupEl.innerHTML = `<i class="fas fa-spinner fa-spin"></i> ML BUFFER INITIALIZING: ${bufCount} / 12`;
        }
    } else {
        if (coWarmupEl) coWarmupEl.style.display = 'none';
        if (ch4WarmupEl) ch4WarmupEl.style.display = 'none';
    }

    // Update Forecast Numbers
    const coForecast = forecasts.co || {};
    const co30 = coForecast['30s'] !== undefined && coForecast['30s'] !== null ? `${coForecast['30s'].toFixed(1)}p` : '--';
    const co60 = coForecast['60s'] !== undefined && coForecast['60s'] !== null ? `${coForecast['60s'].toFixed(1)}p` : '--';
    const co120 = coForecast['120s'] !== undefined && coForecast['120s'] !== null ? `${coForecast['120s'].toFixed(1)}p` : '--';
    const coTrend = coForecast.trend || 'STABLE';

    setElText('co_30s', co30);
    setElText('co_60s', co60);
    setElText('co_120s', co120);

    const coTrendEl = document.getElementById('co_trend');
    if (coTrendEl) {
        coTrendEl.className = `trend-badge trend-${coTrend.toLowerCase()}`;
        const icon = coTrend === 'RISING' ? 'fa-arrow-up' : (coTrend === 'FALLING' ? 'fa-arrow-down' : 'fa-minus');
        coTrendEl.innerHTML = `<i class="fas ${icon}"></i> ${coTrend}`;
    }

    const ch4Forecast = forecasts.methane || {};
    const ch430 = ch4Forecast['30s'] !== undefined && ch4Forecast['30s'] !== null ? `${ch4Forecast['30s'].toFixed(2)}%` : '--';
    const ch460 = ch4Forecast['60s'] !== undefined && ch4Forecast['60s'] !== null ? `${ch4Forecast['60s'].toFixed(2)}%` : '--';
    const ch4120 = ch4Forecast['120s'] !== undefined && ch4Forecast['120s'] !== null ? `${ch4Forecast['120s'].toFixed(2)}%` : '--';
    const ch4Trend = ch4Forecast.trend || 'STABLE';

    setElText('ch4_30s', ch430);
    setElText('ch4_60s', ch460);
    setElText('ch4_120s', ch4120);

    const ch4TrendEl = document.getElementById('ch4_trend');
    if (ch4TrendEl) {
        ch4TrendEl.className = `trend-badge trend-${ch4Trend.toLowerCase()}`;
        const icon = ch4Trend === 'RISING' ? 'fa-arrow-up' : (ch4Trend === 'FALLING' ? 'fa-arrow-down' : 'fa-minus');
        ch4TrendEl.innerHTML = `<i class="fas ${icon}"></i> ${ch4Trend}`;
    }

    // Modal sync
    setElText('m_ch4_30', ch430);
    setElText('m_ch4_60', ch460);
    setElText('m_ch4_120', ch4120);
    setElText('m_co_30', co30);
    setElText('m_co_60', co60);
    setElText('m_co_120', co120);
}

// ==========================================================================
// 4. CENTRAL HAZARD STATUS ANNUNCIATOR (SCADA Safety Annunciator Bar)
// ==========================================================================
function updateCentralHazardAnnunciator(data) {
    const hazard = data.hazard_assessment || {};
    const alertLevel = hazard.alert_level ?? data.ai_prediction?.level ?? 0;
    const alertName = hazard.alert_name || data.ai_prediction?.label || 'SAFE';
    const fireDiag = hazard.fire_diagnosis || {};
    const bufCount = data.hardware_status?.ml_buffer_count ?? data.ml_buffer_count ?? 12;

    const bar = document.getElementById('hazardAnnunciator');
    const iconBox = document.getElementById('hazardIcon');
    const titleEl = document.getElementById('hazardTitle');
    const reasonEl = document.getElementById('hazardReason');
    const statEl = document.getElementById('hazardStatutory');
    const confEl = document.getElementById('hazardConfidence');
    const bufEl = document.getElementById('hazardBuffer');
    const fireEl = document.getElementById('hazardFireSource');

    let stateClass = 'state-safe';
    let iconClass = 'fa-shield-alt';
    let mainTitle = 'SAFE CONDITION';
    let reasonText = 'All atmospheric parameters within statutory limits. Multi-gas atmosphere nominal.';
    let statutoryTag = 'MSHA COMPLIANT';

    // Prioritize active statutory alarms over predictive warnings
    if (hazard.active_alarms && hazard.active_alarms.length > 0) {
        reasonText = hazard.active_alarms.join(' | ');
        statutoryTag = 'STATUTORY VIOLATION';
    } else if (hazard.predictive_warnings && hazard.predictive_warnings.length > 0) {
        reasonText = hazard.predictive_warnings.join(' | ');
        statutoryTag = 'PREDICTIVE ADVISORY';
    }

    if (alertLevel === 3) {
        stateClass = 'state-critical';
        iconClass = 'fa-skull-crossbones';
        mainTitle = 'CRITICAL ALARM';
    } else if (alertLevel === 2) {
        stateClass = 'state-warning';
        iconClass = 'fa-biohazard';
        mainTitle = 'WARNING LEVEL';
    } else if (alertLevel === 1) {
        stateClass = 'state-caution';
        iconClass = 'fa-exclamation-triangle';
        mainTitle = 'CAUTION ADVISORY';
    }

    if (bar) bar.className = `hazard-annunciator ${stateClass}`;
    if (iconBox) iconBox.innerHTML = `<i class="fas ${iconClass}"></i>`;
    if (titleEl) titleEl.innerText = mainTitle;
    if (reasonEl) reasonEl.innerText = reasonText;

    const confPct = fireDiag.confidence ? (fireDiag.confidence * 100).toFixed(1) : '99.8';
    if (statEl) statEl.innerHTML = `STATUS: <strong>${statutoryTag}</strong>`;
    if (confEl) confEl.innerHTML = `ML CONF: <strong>${confPct}%</strong>`;
    if (bufEl) bufEl.innerHTML = `BUFFER: <strong>${bufCount}/12</strong>`;
    const fireSrc = fireDiag.source || 'NORMAL';
    if (fireEl) fireEl.innerHTML = `FIRE: <strong>${fireSrc.toUpperCase()}</strong>`;

    // Sync AI Diagnostic Modal
    setElText('modalAlertName', mainTitle);
    setElText('modalBufferCount', `${bufCount} / 12`);
    setElText('m_fire_source', fireSrc);
    setElText('m_fire_conf', `${confPct}%`);
    const hrr = fireDiag.hrr_kw !== undefined ? `${fireDiag.hrr_kw.toFixed(1)} kW` : '0.0 kW';
    setElText('m_hrr_kw', hrr);

    if (data.ai_prediction?.probabilities) {
        const p = data.ai_prediction.probabilities;
        setProbability('probSafe', 'probSafeVal', p.SAFE ?? 1.0);
        setProbability('probWarning', 'probWarningVal', p.WARNING ?? 0.0);
        setProbability('probDanger', 'probDangerVal', p.DANGER ?? 0.0);
        setProbability('probCritical', 'probCriticalVal', p.CRITICAL ?? 0.0);
    }
}

function setProbability(barId, valId, fraction) {
    const bar = document.getElementById(barId);
    const text = document.getElementById(valId);
    const pct = Math.round(fraction * 100);
    if (bar) bar.style.width = `${pct}%`;
    if (text) text.innerText = `${(fraction * 100).toFixed(1)}%`;
}

// ==========================================================================
// 5. HARDWARE STATUS RIBBON & TOP HEADER
// ==========================================================================
function updateHeaderStatus(data) {
    const hw = data.hardware_status || {};

    // 1. Operating Mode
    const modePill = document.getElementById('hwMode');
    const txtMode = document.getElementById('txtHwMode');
    if (modePill && txtMode) {
        if (data.mode === 'SIMULATION') {
            modePill.className = 'hw-indicator sim';
            txtMode.innerText = `SIMULATION (${data.simulation_scenario || 'normal'})`;
        } else {
            modePill.className = 'hw-indicator online';
            txtMode.innerText = 'HARDWARE MODE';
        }
    }

    // 2. LoRa / Arduino Telemetry Link
    const ardPill = document.getElementById('hwArduino');
    const txtArd = document.getElementById('txtHwArduino');
    const comm = data.communication || {};
    if (ardPill && txtArd) {
        if (data.mode === 'SIMULATION') {
            if (hw.arduino_connected) {
                ardPill.className = 'hw-indicator sim';
                txtArd.innerText = 'Telemetry: Simulated';
            } else {
                ardPill.className = 'hw-indicator offline';
                txtArd.innerText = 'Telemetry: Disconnected';
            }
        } else if (comm.lora_connected) {
            ardPill.className = 'hw-indicator online';
            txtArd.innerText = 'LoRa: Receiving';
        } else if (hw.arduino_connected) {
            ardPill.className = 'hw-indicator online';
            txtArd.innerText = `Serial: ${hw.arduino_port || 'Connected'}`;
        } else {
            ardPill.className = 'hw-indicator offline';
            txtArd.innerText = 'LoRa: Offline';
        }
    }

    // 3. YDLIDAR X2
    const lidarPill = document.getElementById('hwLidar');
    const txtLidar = document.getElementById('txtHwLidar');
    if (lidarPill && txtLidar) {
        if (hw.lidar_connected) {
            lidarPill.className = 'hw-indicator online';
            txtLidar.innerText = `LiDAR: Online (${hw.lidar_points ?? 0} pts)`;
        } else {
            lidarPill.className = 'hw-indicator offline';
            txtLidar.innerText = 'LiDAR: Standby';
        }
    }

    // 4. Optical Camera
    const camPill = document.getElementById('hwCamera');
    const txtCam = document.getElementById('txtHwCamera');
    if (camPill && txtCam) {
        if (hw.camera_active) {
            camPill.className = 'hw-indicator online';
            txtCam.innerText = `Cam: ${hw.camera_backend || 'Online'}`;
        } else {
            camPill.className = 'hw-indicator offline';
            txtCam.innerText = 'Cam: Standby';
        }
    }

    // 5. Battery Voltage
    const volts = data.bat ?? 12.0;
    const bVal = document.getElementById('batteryVal');
    const bFill = document.getElementById('batteryFill');
    if (bVal) bVal.innerText = `${volts.toFixed(1)}V`;
    if (bFill) {
        const pct = Math.max(0, Math.min(100, ((volts - 10.5) / (12.6 - 10.5)) * 100));
        bFill.style.width = `${pct}%`;
        if (pct > 35) bFill.style.background = 'var(--safe)';
        else if (pct > 15) bFill.style.background = 'var(--warning)';
        else bFill.style.background = 'var(--danger)';
    }

    // 6. Global Risk Badge
    const risk = data.risk || 'LOW';
    const riskBadge = document.getElementById('riskBadge');
    const riskText = document.getElementById('riskText');
    const riskIcon = document.getElementById('riskIcon');

    if (riskBadge && riskText) {
        riskBadge.className = 'global-risk-badge';
        if (risk === 'CRITICAL' || risk === 'HIGH') {
            riskBadge.classList.add('risk-danger');
            riskText.innerText = risk;
            if (riskIcon) riskIcon.className = 'fas fa-exclamation-circle';
        } else if (risk === 'MEDIUM' || risk === 'WARNING') {
            riskBadge.classList.add('risk-caution');
            riskText.innerText = 'WARNING';
            if (riskIcon) riskIcon.className = 'fas fa-exclamation-triangle';
        } else {
            riskText.innerText = 'SAFE';
            if (riskIcon) riskIcon.className = 'fas fa-check-circle';
        }
    }
}

// ==========================================================================
// 6. SUBTERRANEAN MINE NAVIGATION CANVAS (Dead-Reckoning 2D Map)
// ==========================================================================
const mineMapCanvas = document.getElementById('mineMapCanvas');
const mineMapCtx = mineMapCanvas?.getContext('2d');

let encoderHistory = [{ x: 80, y: 130 }];
let currentEncoderDist = 0.0;
let currentEncoderSpeed = 0.0;
let currentEncoderHeading = 90;

function updateEncoderTelemetry(enc) {
    if (!enc) return;

    currentEncoderDist = enc.dist ?? currentEncoderDist;
    currentEncoderSpeed = enc.speed ?? currentEncoderSpeed;
    currentEncoderHeading = enc.heading ?? currentEncoderHeading;

    setElText('encDist', currentEncoderDist.toFixed(1));
    setElText('encSpeed', currentEncoderSpeed.toFixed(2));
    setElText('encHeading', Math.round(currentEncoderHeading));
    setElText('encTicksL', enc.left_ticks ?? 0);
    setElText('encTicksR', enc.right_ticks ?? 0);

    if (!mineMapCanvas) return;
    const rad = currentEncoderHeading * (Math.PI / 180);
    const last = encoderHistory[encoderHistory.length - 1];
    const step = 0.8;
    const nx = Math.max(25, Math.min(mineMapCanvas.width - 25, last.x + Math.cos(rad) * step));
    const ny = Math.max(25, Math.min(mineMapCanvas.height - 25, last.y + Math.sin(rad) * step));

    encoderHistory.push({ x: nx, y: ny });
    if (encoderHistory.length > 300) encoderHistory.shift();
}

function resetMapTrace() {
    const w = mineMapCanvas ? mineMapCanvas.width : 400;
    const h = mineMapCanvas ? mineMapCanvas.height : 220;
    encoderHistory = [{ x: w / 4, y: h / 2 }];
}

function drawCoalMineMap() {
    if (!mineMapCtx || !mineMapCanvas) return;

    const w = mineMapCanvas.width;
    const h = mineMapCanvas.height;

    // SCADA Subterranean Deep Blue-Black Canvas
    mineMapCtx.fillStyle = '#060B12';
    mineMapCtx.fillRect(0, 0, w, h);

    // Subtle Industrial Coordinate Grid
    mineMapCtx.strokeStyle = 'rgba(38, 53, 69, 0.45)';
    mineMapCtx.lineWidth = 1;
    for (let x = 0; x < w; x += 32) {
        mineMapCtx.beginPath();
        mineMapCtx.moveTo(x, 0);
        mineMapCtx.lineTo(x, h);
        mineMapCtx.stroke();
    }
    for (let y = 0; y < h; y += 32) {
        mineMapCtx.beginPath();
        mineMapCtx.moveTo(0, y);
        mineMapCtx.lineTo(w, y);
        mineMapCtx.stroke();
    }

    // Mine Gallery Outlines (Subterranean Drift System)
    mineMapCtx.strokeStyle = 'rgba(255, 255, 255, 0.08)';
    mineMapCtx.lineWidth = 28;
    mineMapCtx.lineCap = 'round';
    mineMapCtx.lineJoin = 'round';

    mineMapCtx.beginPath();
    mineMapCtx.moveTo(40, h / 2);
    mineMapCtx.lineTo(w * 0.45, h / 2);
    mineMapCtx.lineTo(w * 0.65, h * 0.32);
    mineMapCtx.lineTo(w - 40, h * 0.32);
    mineMapCtx.stroke();

    mineMapCtx.beginPath();
    mineMapCtx.moveTo(w * 0.45, h / 2);
    mineMapCtx.lineTo(w * 0.45, h * 0.78);
    mineMapCtx.lineTo(w * 0.82, h * 0.78);
    mineMapCtx.stroke();

    // Gallery Floor
    mineMapCtx.strokeStyle = 'rgba(17, 28, 40, 0.95)';
    mineMapCtx.lineWidth = 22;
    mineMapCtx.stroke();

    // Historical Odometry Trajectory Trace
    if (encoderHistory.length > 1) {
        mineMapCtx.strokeStyle = '#20B9D2';
        mineMapCtx.lineWidth = 2;
        mineMapCtx.beginPath();
        mineMapCtx.moveTo(encoderHistory[0].x, encoderHistory[0].y);
        for (let i = 1; i < encoderHistory.length; i++) {
            mineMapCtx.lineTo(encoderHistory[i].x, encoderHistory[i].y);
        }
        mineMapCtx.stroke();
    }

    // Current Rover Position Beacon
    const current = encoderHistory[encoderHistory.length - 1];
    if (current) {
        mineMapCtx.save();
        mineMapCtx.translate(current.x, current.y);
        mineMapCtx.rotate(currentEncoderHeading * (Math.PI / 180));

        // Rover Chassis
        mineMapCtx.fillStyle = '#22B77A';
        mineMapCtx.fillRect(-7, -5, 14, 10);

        // Heading Vector
        mineMapCtx.strokeStyle = '#FFFFFF';
        mineMapCtx.lineWidth = 2;
        mineMapCtx.beginPath();
        mineMapCtx.moveTo(0, 0);
        mineMapCtx.lineTo(13, 0);
        mineMapCtx.stroke();

        mineMapCtx.restore();
    }
}

// ==========================================================================
// 7. YDLIDAR X2 RECTANGULAR 2D SLAM SCANNER
// ==========================================================================
const lidarCanvas = document.getElementById('lidarCanvas');
const lidarCtx = lidarCanvas?.getContext('2d');
let globalLidarPoints = [];

function updateLidarTelemetry(data) {
    const tag = document.getElementById('lidarStatusTag');
    const pointsTag = document.getElementById('lidarPointsTag');

    if (data.lidar && data.lidar.length > 0) {
        globalLidarPoints = data.lidar;
        const ptsCount = data.lidar.length;
        if (tag) tag.innerText = data.mode === 'SIMULATION' ? 'SIMULATED (ONLINE)' : 'ONLINE (HARDWARE)';
        if (pointsTag) pointsTag.innerText = `${data.mode === 'SIMULATION' ? 'SIM' : 'HARDWARE'} (${ptsCount} PTS)`;
    } else {
        globalLidarPoints = [];
        if (tag) tag.innerText = 'OFFLINE';
        if (pointsTag) pointsTag.innerText = 'STANDBY (0 PTS)';
    }
}

function drawRectangularLidar() {
    if (!lidarCtx || !lidarCanvas) return;

    const w = lidarCanvas.width;
    const h = lidarCanvas.height;

    // Deep Dark SCADA Viewport
    lidarCtx.fillStyle = '#060B12';
    lidarCtx.fillRect(0, 0, w, h);

    const rx = w / 2;
    const ry = h * 0.70;
    const pixelsPerMeter = Math.min(w, h) / 7.2;

    // Range Metric Rings (1m, 2m, 3m, 4m, 5m)
    lidarCtx.lineWidth = 1;
    [1, 2, 3, 4, 5].forEach(m => {
        const r = m * pixelsPerMeter;
        lidarCtx.strokeStyle = 'rgba(38, 53, 69, 0.4)';
        lidarCtx.beginPath();
        lidarCtx.arc(rx, ry, r, Math.PI, 0, false);
        lidarCtx.stroke();

        lidarCtx.fillStyle = 'rgba(101, 117, 134, 0.6)';
        lidarCtx.font = '9px JetBrains Mono, monospace';
        lidarCtx.fillText(`${m}m`, rx + 4, ry - r + 3);
    });

    // Forward Observation Angle Cone
    lidarCtx.strokeStyle = 'rgba(32, 185, 210, 0.15)';
    lidarCtx.beginPath();
    lidarCtx.moveTo(rx, ry);
    lidarCtx.lineTo(rx - pixelsPerMeter * 2.8, ry - pixelsPerMeter * 5.0);
    lidarCtx.moveTo(rx, ry);
    lidarCtx.lineTo(rx + pixelsPerMeter * 2.8, ry - pixelsPerMeter * 5.0);
    lidarCtx.stroke();

    // Plot LiDAR Distance Cloud Points
    let minObstacleDist = 999;

    if (globalLidarPoints.length > 0) {
        for (let pt of globalLidarPoints) {
            const angleDeg = pt[0];
            const distMM = pt[1];
            if (distMM <= 60 || distMM > 6500) continue;

            const distMeters = distMM / 1000.0;
            if (distMeters < minObstacleDist) minObstacleDist = distMeters;

            const rad = (angleDeg - 90) * (Math.PI / 180);
            const px = rx + Math.cos(rad) * (distMeters * pixelsPerMeter);
            const py = ry + Math.sin(rad) * (distMeters * pixelsPerMeter);

            if (distMeters < 0.8) {
                lidarCtx.fillStyle = '#E34D59';
                lidarCtx.fillRect(px - 1.5, py - 1.5, 3, 3);
            } else if (distMeters < 2.0) {
                lidarCtx.fillStyle = '#E8A23B';
                lidarCtx.fillRect(px - 1, py - 1, 2.5, 2.5);
            } else {
                lidarCtx.fillStyle = '#20B9D2';
                lidarCtx.fillRect(px - 1, py - 1, 2, 2);
            }
        }
    }

    // Proximity Alert Tag
    const proxEl = document.getElementById('lidarMinDist');
    const proxChip = document.getElementById('chipMinDist');
    if (proxEl) {
        if (minObstacleDist < 100) {
            proxEl.innerText = minObstacleDist.toFixed(2);
            if (proxChip) {
                if (minObstacleDist < 0.8) proxChip.className = 'lidar-pill proximity-alert';
                else proxChip.className = 'lidar-pill';
            }
        } else {
            proxEl.innerText = '--';
            if (proxChip) proxChip.className = 'lidar-pill';
        }
    }

    // Rover Sensor Turret Indicator
    lidarCtx.fillStyle = '#172433';
    lidarCtx.beginPath();
    lidarCtx.arc(rx, ry, 8, 0, Math.PI * 2);
    lidarCtx.fill();

    lidarCtx.strokeStyle = '#20B9D2';
    lidarCtx.lineWidth = 2;
    lidarCtx.stroke();

    lidarCtx.strokeStyle = '#E6EDF3';
    lidarCtx.lineWidth = 1.5;
    lidarCtx.beginPath();
    lidarCtx.moveTo(rx, ry);
    lidarCtx.lineTo(rx, ry - 14);
    lidarCtx.stroke();
}

function resizeCanvases() {
    [mineMapCanvas, lidarCanvas].forEach(c => {
        if (c && c.parentElement) {
            const rect = c.parentElement.getBoundingClientRect();
            if (rect.width > 0 && rect.height > 0) {
                c.width = rect.width;
                c.height = rect.height;
            }
        }
    });
}
window.addEventListener('resize', resizeCanvases);

function renderCanvasFrames() {
    drawCoalMineMap();
    drawRectangularLidar();
    requestAnimationFrame(renderCanvasFrames);
}

// ==========================================================================
// 8. CAMERA STREAM, AUTO-RECOVERY & TFLITE HUMAN DETECTION
// ==========================================================================
let cameraStatusInterval = null;
let lastKnownVideoConnected = null;

function formatEpochTime(epochSec) {
    if (!epochSec) return 'Never';
    try {
        return new Date(epochSec * 1000).toLocaleTimeString('en-GB', {
            hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false
        });
    } catch (e) {
        return 'Unknown';
    }
}

function connectCamera() {
    const streamImg = document.getElementById('cameraStream');
    if (streamImg) {
        streamImg.src = `/video_feed?t=${Date.now()}`;
    }
}

function showVideoUnavailable(comm) {
    const placeholder = document.getElementById('videoPlaceholder');
    const streamImg = document.getElementById('cameraStream');
    const liveTag = document.getElementById('cameraLiveTag');
    const offTitle = document.getElementById('videoOfflineTitle');
    const offSub = document.getElementById('videoOfflineSub');
    const lastConnEl = document.getElementById('videoLastConnected');

    if (streamImg) {
        streamImg.style.display = 'none';
        if (streamImg.getAttribute('src')) {
            streamImg.removeAttribute('src');
        }
    }
    if (placeholder) placeholder.style.display = 'flex';
    if (liveTag) liveTag.style.display = 'none';
    if (offTitle) offTitle.innerText = 'NETWORK VIDEO UNAVAILABLE';
    if (offSub) {
        offSub.innerText = comm?.lora_connected
            ? 'Wi-Fi video offline — receiving live telemetry via LoRa fallback.'
            : 'Wi-Fi video offline — waiting for Raspberry Pi network recovery.';
    }
    if (lastConnEl) {
        const lastTs = comm?.last_video_connected_time;
        lastConnEl.innerText = `Last video connection: ${lastTs ? formatEpochTime(lastTs) : 'Never'}`;
    }

    if (cameraStatusInterval) {
        clearInterval(cameraStatusInterval);
        cameraStatusInterval = null;
    }
}

function onCameraLoad() {
    const placeholder = document.getElementById('videoPlaceholder');
    const streamImg = document.getElementById('cameraStream');
    const liveTag = document.getElementById('cameraLiveTag');

    if (placeholder) placeholder.style.display = 'none';
    if (streamImg) streamImg.style.display = 'block';
    if (liveTag) liveTag.style.display = 'inline-flex';

    if (cameraStatusInterval) clearInterval(cameraStatusInterval);
    cameraStatusInterval = setInterval(fetchCameraStatus, 1000);
}

function onCameraError() {
    showVideoUnavailable(null);
}

async function fetchCameraStatus() {
    try {
        const res = await fetch('/api/camera_status');
        if (!res.ok) return;
        const data = await res.json();

        const countSpan = document.getElementById('humanCount');
        const badge = document.getElementById('detectionBadge');
        const cnt = data.humans_detected ?? data.count ?? 0;

        if (countSpan) countSpan.innerText = cnt;
        if (badge) {
            if (cnt > 0) badge.classList.add('detected');
            else badge.classList.remove('detected');
        }
    } catch (err) {
        // Silent catch
    }
}

// ==========================================================================
// 9. SIDEBAR DRAWER: CONTROLS, SCENARIOS & ACTUATORS
// ==========================================================================
function toggleSidebar() {
    const drawer = document.getElementById('sidebarDrawer');
    const backdrop = document.getElementById('sidebarBackdrop');
    if (!drawer) return;

    drawer.classList.toggle('open');
    if (backdrop) backdrop.classList.toggle('active');
}

function switchSidebarTab(tabName) {
    const tabControls = document.getElementById('tabControls');
    const tabAlerts = document.getElementById('tabAlerts');
    const secControls = document.getElementById('sbSectionControls');
    const secAlerts = document.getElementById('sbSectionAlerts');

    if (tabName === 'controls') {
        if (tabControls) tabControls.className = 'sidebar-tab-btn active';
        if (tabAlerts) tabAlerts.className = 'sidebar-tab-btn';
        if (secControls) secControls.style.display = 'flex';
        if (secAlerts) secAlerts.style.display = 'none';
    } else {
        if (tabControls) tabControls.className = 'sidebar-tab-btn';
        if (tabAlerts) tabAlerts.className = 'sidebar-tab-btn active';
        if (secControls) secControls.style.display = 'none';
        if (secAlerts) secAlerts.style.display = 'flex';
    }
}

async function setRoverMode(mode) {
    try {
        const res = await fetch('/api/mode', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode })
        });
        const d = await res.json();

        const btnSim = document.getElementById('btnModeSim');
        const btnHw = document.getElementById('btnModeHw');
        if (btnSim && btnHw) {
            btnSim.classList.toggle('active', mode === 'SIMULATION');
            btnHw.classList.toggle('active', mode === 'HARDWARE');
        }

        fetchTelemetry();
    } catch (e) {
        console.warn('Mode switch error:', e);
    }
}

async function setScenario(scenario) {
    try {
        const res = await fetch('/api/simulation/scenario', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ scenario })
        });
        const d = await res.json();

        ['normal', 'rising_methane', 'rising_co', 'fire', 'disconnected'].forEach(s => {
            const btn = document.getElementById(`sc_${s}`);
            if (btn) btn.classList.toggle('active', s === scenario);
        });

        fetchTelemetry();
    } catch (e) {
        console.warn('Scenario switch error:', e);
    }
}

async function togglePeripheral(type) {
    peripheralState[type] = !peripheralState[type];
    const newState = peripheralState[type];

    const btn = document.getElementById(`btn${type.charAt(0) + type.slice(1).toLowerCase()}`);
    if (btn) {
        btn.classList.toggle('active', newState);
        const pill = btn.querySelector('.p-status');
        if (pill) {
            pill.innerText = newState ? 'ON' : 'OFF';
        }
    }

    try {
        await fetch(`/api/control/${type.toLowerCase()}_${newState ? 'on' : 'off'}`, { method: 'POST' });
    } catch (err) {
        console.warn('Control command error:', err);
    }
}

function updateServo(axis, val) {
    const el = document.getElementById(`${axis}Val`);
    if (el) el.innerText = `${val}°`;
}

function setGimbalPreset(pan, tilt) {
    const pSlider = document.getElementById('panSlider');
    const tSlider = document.getElementById('tiltSlider');
    if (pSlider) { pSlider.value = pan; updateServo('pan', pan); }
    if (tSlider) { tSlider.value = tilt; updateServo('tilt', tilt); }
}

function updateDistances(dist) {
    const getVal = (v) => (v !== null && v !== undefined && !isNaN(v)) ? v : 'N/A';
    setElText('distFront', getVal(dist?.front));
    setElText('distLeft', getVal(dist?.left));
    setElText('distRight', getVal(dist?.right));
    setElText('distRear', getVal(dist?.rear));
}

// ==========================================================================
// 10. AI 7-MODEL PREDICTIVE SUITE MODAL
// ==========================================================================
function toggleAiModal() {
    const modal = document.getElementById('aiModal');
    if (modal) modal.classList.toggle('active');
}

function closeAiModal(e) {
    const modal = document.getElementById('aiModal');
    if (modal) modal.classList.remove('active');
}

// ==========================================================================
// 11. ALERTS LOGGING & ARBITRATION
// ==========================================================================
function triggerAlert(key, message) {
    const now = Date.now();
    if (lastAlertTime[key] && now - lastAlertTime[key] < 12000) return;
    lastAlertTime[key] = now;

    const container = document.getElementById('alertMessages');
    if (!container) return;

    const isCrit = message.includes('CRITICAL') || message.includes('SHUTDOWN') || message.includes('EVACUATE');
    const timeStr = new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' });

    const item = document.createElement('div');
    item.className = `alert-record ${isCrit ? 'crit' : ''}`;
    item.innerHTML = `
        <div class="alert-record-top">
            <span><i class="fas ${isCrit ? 'fa-skull-crossbones' : 'fa-exclamation-triangle'}"></i> ${isCrit ? 'CRITICAL INCIDENT' : 'SAFETY WARNING'}</span>
            <span>${timeStr}</span>
        </div>
        <div class="alert-record-msg">${message}</div>
    `;

    container.prepend(item);

    while (container.children.length > 25) {
        container.removeChild(container.lastChild);
    }

    alertCount++;
    const badge = document.getElementById('sidebarAlertBadge');
    const sbCount = document.getElementById('sbAlertCount');
    if (badge) {
        badge.style.display = 'inline-block';
        badge.innerText = alertCount;
    }
    if (sbCount) sbCount.innerText = alertCount;
}

function clearAlerts() {
    const container = document.getElementById('alertMessages');
    if (container) {
        container.innerHTML = `
            <div style="color:var(--text-muted); font-size:11px; text-align:center; padding:16px;">
                <i class="fas fa-check-circle" style="color:var(--safe); font-size:20px; margin-bottom:6px; display:block;"></i>
                All sensors nominal. No active threshold violations.
            </div>
        `;
    }
    alertCount = 0;
    const badge = document.getElementById('sidebarAlertBadge');
    const sbCount = document.getElementById('sbAlertCount');
    if (badge) badge.style.display = 'none';
    if (sbCount) sbCount.innerText = '0';
}

function updateCommunicationStatus(data) {
    const comm = data.communication || {};
    const isSim = data.mode === 'SIMULATION';
    const commMode = comm.communication_mode || 'DISCONNECTED';

    const hdrPill = document.getElementById('hwCommMode');
    const hdrTxt = document.getElementById('txtHwCommMode');
    const modeBadge = document.getElementById('commModeBadge');
    const loraEl = document.getElementById('commLoraStatus');
    const videoEl = document.getElementById('commVideoStatus');
    const lastRxEl = document.getElementById('commLastRx');
    const pktStatsEl = document.getElementById('commPacketStats');
    const freshEl = document.getElementById('commFreshnessBadge');

    if (isSim) {
        if (hdrPill && hdrTxt) {
            hdrPill.className = 'hw-indicator sim';
            hdrTxt.innerText = 'LINK: SIMULATED';
        }
        if (modeBadge) {
            modeBadge.className = 'comm-mode-badge mode-sim';
            modeBadge.innerText = 'SIMULATION MODE';
        }
    } else if (commMode === 'NETWORK') {
        if (hdrPill && hdrTxt) {
            hdrPill.className = 'hw-indicator online';
            hdrTxt.innerText = 'LINK: NETWORK';
        }
        if (modeBadge) {
            modeBadge.className = 'comm-mode-badge mode-network';
            modeBadge.innerText = 'NETWORK MODE';
        }
    } else if (commMode === 'LORA_FALLBACK') {
        if (hdrPill && hdrTxt) {
            hdrPill.className = 'hw-indicator sim';
            hdrTxt.innerText = 'LINK: LORA FALLBACK';
        }
        if (modeBadge) {
            modeBadge.className = 'comm-mode-badge mode-lora';
            modeBadge.innerText = 'LORA FALLBACK MODE';
        }
    } else {
        if (hdrPill && hdrTxt) {
            hdrPill.className = 'hw-indicator offline';
            hdrTxt.innerText = 'LINK: DISCONNECTED';
        }
        if (modeBadge) {
            modeBadge.className = 'comm-mode-badge mode-disconnected';
            modeBadge.innerText = 'DISCONNECTED MODE';
        }
    }

    if (loraEl) {
        if (comm.lora_connected) {
            loraEl.className = 'comm-item ok';
            loraEl.innerText = 'LoRa: Receiving';
        } else {
            loraEl.className = 'comm-item down';
            loraEl.innerText = 'LoRa: No Packets';
        }
    }

    if (videoEl) {
        if (comm.video_connected) {
            videoEl.className = 'comm-item ok';
            videoEl.innerText = 'Video: Live';
        } else {
            videoEl.className = 'comm-item down';
            videoEl.innerText = 'Video: Unavailable';
        }
    }

    if (lastRxEl) {
        const age = comm.last_packet_age_s;
        const rxTimeStr = comm.last_packet_rx_time ? formatEpochTime(comm.last_packet_rx_time) : '--:--:--';
        lastRxEl.innerText = age !== null && age !== undefined ? `Last Rx: ${rxTimeStr} (${age.toFixed(0)}s)` : 'Last Rx: --';
    }

    if (pktStatsEl) {
        const valid = comm.packets_valid ?? 0;
        const invalid = comm.invalid_packets ?? 0;
        const lost = comm.packets_lost;
        pktStatsEl.innerText = lost !== null && lost !== undefined
            ? `Pkts: ${valid} | Err: ${invalid} | Lost: ${lost}`
            : `Pkts: ${valid} | Err: ${invalid}`;
    }

    if (freshEl) {
        if (isSim) {
            freshEl.className = 'comm-freshness-chip freshness-live';
            freshEl.innerText = data.simulation_scenario === 'disconnected' ? 'SIM OFFLINE' : 'SIM LIVE';
        } else {
            const freshness = (comm.data_freshness || 'MISSING').toUpperCase();
            freshEl.className = `comm-freshness-chip freshness-${freshness.toLowerCase()}`;
            freshEl.innerText = freshness === 'STALE' ? 'STALE DATA' : freshness;
        }
    }

    // Never show a frozen frame when remote video is down; auto-reconnect when recovered
    const videoActive = Boolean(comm.video_connected || data.hardware_status?.camera_active);
    const streamImg = document.getElementById('cameraStream');
    if (!videoActive) {
        showVideoUnavailable(comm);
    } else if (lastKnownVideoConnected === false || (streamImg && streamImg.style.display === 'none')) {
        connectCamera();
    }
    lastKnownVideoConnected = videoActive;

    // Surface stale telemetry warning clearly in HARDWARE mode
    if (!isSim && comm.data_stale && commMode === 'DISCONNECTED') {
        const reasonEl = document.getElementById('hazardReason');
        const titleEl = document.getElementById('hazardTitle');
        const bar = document.getElementById('hazardAnnunciator');
        const lastRxStr = comm.last_packet_rx_time ? formatEpochTime(comm.last_packet_rx_time) : 'Never';
        if (titleEl && (!data.hazard_assessment?.active_alarms?.length)) {
            titleEl.innerText = 'COMMUNICATION LOST (STALE)';
        }
        if (reasonEl && (!data.hazard_assessment?.active_alarms?.length)) {
            reasonEl.innerText = `No fresh LoRa packets. Displaying preserved values marked STALE (Last valid packet: ${lastRxStr}).`;
        }
        if (bar && (!data.hazard_assessment?.active_alarms?.length)) {
            bar.className = 'hazard-annunciator state-warning';
        }
    }
}

// ==========================================================================
// 12. TELEMETRY POLLING DISPATCHER
// ==========================================================================
async function fetchTelemetry() {
    try {
        const res = await fetch('/api/telemetry');
        if (!res.ok) return;
        const data = await res.json();

        // 1. Atmospheric Instruments (Left Column)
        const temp = data.sensors?.temp_c ?? data.env?.temp ?? null;
        updateGauge({
            id: 'temperature', cardId: 'cardTemp', fillId: 'fillTemp', needleId: 'needleTemp', statusId: 'statusTemp',
            title: 'Temperature', val: temp, min: 0, max: 60, warnThresh: THRESHOLDS.temp_warn, critThresh: THRESHOLDS.temp_crit,
            unit: '°C', precision: 1
        });

        const hum = data.sensors?.humidity_pct ?? data.env?.hum ?? null;
        updateGauge({
            id: 'humidity', cardId: 'cardHum', fillId: 'fillHum', needleId: 'needleHum', statusId: 'statusHum',
            title: 'Humidity', val: hum, min: 0, max: 100, warnThresh: THRESHOLDS.hum_warn, critThresh: THRESHOLDS.hum_crit,
            unit: '%', precision: 1
        });

        const press = data.sensors?.pressure_hpa ?? data.env?.pressure ?? null;
        updateGauge({
            id: 'pressure', cardId: 'cardPress', fillId: 'fillPress', needleId: 'needlePress', statusId: 'statusPress',
            title: 'Pressure', val: press, min: 900, max: 1100, warnThresh: THRESHOLDS.press_high, critThresh: null,
            unit: 'hPa', precision: 0
        });

        // 2. Gas Sensors & ML Forecasts (Right Column)
        updateGasSensors(data);

        // 3. Central SCADA Hazard Annunciator Bar
        updateCentralHazardAnnunciator(data);

        // 4. Header Hardware Ribbon & Communication Status
        updateHeaderStatus(data);
        updateCommunicationStatus(data);

        // 5. Subterranean Mine Map Navigation
        updateEncoderTelemetry(data.encoder);

        // 6. YDLIDAR Telemetry
        updateLidarTelemetry(data);

        // 7. Ultrasonic Collision Distances
        updateDistances(data.dist);

        // 8. Ingest Hazard Alarms
        if (data.hazard_assessment?.active_alarms) {
            data.hazard_assessment.active_alarms.forEach(a => triggerAlert('alarm', `🚨 STATUTORY: ${a}`));
        }
        if (data.hazard_assessment?.predictive_warnings) {
            data.hazard_assessment.predictive_warnings.forEach(w => triggerAlert('warn', `🔮 PREDICTION: ${w}`));
        }

    } catch (err) {
        console.warn('Telemetry poll warning:', err);
    }
}

// Helper utility
function setElText(id, text) {
    const el = document.getElementById(id);
    if (el) el.innerText = text;
}

// ==========================================================================
// 13. DOM READY INITIALIZATION
// ==========================================================================
window.addEventListener('DOMContentLoaded', () => {
    connectCamera();
    resizeCanvases();
    renderCanvasFrames();

    fetchTelemetry();
    setInterval(fetchTelemetry, 2500);
});
