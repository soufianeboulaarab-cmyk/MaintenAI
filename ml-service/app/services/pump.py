import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn

MODEL_VERSION = "nln-emp-motor4-random-forest-v1"
RMS_COLUMNS = ["pump_ch4_rms_g", "pump_ch5_rms_g"]
REFERENCE_SAMPLES = 30  # 60 simulated seconds at a two-second cadence.
FLOW_WINDOW = 10
FLOW_THRESHOLD = 0.03
VIBRATION_SUPPORT = 0.05
VIBRATION_PEAK = 0.50


class PumpReplay:
    def __init__(self, directory: Path):
        report = json.loads((directory / "training.json").read_text(encoding="utf-8"))
        replay = json.loads((directory / "replay.json").read_text(encoding="utf-8"))
        with (directory / "random-forest.joblib").open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if (
                digest != report["model_sha256"] or digest != replay["model_sha256"]
                or report["version"] != MODEL_VERSION or report["sklearn_version"] != sklearn.__version__
                or report["window_seconds"] != 2 or replay["sample_period_seconds"] != 2
            ):
                raise ValueError("Le modèle Motor 4 et son rejeu sont incompatibles.")
            stream.seek(0)
            self.model = joblib.load(stream)

        self.observations = replay["observations"]
        self.features = pd.DataFrame([row["features"] for row in self.observations], columns=report["features"])
        self.flow = np.asarray([row["flowLMin"] for row in self.observations], dtype=float)
        self.vibrations = self.features[RMS_COLUMNS].to_numpy()
        if (
            len(self.observations) <= REFERENCE_SAMPLES
            or not np.isfinite(self.features.to_numpy()).all()
            or not np.isfinite(self.flow).all()
            or np.any(self.flow <= 0) or np.any(self.vibrations <= 0)
            or list(self.model.feature_names_in_) != list(self.features.columns)
            or set(self.model.classes_) != {"healthy", "unbalance", "cavitation"}
        ):
            raise ValueError("Le rejeu Motor 4 contient des mesures ou des variables invalides.")
        reference = slice(REFERENCE_SAMPLES // 2, REFERENCE_SAMPLES)
        self.reference_flow = float(np.median(self.flow[reference]))
        self.reference_vibrations = np.median(self.vibrations[reference], axis=0)

    def replay_index(self, sequence: int) -> int:
        if sequence < REFERENCE_SAMPLES:
            return sequence
        cycle_length = len(self.observations) - REFERENCE_SAMPLES
        return REFERENCE_SAMPLES + (sequence - REFERENCE_SAMPLES) % cycle_length

    def step(self, sequence: int) -> dict:
        index = self.replay_index(sequence)
        observation = self.observations[index]
        scores = self.model.predict_proba(self.features.iloc[[index]])[0]
        winner = int(np.argmax(scores))
        types = []
        if sequence > REFERENCE_SAMPLES:
            history = [
                self.replay_index(step)
                for step in range(sequence - FLOW_WINDOW, sequence + 1)
            ]
            flow = self.flow[history]
            deviations = [np.median(window) / self.reference_flow - 1 for window in (flow[:-1], flow[1:])]
            if all(abs(value) >= FLOW_THRESHOLD for value in deviations):
                types.append("LOW_FLOW" if deviations[-1] < 0 else "HIGH_FLOW")
            joint_rise = (self.vibrations[history[-2:]] / self.reference_vibrations - 1).min(axis=1)
            if joint_rise.min() >= VIBRATION_SUPPORT and joint_rise.max() >= VIBRATION_PEAK:
                types.append("HIGH_VIBRATION")
        cycle_length = len(self.observations) - REFERENCE_SAMPLES
        return {
            "sequence": sequence,
            "cycle": (sequence - REFERENCE_SAMPLES) // cycle_length + 1 if sequence >= REFERENCE_SAMPLES else 0,
            "elapsedSeconds": 2 * sequence,
            "phase": observation["phase"],
            "referenceCondition": observation["referenceCondition"],
            "sourceCase": observation["sourceCase"],
            "flowLMin": float(self.flow[index]),
            "vibrationCh4G": float(self.vibrations[index, 0]),
            "vibrationCh5G": float(self.vibrations[index, 1]),
            "prediction": {
                "condition": str(self.model.classes_[winner]),
                "score": float(scores[winner]),
                "modelVersion": MODEL_VERSION,
            },
            "anomaly": {
                "referenceReady": sequence >= REFERENCE_SAMPLES,
                "flow": "LOW_FLOW" in types or "HIGH_FLOW" in types,
                "vibration": "HIGH_VIBRATION" in types,
                "types": types,
            },
        }
