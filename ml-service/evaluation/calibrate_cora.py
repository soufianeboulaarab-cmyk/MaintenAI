import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import sklearn

from evaluation.confirm_anomaly_alerts import confirm
from evaluation.evaluate_cora import (
    CADENCE_SECONDS, CHANNELS, CURRENT_VERSION, DATASETS, REFERENCE_POINTS, SCENARIOS, VERSION,
    build_windows, make_readings, recordings_result, score_detectors,
)
from evaluation.evaluate_frozen_anomalies import sha256, write_json

CALIBRATION_SECONDS = 900
NORMAL_QUANTILE = 0.99
TEST_CONDITIONS = {
    "H": "healthy",
    "HB": "half_broken_rotor_bar",
    "M": "misalignment",
    "OB": "broken_rotor_bar",
    "W25": "gear_wear_25_percent",
    "W75": "gear_wear_75_percent",
}


def fit_thresholds(calibration, detectors, forest):
    readings, rpm_age = make_readings(calibration, "H", CALIBRATION_SECONDS)
    reference = readings.iloc[:REFERENCE_POINTS][CHANNELS].median()
    windows = build_windows(readings, reference)
    scores = score_detectors(windows, detectors, forest)
    thresholds = {
        name: float(np.quantile(values, NORMAL_QUANTILE, method="higher"))
        for name, values in scores.items()
    }
    return thresholds, len(windows), rpm_age


def report_alerts(windows, scores, thresholds):
    masks = {name: confirm(windows, scores[name], thresholds[name]).to_numpy() for name in scores}
    combined = recordings_result(windows, np.logical_or.reduce([masks[name] for name in SCENARIOS]))
    combined["by_detector"] = {name: recordings_result(windows, masks[name]) for name in SCENARIOS}
    return {
        "specialized": combined,
        "forest": recordings_result(windows, masks["forest"]),
    }


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Calibrer sur CORA F50 sain puis tester sur CORA F5.")
    parser.add_argument("--calibration-dir", type=Path, required=True)
    parser.add_argument("--test-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    specialized = processed / VERSION
    forest_dir = processed / CURRENT_VERSION
    original = specialized / "holdout" / "frozen_configuration.json"
    frozen = json.loads(original.read_text(encoding="utf-8"))
    detector_file = specialized / "detectors.joblib"
    forest_file = forest_dir / "models.joblib"
    if (sha256(detector_file) != frozen["detectors_sha256"]
            or sha256(forest_file) != frozen["reference_models_sha256"]
            or sklearn.__version__ != frozen["scikit_learn_version"]):
        parser.error("Les modèles doivent correspondre à la configuration figée.")
    detectors = joblib.load(detector_file)
    forest = joblib.load(forest_file)
    thresholds, size, rpm_age = fit_thresholds(args.calibration_dir, detectors, forest)

    calibration = {
        "source": "https://doi.org/10.34810/DATA2500",
        "run": "H_F50_S",
        "source_configuration_sha256": sha256(original),
        "input_sha256": {path.name: sha256(path) for path in sorted(args.calibration_dir.glob("*.tab"))},
        "normal_quantile": NORMAL_QUANTILE,
        "windows": size,
        "max_rpm_age_seconds": rpm_age,
        "thresholds": thresholds,
        "confirmation": frozen["confirmation"],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    calibration_path = args.output_dir / "cora_f50_calibrated_thresholds.json"
    if calibration_path.exists():
        if json.loads(calibration_path.read_text(encoding="utf-8")) != calibration:
            parser.error("Une autre calibration a déjà été figée dans ce dossier.")
    else:
        write_json(calibration_path, calibration)
    print("Seuils F50 sains figés. Lecture du lot F5.", flush=True)

    synthetic_thresholds = {**frozen["specialized_thresholds"], "forest": frozen["forest_threshold"]}
    results = {}
    for run, condition in TEST_CONDITIONS.items():
        readings, rpm_age = make_readings(args.test_dir, run)
        if run == "H":
            reference = readings.iloc[:REFERENCE_POINTS][CHANNELS].median()
        windows = build_windows(readings, reference)
        scores = score_detectors(windows, detectors, forest)
        results[run] = {
            "condition": condition,
            "valid_windows": len(windows),
            "confirmation_exposure_seconds": (len(windows) - 2) * CADENCE_SECONDS,
            "max_rpm_age_seconds": rpm_age,
            "synthetic_thresholds": report_alerts(windows, scores, synthetic_thresholds),
            "cora_thresholds": report_alerts(windows, scores, thresholds),
        }

    report = {
        "test_regime": "F5 stationary",
        "healthy_reference": reference.to_dict(),
        "reference_points": REFERENCE_POINTS,
        "calibration_sha256": sha256(calibration_path),
        "input_sha256": {path.name: sha256(path) for path in sorted(args.test_dir.glob("*.tab"))},
        "recordings": results,
    }
    write_json(args.output_dir / "cora_f5_test.json", report)
    for run, result in results.items():
        before, after = result["synthetic_thresholds"], result["cora_thresholds"]
        print(f"{run} ({result['condition']}): combinés {before['specialized']['alert_episodes']}"
              f" -> {after['specialized']['alert_episodes']}, forêt {before['forest']['alert_episodes']}"
              f" -> {after['forest']['alert_episodes']} épisodes")


if __name__ == "__main__":
    main()
