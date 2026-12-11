"""
Robo Rover — AI Human Detection Module
Preserved and optimized for cross-platform deployment (Windows & Raspberry Pi 5).
Uses TFLite MobileNet SSD v1 to detect humans in the optical camera feed.
Supports ai-edge-litert, tflite-runtime, and tensorflow runtimes.
"""

import os
import time
import cv2
import numpy as np
from threading import Lock, Thread
from typing import List, Tuple, Optional
import config
from core.telemetry_state import state


class HumanDetector:
    def __init__(self, model_dir: Optional[str] = None):
        self.model_dir = str(model_dir or config.MODELS_DIR)
        self.model_path = os.path.join(self.model_dir, "detect.tflite")
        self.label_path = os.path.join(self.model_dir, "labelmap.txt")

        self.interpreter = None
        self.labels = []
        self.floating_model = False
        self.model_width = 300
        self.model_height = 300
        self.input_details = None
        self.output_details = None
        self.boxes_idx = None
        self.classes_idx = None
        self.scores_idx = None
        self.is_loaded = False

        self.min_confidence = 0.50
        self.nms_threshold = 0.40

        # Thread-safe detection caches
        self.cached_detections: List[Tuple[int, int, int, int, float]] = []
        self.cached_lock = Lock()
        self.pending_frame = None
        self.pending_lock = Lock()
        self.inference_thread = None
        self.running = False
        self._last_err_time = 0.0

        self._init_model()

    def _init_model(self):
        """
        Attempts to load TFLite interpreter from:
        1. ai_edge_litert (modern Google LiteRT for Python 3.11/3.12 on Windows & Raspberry Pi 5)
        2. tflite_runtime (traditional Raspberry Pi OS runtime)
        3. tensorflow (full TensorFlow fallback)
        """
        if not os.path.exists(self.model_path):
            print(f"[HumanDetector] Warning: Model file not found at {self.model_path}")
            return

        Interpreter = None
        backend = None

        # 1. Try Google ai_edge_litert (preferred for RPi 5 and Windows)
        try:
            from ai_edge_litert.interpreter import Interpreter
            backend = "ai_edge_litert"
        except (ImportError, ModuleNotFoundError):
            pass

        # 2. Try tflite_runtime (standard Raspberry Pi OS package)
        if Interpreter is None:
            try:
                from tflite_runtime.interpreter import Interpreter
                backend = "tflite_runtime"
            except (ImportError, ModuleNotFoundError):
                pass

        # 3. Try full TensorFlow
        if Interpreter is None:
            try:
                import tensorflow as tf
                Interpreter = tf.lite.Interpreter
                backend = "tensorflow.lite"
            except (ImportError, ModuleNotFoundError):
                pass

        if Interpreter is None:
            print("[HumanDetector] Notice: Neither 'ai-edge-litert', 'tflite-runtime', nor 'tensorflow' is installed.")
            print("[HumanDetector] -> To enable vision AI on Windows/RPi: pip install ai-edge-litert (or sudo apt install python3-tflite-runtime)")
            print("[HumanDetector] Vision AI running in passthrough mode (video feed active without AI bounding boxes).")
            self.is_loaded = False
            return

        try:
            # Use 2 worker threads on CPU (optimized for Raspberry Pi 5 quad-core Cortex-A76)
            try:
                self.interpreter = Interpreter(model_path=self.model_path, num_threads=2)
            except TypeError:
                self.interpreter = Interpreter(model_path=self.model_path)

            self.interpreter.allocate_tensors()
            self.input_details = self.interpreter.get_input_details()
            self.output_details = self.interpreter.get_output_details()
            self.model_height = self.input_details[0]['shape'][1]
            self.model_width = self.input_details[0]['shape'][2]
            self.floating_model = (self.input_details[0]['dtype'] == np.float32)

            # Map output indices by shape for cross-platform stability
            self.boxes_idx = self.output_details[0]['index']
            self.classes_idx = self.output_details[1]['index']
            self.scores_idx = self.output_details[2]['index']

            for d in self.output_details:
                s = d['shape']
                if len(s) == 3 and s[2] == 4:
                    self.boxes_idx = d['index']
                elif len(s) == 2:
                    # Determine if classes or scores by name or order
                    if 'PostProcess:1' in d.get('name', ''):
                        self.classes_idx = d['index']
                    elif 'PostProcess:2' in d.get('name', ''):
                        self.scores_idx = d['index']

            if os.path.exists(self.label_path):
                with open(self.label_path, 'r', encoding='utf-8') as f:
                    self.labels = [line.strip() for line in f.readlines()]
            else:
                self.labels = ['???', 'person']

            self.is_loaded = True
            print(f"[HumanDetector] ✓ Model successfully loaded via {backend}: {self.model_width}x{self.model_height}, floating={self.floating_model}")
        except Exception as e:
            print(f"[HumanDetector] Error initializing TFLite model ({e}). Passthrough mode active.")
            self.is_loaded = False

    def start(self):
        """Starts the decoupled background inference worker."""
        if not self.running:
            self.running = True
            self.inference_thread = Thread(target=self._inference_loop, daemon=True)
            self.inference_thread.start()

    def stop(self):
        self.running = False

    def submit_frame(self, frame: np.ndarray):
        """Submits the latest captured frame for asynchronous AI analysis."""
        if frame is None or not self.is_loaded:
            return
        with self.pending_lock:
            if self.pending_frame is None:
                self.pending_frame = frame.copy()

    def get_detections(self) -> List[Tuple[int, int, int, int, float]]:
        """Returns the most recently computed detection bounding boxes (xmin, ymin, w, h, conf)."""
        with self.cached_lock:
            return list(self.cached_detections)

    def _inference_loop(self):
        """Background thread executing inference without blocking the 30 FPS video feed."""
        while self.running:
            frame_to_process = None
            with self.pending_lock:
                if self.pending_frame is not None:
                    frame_to_process = self.pending_frame
                    self.pending_frame = None

            if frame_to_process is None or not self.is_loaded:
                time.sleep(0.02)
                continue

            try:
                imH, imW, _ = frame_to_process.shape
                frame_rgb = cv2.cvtColor(frame_to_process, cv2.COLOR_BGR2RGB)
                frame_resized = cv2.resize(frame_rgb, (self.model_width, self.model_height))
                input_data = np.expand_dims(frame_resized, axis=0)

                if self.floating_model:
                    input_data = (np.float32(input_data) - 127.5) / 127.5
                elif self.input_details[0]['dtype'] == np.uint8:
                    input_data = input_data.astype(np.uint8)

                self.interpreter.set_tensor(self.input_details[0]['index'], input_data)
                self.interpreter.invoke()

                boxes = self.interpreter.get_tensor(self.boxes_idx)[0]
                classes = self.interpreter.get_tensor(self.classes_idx)[0]
                scores = self.interpreter.get_tensor(self.scores_idx)[0]

                candidate_boxes = []
                candidate_scores = []

                for i in range(len(scores)):
                    conf = float(scores[i])
                    if self.min_confidence < conf <= 1.0:
                        class_id = int(classes[i])
                        # In COCO MobileNet SSD: category 1 is person (class_id=0 or label 'person')
                        is_person = (
                            class_id == 0 or
                            (class_id < len(self.labels) and self.labels[class_id] == 'person') or
                            (class_id + 1 < len(self.labels) and self.labels[class_id + 1] == 'person')
                        )
                        if is_person:
                            ymin = int(max(0, boxes[i][0] * imH))
                            xmin = int(max(0, boxes[i][1] * imW))
                            ymax = int(min(imH, boxes[i][2] * imH))
                            xmax = int(min(imW, boxes[i][3] * imW))
                            w = xmax - xmin
                            h = ymax - ymin
                            if w > 5 and h > 5:
                                candidate_boxes.append([xmin, ymin, w, h])
                                candidate_scores.append(conf)

                new_detections = []
                if candidate_boxes:
                    nms_indices = cv2.dnn.NMSBoxes(candidate_boxes, candidate_scores, self.min_confidence, self.nms_threshold)
                    if len(nms_indices) > 0:
                        indices = nms_indices.flatten() if hasattr(nms_indices, 'flatten') else nms_indices
                        for idx in indices:
                            new_detections.append((*candidate_boxes[idx], candidate_scores[idx]))

                with self.cached_lock:
                    self.cached_detections = new_detections

                last_seen = time.strftime('%H:%M:%S') if new_detections else state.human_detection.get("last_seen")
                state.update_human_detection(
                    count=len(new_detections),
                    last_seen=last_seen,
                    fps=state.human_detection.get("fps", 0.0)
                )

            except Exception as e:
                now = time.time()
                if now - self._last_err_time > 10.0:
                    print(f"[HumanDetector] Inference worker warning: {e}")
                    self._last_err_time = now

            time.sleep(0.01)

    def draw_overlays(self, frame: np.ndarray, fps: float) -> np.ndarray:
        """
        Renders refined industrial bounding boxes, corner brackets, and confidence tags on detected humans.
        Does not pollute the frame with clunky full-screen borders or corner HUD boxes (handled cleanly by SCADA UI).
        """
        if frame is None or frame.size == 0:
            return frame

        detections = self.get_detections()
        imH, imW, _ = frame.shape

        for (xmin, ymin, w, h, conf) in detections:
            xmin = max(0, min(imW - 2, xmin))
            ymin = max(0, min(imH - 2, ymin))
            xmax = max(xmin + 1, min(imW - 1, xmin + w))
            ymax = max(ymin + 1, min(imH - 1, ymin + h))

            box_color = (0, 220, 110)  # Safe Green / SCADA Accent (BGR)
            thickness = 2
            corner_len = min(20, max(6, (xmax - xmin) // 4))

            # Semi-transparent detection region tint
            overlay = frame.copy()
            cv2.rectangle(overlay, (xmin, ymin), (xmax, ymax), box_color, 1)
            cv2.addWeighted(overlay, 0.25, frame, 0.75, 0, frame)

            # Precision corner brackets
            cv2.line(frame, (xmin, ymin), (xmin + corner_len, ymin), box_color, thickness)
            cv2.line(frame, (xmin, ymin), (xmin, ymin + corner_len), box_color, thickness)
            cv2.line(frame, (xmax, ymin), (xmax - corner_len, ymin), box_color, thickness)
            cv2.line(frame, (xmax, ymin), (xmax, ymin + corner_len), box_color, thickness)
            cv2.line(frame, (xmin, ymax), (xmin + corner_len, ymax), box_color, thickness)
            cv2.line(frame, (xmin, ymax), (xmin, ymax - corner_len), box_color, thickness)
            cv2.line(frame, (xmax, ymax), (xmax - corner_len, ymax), box_color, thickness)
            cv2.line(frame, (xmax, ymax), (xmax, ymax - corner_len), box_color, thickness)

            # Target annotation label
            label_text = f"PERSON {int(conf * 100)}%"
            (tw, th), _ = cv2.getTextSize(label_text, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
            label_y = max(ymin - 6, th + 6)
            cv2.rectangle(frame, (xmin, label_y - th - 4), (xmin + tw + 8, label_y + 3), (12, 20, 30), cv2.FILLED)
            cv2.rectangle(frame, (xmin, label_y - th - 4), (xmin + tw + 8, label_y + 3), box_color, 1)
            cv2.putText(frame, label_text, (xmin + 4, label_y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (230, 240, 245), 1, cv2.LINE_AA)

        return frame
