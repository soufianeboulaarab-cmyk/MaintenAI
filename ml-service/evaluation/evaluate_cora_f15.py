import argparse
import csv
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LinearRegression

from evaluation.compare_cora_spectral import FOREST_PARAMETERS, THRESHOLD_QUANTILE
from evaluation.compare_cora_supervised import BLOCK_ENDS, CHANNELS, CONDITIONS, recording_blocks, window_features
from evaluation.evaluate_cora import SIGNALS, read_values
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from training.compare_anomaly_current import CURRENT, SPEED, add_residual


def partitions(manifest):
    with manifest.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    groups = {
        name: {row["session_id"]: row for row in rows if row["partition"] == name}
        for name in ("entrainement", "calibration", "test_reserve")
    }
    expected = {
        "entrainement": {"H_F15_T_1", "H_F15_T_2"},
        "calibration": {"H_F15_T_3"},
        "test_reserve": {f"{condition}_F15_T_{rep}" for condition in CONDITIONS for rep in (4, 5)},
    }
    if len(rows) != len({row["session_id"] for row in rows}):
        raise ValueError("Identifiant de session en double dans le manifeste.")
    if any(set(groups[name]) != session_ids for name, session_ids in expected.items()):
        raise ValueError("La répartition du manifeste diffère du protocole CORA F15.")
    return groups


def load_blocks(raw_dir, session_id):
    prefix, repetition = session_id.rsplit("_", 1)
    for channel in ("C1", "Vy"):
        clock, rate = SIGNALS[channel]
        time = read_values(raw_dir / f"{prefix}_{clock}.tab")
        expected = np.arange(BLOCK_ENDS[-1] * rate) / rate
        if time.shape != expected.shape or not np.allclose(time, expected, rtol=0, atol=0.5 / rate):
            raise ValueError(f"Horodatages {channel} invalides pour {session_id}.")
    rpm_time = read_values(raw_dir / f"{prefix}_TimeRPM.tab")
    if np.any(np.diff(rpm_time) <= 0) or rpm_time[0] > 10 or rpm_time[-1] < 29.5:
        raise ValueError(f"Horodatages RPM invalides pour {session_id}.")
    return recording_blocks(raw_dir, prefix, int(repetition), rpm_time)[list(CHANNELS)]


def anomaly_scores(model, blocks):
    windows = window_features(blocks, model["reference"])
    features = add_residual(windows, model["expected_current"])
    return -model["forest"].score_samples(features)


def fit(manifest, groups, raw_dir, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    model_path = output_dir / "isolation-forest.joblib"
    if model_path.exists():
        raise FileExistsError(f"Le modèle est déjà figé dans {output_dir}.")

    training = {session_id: load_blocks(raw_dir, session_id) for session_id in groups["entrainement"]}
    reference = pd.concat(training.values()).median()
    windows = pd.concat([window_features(blocks, reference) for blocks in training.values()])
    expected_current = LinearRegression(fit_intercept=False).fit(windows[[SPEED]], windows[CURRENT])
    features = add_residual(windows, expected_current)
    model = {
        "forest": IsolationForest(**FOREST_PARAMETERS).fit(features),
        "reference": reference,
        "expected_current": expected_current,
    }

    calibration_id = next(iter(groups["calibration"]))
    calibration_scores = anomaly_scores(model, load_blocks(raw_dir, calibration_id))
    freeze = {
        "manifest_sha256": sha256(manifest),
        "training_sessions": list(training),
        "training_windows": len(windows),
        "features": features.columns.tolist(),
        "calibration_session": calibration_id,
        "calibration_scores": calibration_scores.tolist(),
        "calibration_quantile": THRESHOLD_QUANTILE,
        "threshold": float(np.quantile(calibration_scores, THRESHOLD_QUANTILE, method="higher")),
        "session_score": "median_of_overlapping_window_scores",
        "decision_rule": "session_score > threshold",
        "analysis_interval_seconds": [10, 30],
        "window_duration_seconds": 10,
        "sklearn_version": sklearn.__version__,
    }
    joblib.dump({**model, "freeze": freeze}, model_path)
    write_json(output_dir / "calibration.json", {**freeze, "model_sha256": sha256(model_path)})
    print(f"Seuil figé : {freeze['threshold']:.12f}")


def evaluate(manifest, groups, raw_dir, output_dir):
    model_path = output_dir / "isolation-forest.joblib"
    model = joblib.load(model_path)
    freeze = model["freeze"]
    if freeze["manifest_sha256"] != sha256(manifest):
        raise ValueError("Le manifeste a changé depuis la calibration.")

    results = []
    for session_id, row in groups["test_reserve"].items():
        scores = anomaly_scores(model, load_blocks(raw_dir, session_id))
        score = float(np.median(scores))
        results.append({
            "session_id": session_id,
            "condition": row["condition"],
            "healthy": int(row["duree_saine_annotee_s"]) == int(row["duree_session_s"]),
            "window_scores": scores.tolist(),
            "session_score": score,
            "alert": score > freeze["threshold"],
        })

    healthy = [row for row in results if row["healthy"]]
    faults = [row for row in results if not row["healthy"]]
    by_condition = {}
    for row in faults:
        counts = by_condition.setdefault(row["condition"], {"detected": 0, "sessions": 0})
        counts["detected"] += int(row["alert"])
        counts["sessions"] += 1
    report = {
        "model_sha256": sha256(model_path),
        "protocol": freeze,
        "test": {
            "false_alert_sessions": sum(row["alert"] for row in healthy),
            "healthy_sessions": len(healthy),
            "healthy_annotated_seconds": 30 * len(healthy),
            "healthy_analysed_seconds": (BLOCK_ENDS[-1] - 10) * len(healthy),
            "detected_fault_sessions": sum(row["alert"] for row in faults),
            "fault_sessions": len(faults),
            "by_condition": by_condition,
            "sessions": results,
        },
    }
    write_json(output_dir / "test_evaluation.json", report)


def main():
    parser = argparse.ArgumentParser(description="Calibrer puis évaluer Isolation Forest sur CORA F15.")
    parser.add_argument("stage", choices=("fit", "test"))
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--raw-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    groups = partitions(args.manifest)
    if args.stage == "fit":
        fit(args.manifest, groups, args.raw_dir, args.output_dir)
    else:
        evaluate(args.manifest, groups, args.raw_dir, args.output_dir)


if __name__ == "__main__":
    main()
