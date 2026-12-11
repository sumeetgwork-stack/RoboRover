"""
Robo Rover — Sensor Simulation & Test Engine
Generates 5-second sensor cycles, runs ML inference, and logs to SQLite during SIMULATION mode.
"""

import math
import time
from threading import Thread
from typing import Optional
import config
from core.telemetry_state import state
from core.database import db
from ml.engine import IntegratedRescueEngine
from simulation.scenarios import get_scenario_reading


class SensorSimulator:
    def __init__(self, ml_engine: Optional[IntegratedRescueEngine] = None):
        self.ml_engine = ml_engine or IntegratedRescueEngine()
        self.running = False
        self.thread: Optional[Thread] = None
        self.step = 0
        self.interval = config.SAMPLE_INTERVAL

    def set_scenario(self, scenario_name: str):
        """Switches current test scenario and resets scenario step."""
        state.set_scenario(scenario_name)
        self.step = 0
        print(f"[SensorSimulator] Switched scenario to: {scenario_name}")

    def start(self):
        if not self.running:
            self.running = True
            self.thread = Thread(target=self._run_loop, daemon=True)
            self.thread.start()

    def stop(self):
        self.running = False

    def _generate_simulated_lidar(self) -> list:
        """Generates realistic 2D tunnel scan points for simulation display."""
        points = []
        for a in range(0, 360, 2):
            rad = math.radians(a)
            # Simulate a 3.5m wide rectangular mine gallery
            # Tunnel along Y axis, walls along X = +/- 1.75m
            cos_a = abs(math.cos(rad))
            dist_m = 1.75 / max(0.2, cos_a) + (math.sin(a * 0.1) * 0.1)
            dist_mm = int(min(6000, dist_m * 1000))
            points.append([a, dist_mm])
        return points

    def _run_loop(self):
        """5-second synchronous simulation loop."""
        print("[SensorSimulator] Background simulation loop started (5.0s interval).")

        while self.running:
            cycle_start = time.time()

            if state.mode == "SIMULATION":
                self.step += 1
                scenario = state.simulation_scenario

                # 1. Generate scenario sensor reading
                readings = get_scenario_reading(scenario, self.step)

                # 2. Update telemetry sensors
                state.update_sensors(readings)

                # 3. Execute 7-model ML evaluation & hazard assessment
                ml_res = self.ml_engine.evaluate_cycle(readings)

                # 4. Update forecasts & hazard in state
                state.update_forecasts(ml_res.get("forecasts", {}))
                state.update_hazard(ml_res.get("hazard_assessment", {}))
                state.update_hardware_status(
                    ml_engine_ready=(ml_res.get("status") == "OPERATIONAL"),
                    ml_buffer_count=ml_res.get("buffer_count", 0),
                    arduino_connected=False if scenario == "disconnected" else True,
                    arduino_port="Simulated" if scenario != "disconnected" else "Disconnected"
                )

                # Update simulated odometry (traveling down mine tunnel)
                if scenario != "disconnected":
                    new_dist = round(state.encoder["dist"] + 0.15, 2)
                    state.update_encoder(
                        dist=new_dist,
                        speed=0.30,
                        heading=(state.encoder["heading"] + 1) % 360,
                        left_ticks=state.encoder["left_ticks"] + 12,
                        right_ticks=state.encoder["right_ticks"] + 12
                    )
                    state.update_ultrasonic(front=145, left=85, right=90, rear=180)
                    if not state.hardware_status["lidar_connected"]:
                        state.update_lidar(self._generate_simulated_lidar(), connected=True)
                else:
                    state.update_ultrasonic(front=None, left=None, right=None, rear=None)
                    state.update_lidar([], connected=False)

                # 5. Log record to SQLite database
                snapshot = state.get_snapshot()
                try:
                    db.log_cycle(snapshot)
                except Exception as e:
                    print(f"[SensorSimulator] DB log error: {e}")

                status_tag = ml_res.get("status")
                alert_tag = ml_res.get("hazard_assessment", {}).get("alert_name", "NORMAL")
                ch4_val = readings.get("ch4_pct")
                co_val = readings.get("co_ppm")
                ch4_str = f"{ch4_val:.2f}%" if ch4_val is not None else "N/A"
                co_str = f"{co_val:.1f} ppm" if co_val is not None else "N/A"
                print(f"[SIMULATION:{scenario.upper()}] Step {self.step:2d} | CH4={ch4_str} | CO={co_str} | Status={status_tag} | Alert={alert_tag}")

            # Maintain exact 5-second pacing
            elapsed = time.time() - cycle_start
            sleep_time = max(0.1, self.interval - elapsed)
            time.sleep(sleep_time)
