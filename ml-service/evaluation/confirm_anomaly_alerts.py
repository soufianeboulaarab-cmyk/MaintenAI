import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn

from training.compare_anomaly_reference import CANDIDATE_VERSION, REFERENCE_FEATURES, REFERENCE_POINTS
from training.train_anomaly import DATASETS, DEFAULT_OUTPUT, FEATURES, VERSION, evaluate, load_windows

QUANTILES = (0.80, 0.85, 0.90, 0.925, 0.95, 0.96, 0.97, 0.975, 0.98, 0.985, 0.99, 0.995)
FALSE_ALARMS = "false_alarm_events_per_normal_hour"


def confirm(windows, scores, threshold):
    exceeds = pd.Series(scores > threshold, index=windows.index, dtype=int)
    count = exceeds.groupby(windows["sessionId"], sort=False).transform(
        lambda session: session.rolling(3, min_periods=3).sum()
    )
    return count.ge(2)


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Comparer la confirmation de deux dépassements sur trois.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--baseline-dir", type=Path, default=processed / VERSION)
    parser.add_argument("--candidate-dir", type=Path, default=processed / CANDIDATE_VERSION)
    args = parser.parse_args()

    windows, validation_hash = load_windows(args.data_dir / "validation.csv", REFERENCE_POINTS)
    reference_report = json.loads((args.candidate_dir / "validation_comparison.json").read_text(encoding="utf-8"))
    if reference_report["validation_sha256"] != validation_hash or (
        reference_report["scikit_learn_version"] != sklearn.__version__
    ):
        parser.error("La validation ou la version de scikit-learn diffère de la comparaison précédente.")
    if set(windows["isAnomaly"]) != {0, 1}:
        parser.error("La validation doit contenir des fenêtres normales et anormales.")

    models = [
        (VERSION, args.baseline_dir, FEATURES),
        (CANDIDATE_VERSION, args.candidate_dir, REFERENCE_FEATURES),
    ]
    results = {}
    for name, directory, features in models:
        model = joblib.load(directory / "isolation_forest.joblib")
        scores = -model.score_samples(windows[features])
        normal = scores[windows["isAnomaly"].eq(0)]
        results[name] = []
        for quantile in QUANTILES:
            threshold = float(np.quantile(normal, quantile, method="higher"))
            results[name].append({
                "quantile": quantile,
                "threshold": threshold,
                "single": evaluate(windows, scores, threshold),
                "confirmed": evaluate(windows, scores, threshold, confirmed=confirm(windows, scores, threshold)),
            })

    baseline_p99 = next(row["single"] for row in results[VERSION] if row["quantile"] == 0.99)
    alarm_budget = baseline_p99[FALSE_ALARMS]
    # Compare at or below the baseline's observed false-alert rate on the same windows.
    eligible = [
        (name, row)
        for name, rows in results.items()
        for row in rows
        if row["confirmed"][FALSE_ALARMS] <= alarm_budget
    ]
    report = {
        "validation_sha256": validation_hash,
        "rule": {"minimum_exceedances": 2, "trailing_windows": 3, "reset_per_session": True},
        "false_alarm_budget_per_hour": alarm_budget,
        "baseline_p99_single": baseline_p99,
        "selected_configuration": None,
        "comparison": results,
    }
    if eligible:
        name, row = min(eligible, key=lambda item: (
            -item[1]["confirmed"]["detected"],
            item[1]["confirmed"][FALSE_ALARMS],
            item[1]["confirmed"]["median_detection_delay_seconds"]
            if item[1]["confirmed"]["median_detection_delay_seconds"] is not None else float("inf"),
            -item[1]["quantile"],
        ))
        report["selected_configuration"] = {"model_version": name, **row}

    output = args.candidate_dir / "alert_confirmation_validation.json"
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["selected_configuration"], indent=2))


if __name__ == "__main__":
    main()
