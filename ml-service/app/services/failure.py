import hashlib
import json
from pathlib import Path

import joblib
import pandas as pd
import sklearn

from app.schemas.failure import AI4I_COLUMNS, FailureInput, FailureResult

SUPPORTED_VERSIONS = {"ai4i-random-forest-v1", "ai4i-random-forest-v2"}


class FailureModel:
    def __init__(self, directory: Path):
        report = json.loads((directory / "test_evaluation.json").read_text(encoding="utf-8"))
        version = report["model_version"]
        if version not in SUPPORTED_VERSIONS:
            raise ValueError("Version AI4I non prise en charge.")
        model_file = directory / f"{version}.joblib"
        with model_file.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if (
                report["model_sha256"] != digest
                or report["scikit_learn_version"] != sklearn.__version__
                or report["features"] != list(AI4I_COLUMNS.values())
                or report["temperature_unit"] != "°C"
            ):
                raise ValueError("L’artefact et le rapport AI4I sont incompatibles.")
            threshold = float(report["threshold"])
            if not 0 <= threshold <= 1:
                raise ValueError("Seuil AI4I invalide.")
            stream.seek(0)
            self.pipeline = joblib.load(stream)
        self.version = version
        self.sha256 = digest
        self.threshold = threshold

    def predict(self, payload: FailureInput) -> FailureResult:
        values = payload.model_dump()
        row = pd.DataFrame([{column: values[field] for field, column in AI4I_COLUMNS.items()}])
        score = float(self.pipeline.predict_proba(row)[0, 1])
        return FailureResult(
            modelVersion=self.version,
            failureScore=score,
            failureClass=1 if score >= self.threshold else 0,
            decisionThreshold=self.threshold,
        )
