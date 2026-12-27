import argparse
from pathlib import Path

import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LinearRegression

from evaluation.compare_cora_spectral import FOREST_PARAMETERS, THRESHOLD_QUANTILE
from evaluation.confirm_anomaly_alerts import confirm
from evaluation.evaluate_cora import (
    CADENCE_SECONDS, CHANNELS, CONDITIONS, DURATION_SECONDS, FEATURES, MAX_SPEED_AGE_SECONDS,
    REFERENCE_POINTS, WINDOW, build_windows, make_readings, recordings_result,
)
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from training.compare_anomaly_current import CURRENT, SPEED, add_residual

HEALTHY_DURATION = 1800
TRAIN_END = 720
CALIBRATION_END = 1200
FAULTS = {
    "BD": CONDITIONS["BD"],
    "HB": "half_broken_rotor_bar",
    "M": CONDITIONS["M"],
    "U": CONDITIONS["U"],
}


def healthy_block(windows, start, end):
    # The shared window builder spans up to 24 blocks. Purge enough history
    # to keep even the last available RPM measurement inside this interval.
    rpm_guard = int(MAX_SPEED_AGE_SECONDS // CADENCE_SECONDS) * CADENCE_SECONDS
    first = start + 2 * WINDOW * CADENCE_SECONDS + rpm_guard
    return windows.loc[windows["second"].between(first, end)].reset_index(drop=True)


def scores(forest, current, windows):
    return -forest.score_samples(add_residual(windows, current)[FEATURES])


def evaluate(forest, current, windows, threshold):
    anomaly_scores = scores(forest, current, windows)
    mask = confirm(windows, anomaly_scores, threshold).to_numpy()
    triples = np.lib.stride_tricks.sliding_window_view(anomaly_scores, 3)
    return {
        **recordings_result(windows, mask),
        "scored_windows": len(windows),
        "first_confirmable_recording_second": int(windows.iloc[2]["second"]),
        "confirmation_exposure_seconds": (len(windows) - 2) * CADENCE_SECONDS,
        "confirmed_alert_windows": int(mask.sum()),
        "peak_confirmable_score": float(np.median(triples, axis=1).max()),
    }


def main():
    parser = argparse.ArgumentParser(description="Évaluer Isolation Forest au même régime CORA F50.")
    parser.add_argument("--healthy-dir", type=Path, required=True)
    parser.add_argument("--fault-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    healthy, rpm_age = make_readings(args.healthy_dir, "H", HEALTHY_DURATION)
    reference = healthy.iloc[:REFERENCE_POINTS][CHANNELS].median()
    reference_end = REFERENCE_POINTS * CADENCE_SECONDS
    healthy_windows = build_windows(healthy, reference)
    train = healthy_block(healthy_windows, reference_end, TRAIN_END)
    train_current = LinearRegression(fit_intercept=False).fit(train[[SPEED]], train[CURRENT])
    forest = IsolationForest(**FOREST_PARAMETERS).fit(add_residual(train, train_current)[FEATURES])
    calibration = healthy_block(healthy_windows, TRAIN_END, CALIBRATION_END)
    threshold = float(np.quantile(scores(forest, train_current, calibration), THRESHOLD_QUANTILE, method="higher"))

    healthy_test = healthy_block(healthy_windows, CALIBRATION_END, HEALTHY_DURATION)
    recordings = {
        "H": {
            "condition": "healthy",
            "max_rpm_age_seconds": rpm_age,
            **evaluate(forest, train_current, healthy_test, threshold),
        }
    }
    for run, condition in FAULTS.items():
        readings, rpm_age = make_readings(args.fault_dir, run)
        windows = build_windows(readings, reference)
        recordings[run] = {
            "condition": condition,
            "max_rpm_age_seconds": rpm_age,
            **evaluate(forest, train_current, windows, threshold),
        }

    healthy_result = recordings["H"]
    fault_results = [recordings[run] for run in FAULTS]
    healthy_seconds = healthy_result["confirmation_exposure_seconds"]
    false_alerts = healthy_result["alert_episodes"]
    summary = {
        "faulty_recordings_detected": sum(row["alert_episodes"] > 0 for row in fault_results),
        "faulty_recordings": len(fault_results),
        "healthy_alert_episodes": false_alerts,
        "healthy_confirmation_exposure_seconds": healthy_seconds,
        "observed_healthy_alert_episodes_per_hour": false_alerts * 3600 / healthy_seconds,
        "faults_scoring_strictly_above_healthy": sum(
            row["peak_confirmable_score"] > healthy_result["peak_confirmable_score"] for row in fault_results
        ),
    }
    report = {
        "source": "https://doi.org/10.34810/DATA2500",
        "scikit_learn_version": sklearn.__version__,
        "regime": "F50 stationary",
        "protocol": {
            "healthy_reference": reference.to_dict(),
            "healthy_block_intervals_seconds": {
                "reference": [0, reference_end],
                "train": [reference_end, TRAIN_END],
                "calibration": [TRAIN_END, CALIBRATION_END],
                "test": [CALIBRATION_END, HEALTHY_DURATION],
            },
            "train_windows": len(train),
            "calibration_windows": len(calibration),
            "fault_seconds_read_per_run": DURATION_SECONDS,
            "healthy_splits_share_one_recording": True,
            "fault_labels": "Whole recordings, onset not annotated",
            "threshold_quantile": THRESHOLD_QUANTILE,
            "confirmation": "2 of 3 windows",
            "forest_parameters": FOREST_PARAMETERS,
        },
        "input_sha256": {
            label: {path.name: sha256(path) for path in sorted(folder.glob("*.tab"))
                    if label == "healthy" or not path.name.startswith("H_")}
            for label, folder in (("healthy", args.healthy_dir), ("faults", args.fault_dir))
        },
        "features": FEATURES,
        "threshold": threshold,
        "recordings": recordings,
        "summary": summary,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, report)
    print(summary)


if __name__ == "__main__":
    main()
