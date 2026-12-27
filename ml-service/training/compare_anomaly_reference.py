import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest

from training.train_anomaly import (
    CADENCE_SECONDS,
    CHANNELS,
    DATASETS,
    DEFAULT_OUTPUT,
    FEATURES,
    NORMAL_SCORE_QUANTILE,
    VERSION,
    WINDOW,
    evaluate,
    load_windows,
)

REFERENCE_POINTS = 36
REFERENCE_FEATURES = [*FEATURES, *(f"{channel}_reference_offset" for channel in CHANNELS)]
CANDIDATE_VERSION = "maintenai-isolation-forest-reference-v2"
VALIDATION_QUANTILES = (NORMAL_SCORE_QUANTILE, 0.975, 0.95)


def compare_thresholds(windows, model, features):
    scores = -model.score_samples(windows[features])
    normal_scores = scores[windows["isAnomaly"].eq(0)]
    results = {}
    for quantile in VALIDATION_QUANTILES:
        threshold = float(np.quantile(normal_scores, quantile, method="higher"))
        results[str(quantile)] = {"threshold": threshold, **evaluate(windows, scores, threshold)}
    return results


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Comparer les écarts à la référence sur la validation.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--baseline-dir", type=Path, default=processed / VERSION)
    parser.add_argument("--output-dir", type=Path, default=processed / CANDIDATE_VERSION)
    args = parser.parse_args()

    train, train_hash = load_windows(args.data_dir / "train.csv", reference_points=REFERENCE_POINTS)
    validation, validation_hash = load_windows(args.data_dir / "validation.csv", reference_points=REFERENCE_POINTS)
    if (train["isAnomaly"].any() or set(validation["isAnomaly"]) != {0, 1}
            or set(train["sessionId"]) & set(validation["sessionId"])):
        parser.error("Utiliser des sessions normales d’entraînement et des sessions de validation distinctes.")

    baseline_report = json.loads((args.baseline_dir / "metrics.json").read_text(encoding="utf-8"))
    if (baseline_report["train"]["sha256"], baseline_report["validation"]["sha256"]) != (
        train_hash, validation_hash
    ) or baseline_report["scikit_learn_version"] != sklearn.__version__:
        parser.error("Les données ou la version de scikit-learn diffèrent de celles de la baseline.")
    baseline = joblib.load(args.baseline_dir / "isolation_forest.joblib")
    candidate = IsolationForest(n_estimators=200, max_samples=256, random_state=42)
    candidate.fit(train[REFERENCE_FEATURES])

    report = {
        "model_version": CANDIDATE_VERSION,
        "scikit_learn_version": sklearn.__version__,
        "reference": {"method": "first_observations_median", "observations": REFERENCE_POINTS},
        "cadence_seconds": CADENCE_SECONDS,
        "window_observations": WINDOW,
        "features": REFERENCE_FEATURES,
        "score": "negative_score_samples",
        "train_sha256": train_hash,
        "validation_sha256": validation_hash,
        "comparison": {
            VERSION: compare_thresholds(validation, baseline, FEATURES),
            CANDIDATE_VERSION: compare_thresholds(validation, candidate, REFERENCE_FEATURES),
        },
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(candidate, args.output_dir / "isolation_forest.joblib")
    (args.output_dir / "validation_comparison.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    for name, quantiles in report["comparison"].items():
        for quantile, metrics in quantiles.items():
            print(f"{name} p{float(quantile) * 100:g}: {metrics['detected']}/{metrics['events']} événements, "
                  f"{metrics['false_alarm_events_per_normal_hour']:.2f} fausses alertes/h, "
                  f"rappel par fenêtre {metrics['recall']:.1%}")


if __name__ == "__main__":
    main()
