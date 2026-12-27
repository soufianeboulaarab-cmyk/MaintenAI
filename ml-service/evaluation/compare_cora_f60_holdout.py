import argparse
import csv
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.linear_model import LinearRegression

from evaluation.compare_cora_spectral import FOREST_PARAMETERS, THRESHOLD_QUANTILE
from evaluation.compare_cora_supervised import CLASSIFIER_PARAMETERS, CONDITIONS, window_features
from evaluation.evaluate_cora import read_values, velocity_rms
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from training.compare_anomaly_current import CURRENT, SPEED, add_residual

BOUNDARIES = (10, 15, 20, 25, 30)
RF_THRESHOLD = 0.5


def read_splits(manifest):
    with manifest.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    expected = {
        "entrainement": {(code, rep) for code in CONDITIONS for rep in (1, 2)},
        "calibration": {("H", 3)},
        "test_reserve": {(code, rep) for code in CONDITIONS for rep in (4, 5)},
    }
    splits = {}
    for name, cases in expected.items():
        actual = [row for row in rows if row["partition"] == name]
        ids = {f"{code}_F60_T_{rep}": code for code, rep in cases}
        if len(actual) != len(ids) or {row["session_id"]: row["condition"] for row in actual} != ids:
            raise ValueError(f"Répartition CORA F60 invalide pour {name}.")
        if any(row["regime"] != "F60_T" for row in actual):
            raise ValueError("Tous les enregistrements doivent être au régime F60_T.")
        splits[name] = {row["session_id"]: row["condition"] for row in actual}
    return splits


def load_blocks(raw, session_id):
    prefix, rep = session_id.rsplit("_", 1)
    signals = {}
    for name, clock, rate in (("C2", "TimeCu", 4000), ("Vy", "TimeVi", 3000)):
        time = read_values(raw / f"{prefix}_{clock}.tab")
        values = read_values(raw / f"{prefix}_{name}_{rep}.tab")
        expected = np.arange(30 * rate) / rate
        if (time.shape != expected.shape or values.shape != expected.shape
                or not np.allclose(time, expected, rtol=0, atol=0.5 / rate)):
            raise ValueError(f"Signal ou horodatages invalides pour {session_id}/{name}.")
        signals[name] = values[10 * rate:].reshape(4, 5 * rate)

    rpm_time = read_values(raw / f"{prefix}_TimeRPM.tab")
    rpm = read_values(raw / f"{prefix}_RPM_{rep}.tab")
    indices = np.searchsorted(rpm_time, BOUNDARIES)
    if (rpm.shape != rpm_time.shape or np.array_equal(rpm, rpm_time)
            or np.any(np.diff(rpm_time) <= 0) or rpm_time[0] > 10
            or rpm_time[-1] < 29.5 or np.any(np.diff(indices) == 0)):
        raise ValueError(f"Vitesse ou horodatages invalides pour {session_id}.")
    return pd.DataFrame({
        "currentA": np.sqrt(np.mean(signals["C2"] ** 2, axis=1)),
        "vibrationMmS": velocity_rms(signals["Vy"], 3000),
        "rotationalSpeedRpm": [rpm[start:end].mean() for start, end in zip(indices, indices[1:])],
    })


def fit(manifest, splits, raw, output):
    output.mkdir(parents=True, exist_ok=True)
    model_path = output / "models.joblib"
    if model_path.exists():
        raise FileExistsError(f"Les modèles sont déjà figés dans {output}.")

    training = splits["entrainement"]
    blocks = {session: load_blocks(raw, session) for session in training}
    healthy = [session for session, code in training.items() if code == "H"]
    reference = pd.concat([blocks[session] for session in healthy]).median()
    windows = {session: window_features(blocks[session], reference) for session in training}
    healthy_windows = pd.concat([windows[session] for session in healthy])
    current_model = LinearRegression(fit_intercept=False).fit(healthy_windows[[SPEED]], healthy_windows[CURRENT])

    isolation = IsolationForest(**FOREST_PARAMETERS).fit(add_residual(healthy_windows, current_model))
    all_windows = pd.concat(windows, names=["session_id"])
    labels = [training[session] != "H" for session in all_windows.index.get_level_values("session_id")]
    forest = RandomForestClassifier(**CLASSIFIER_PARAMETERS).fit(add_residual(all_windows, current_model), labels)

    calibration_id = next(iter(splits["calibration"]))
    calibration = add_residual(window_features(load_blocks(raw, calibration_id), reference), current_model)
    scores = -isolation.score_samples(calibration)
    frozen = {
        "manifest_sha256": sha256(manifest),
        "regime": "F60_T",
        "signals": ["C2", "Vy", "RPM"],
        "analysis_interval_seconds": [10, 30],
        "window_duration_seconds": 10,
        "session_score": "median_of_three_window_scores",
        "sklearn_version": sklearn.__version__,
        "training_sessions_random_forest": list(training),
        "training_sessions_isolation_forest": healthy,
        "isolation_calibration_session": calibration_id,
        "isolation_calibration_scores": scores.tolist(),
        "isolation_calibration_quantile": THRESHOLD_QUANTILE,
        "isolation_threshold": float(np.quantile(scores, THRESHOLD_QUANTILE, method="higher")),
        "random_forest_threshold": RF_THRESHOLD,
    }
    joblib.dump({"reference": reference, "current_model": current_model, "isolation": isolation,
                 "forest": forest, "frozen": frozen}, model_path)
    write_json(output / "calibration.json", {**frozen, "model_sha256": sha256(model_path)})
    print(f"Seuils figés : Isolation Forest {frozen['isolation_threshold']:.12f}, Random Forest {RF_THRESHOLD}.")


def test(manifest, splits, raw, output):
    model_path = output / "models.joblib"
    model = joblib.load(model_path)
    protocol = model["frozen"]
    if protocol["manifest_sha256"] != sha256(manifest):
        raise ValueError("Le manifeste a changé depuis la calibration.")

    sessions = []
    for session, code in splits["test_reserve"].items():
        windows = window_features(load_blocks(raw, session), model["reference"])
        features = add_residual(windows, model["current_model"])
        isolation_score = float(np.median(-model["isolation"].score_samples(features)))
        forest_score = float(np.median(model["forest"].predict_proba(features)[:, 1]))
        sessions.append({
            "session": session,
            "condition": code,
            "label": CONDITIONS[code],
            "isolation_score": isolation_score,
            "isolation_alert": isolation_score > protocol["isolation_threshold"],
            "random_forest_score": forest_score,
            "random_forest_alert": forest_score >= protocol["random_forest_threshold"],
        })

    summary = {}
    for code, label in CONDITIONS.items():
        recordings = [row for row in sessions if row["condition"] == code]
        summary[label] = {
            "sessions": len(recordings),
            "isolation_alerts": sum(row["isolation_alert"] for row in recordings),
            "random_forest_alerts": sum(row["random_forest_alert"] for row in recordings),
        }
    write_json(output / "test_evaluation.json", {
        "protocol": protocol,
        "model_sha256": sha256(model_path),
        "by_condition": summary,
        "sessions": sessions,
    })


def main():
    parser = argparse.ArgumentParser(description="Comparer deux détecteurs sur les sessions CORA F60 réservées.")
    parser.add_argument("stage", choices=("fit", "test"))
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--raw-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    splits = read_splits(args.manifest)
    action = fit if args.stage == "fit" else test
    action(args.manifest, splits, args.raw_dir, args.output_dir)


if __name__ == "__main__":
    main()
