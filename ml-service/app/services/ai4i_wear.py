import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import sklearn

from preprocessing.ai4i_derived_features import FULL_FEATURES, add_ai4i_features

VERSION = "ai4i-wear-delayed-v1"
GUARDED_VERSION = "ai4i-wear-delayed-physical-v1"
POWER_MIN_W, POWER_MAX_W = 3500, 9000
OVERSTRAIN_LIMIT = {"L": 11000, "M": 12000, "H": 13000}
WEAR = "Tool wear [min]"
WEAR_COLUMNS = [WEAR, "wearAbove190", "wearAbove210"]
SPECIALISTS = {
    "PWF": ("mechanicalPowerW",),
    "HDF": ("temperatureDeltaC", "Rotational speed [rpm]"),
    "OSF": ("wearTimesTorque",),
}


def specialist_scores(models, features):
    scores = np.zeros(len(features))
    for (mode, variant), model in models.items():
        mask = np.ones(len(features), dtype=bool) if variant is None else features["Type"].eq(variant).to_numpy()
        if mask.any():
            estimates = model.predict_proba(features.loc[mask, list(SPECIALISTS[mode])])[:, 1]
            scores[mask] = np.maximum(scores[mask], estimates)
    return scores


def combine(mode_scores, v2_scores, method, weight):
    if method == "max":
        return np.maximum(mode_scores, weight * v2_scores)
    return mode_scores + (1 - mode_scores) * weight * v2_scores


def add_wear_score(scores, wear, method, weight):
    if method == "max":
        return np.maximum(scores, np.minimum(weight * wear, 1))
    return scores + (1 - scores) * np.minimum(weight * wear, 1)


def reference_scores(features, v2_scores, saved):
    derived = add_ai4i_features(features, FULL_FEATURES)
    physical_scores = specialist_scores(saved["models"], derived)
    physical = saved["physical_configuration"]
    scores = combine(physical_scores, v2_scores, physical["method"], physical["v2_weight"])
    selected = saved["configuration"]
    if saved["wear_model"]:
        model, columns = saved["wear_model"]
        base = scores if selected["base"] == "physical" else v2_scores
        scores = add_wear_score(base, model.predict_proba(derived[columns])[:, 1],
                                selected["method"], selected["wear_weight"])
    return scores, physical_scores


class DelayedWearModel:
    def __init__(self, directory: Path, v2_sha256: str):
        report = json.loads((directory / "deployment.json").read_text(encoding="utf-8"))
        with (directory / "wear-delayed.joblib").open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if (digest != report["sha256"] or report["v2_sha256"] != v2_sha256
                    or report["version"] != VERSION or report["sklearn"] != sklearn.__version__):
                raise ValueError("Artefact du détecteur différé incompatible.")
            stream.seek(0)
            self.artifact = joblib.load(stream)
        self.rule = self.artifact["rule"]
        self.reference = self.artifact["reference"]
        self.estimator = self.artifact["estimator"]
        if list(self.estimator.feature_names_in_) != WEAR_COLUMNS:
            raise ValueError("Le détecteur différé exige un modèle d’usure sans historique de mesures.")

    def score_steps(self, features, v2_scores):
        scores, physical = reference_scores(features, v2_scores, self.reference)
        age = features[WEAR]
        wear_features = features.assign(wearAbove190=(age - 190).clip(lower=0), wearAbove210=(age - 210).clip(lower=0))
        risk = self.estimator.predict_proba(wear_features[WEAR_COLUMNS])[:, 1] + self.rule["reference_bonus"] * scores
        immediate = scores >= self.rule["cutoff"]
        if self.rule["physical_cutoff"] is not None:
            immediate |= physical >= self.rule["physical_cutoff"]
        eligible = age.between(*self.artifact["wear_range"]).to_numpy() & (risk >= self.rule["rescue_cutoff"])
        return immediate, eligible

    def score_with_physical_guard(self, features, v2_scores, v2_threshold):
        immediate, eligible = self.score_steps(features, v2_scores)
        measured = add_ai4i_features(features, FULL_FEATURES)
        power = measured["mechanicalPowerW"]
        overload = measured["wearTimesTorque"] > measured["Type"].map(OVERSTRAIN_LIMIT)
        outside_envelope = ((power < POWER_MIN_W) | (power > POWER_MAX_W) | overload).to_numpy()
        rescued = ~immediate & (v2_scores >= v2_threshold) & outside_envelope
        return immediate | rescued, eligible, rescued

    def observe(self, features, v2_score, v2_threshold):
        immediate, eligible, rescued = self.score_with_physical_guard(features, np.array([v2_score]), v2_threshold)
        return {"modelVersion": GUARDED_VERSION, "immediate": bool(immediate[0]),
                "eligibleAtReset": bool(eligible[0]), "rescuedByPhysicalRule": bool(rescued[0])}


def finalize(immediate, eligible_at_reset, previous_wear, current_wear):
    reset = current_wear < previous_wear
    rescued = reset and eligible_at_reset and not immediate
    return bool(immediate or rescued), bool(rescued)
