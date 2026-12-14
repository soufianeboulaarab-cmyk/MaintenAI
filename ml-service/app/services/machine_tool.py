import json
import math
from pathlib import Path

from app.schemas.failure import FailureInput

MODEL_VERSION = "ai4i-thermal-anomaly-v1"


class MachineToolAnomaly:
    def __init__(self, path: Path):
        model = json.loads(path.read_text(encoding="utf-8"))
        self.offset = float(model["intercept"])
        self.speed, self.load, self.interaction = map(float, model["coefficients"])
        self.threshold = float(model["thresholdC"])
        if (model["version"] != MODEL_VERSION or self.threshold <= 0
                or not all(map(math.isfinite, [self.offset, self.speed, self.load, self.interaction, self.threshold]))):
            raise ValueError("Détecteur thermique AI4I invalide.")

    def predict(self, observation: FailureInput) -> dict:
        speed = (observation.rotationalSpeedRpm - 1500) / 500
        load = (observation.torqueNm - 40) / 20
        expected = self.offset + self.speed * speed + self.load * load + self.interaction * speed * load
        gap = observation.processTemperatureC - observation.airTemperatureC
        residual = gap - expected
        return {
            "modelVersion": MODEL_VERSION,
            "expectedGapC": expected,
            "residualC": residual,
            "thresholdC": self.threshold,
            "exceedsThreshold": abs(residual) > self.threshold,
        }
