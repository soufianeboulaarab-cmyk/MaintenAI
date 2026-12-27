import argparse
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn

from evaluation.compare_specialized_anomalies import (
    CURRENT_VERSION, DATASETS, FEATURES, REFERENCE_POINTS, RESIDUAL, SCENARIOS, VERSION,
    add_residual, common_windows, event_masks, false_alarm_count, signal_score,
)
from evaluation.confirm_anomaly_alerts import FALSE_ALARMS, confirm
from preprocessing.generate_anomaly_data import PLANS, make_session
from training.train_anomaly import load_windows, summarize_events

HOLDOUT_SEED = 32641
HOLDOUT_PLAN = {"normal": 40, "current": 20, "vibration": 20, "overheating": 20}


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def freeze_configuration(specialized_dir, forest_dir, destination):
    specialized_report = specialized_dir / "specialized_validation.json"
    forest_report = forest_dir / "current_residual_validation.json"
    candidate = json.loads(specialized_report.read_text(encoding="utf-8"))
    baseline = json.loads(forest_report.read_text(encoding="utf-8"))
    if (candidate["train_sha256"], candidate["validation_sha256"]) != (
        baseline["train_sha256"], baseline["validation_sha256"]
    ) or baseline["scikit_learn_version"] != sklearn.__version__:
        raise ValueError("Versions ou lots incompatibles.")
    if HOLDOUT_SEED in {seed for seed, _ in PLANS.values()}:
        raise ValueError("La graine du nouveau test doit être indépendante.")

    frozen = {
        "scikit_learn_version": sklearn.__version__,
        "candidate_version": candidate["experiment"],
        "detectors_sha256": sha256(specialized_dir / "detectors.joblib"),
        "reference_models_sha256": sha256(forest_dir / "models.joblib"),
        "specialized_validation_sha256": sha256(specialized_report),
        "reference_validation_sha256": sha256(forest_report),
        "specialized_thresholds": {
            name: candidate["selected_combined"]["by_detector"][name]["threshold"]
            for name in SCENARIOS
        },
        "forest_threshold": baseline["best_within_budget"]["forest_with_current_residual"]["threshold"],
        "confirmation": {"minimum_exceedances": 2, "trailing_windows": 3, "reset_per_session": True},
        "holdout": {"seed": HOLDOUT_SEED, "sessions_by_scenario": HOLDOUT_PLAN},
    }
    if destination.exists():
        if json.loads(destination.read_text(encoding="utf-8")) != frozen:
            raise ValueError("Cette évaluation dispose déjà d’un autre gel. Utiliser un nouveau dossier.")
    else:
        write_json(destination, frozen)
    return frozen


def generate_holdout(destination, protocol):
    rng = np.random.default_rng(protocol["seed"])
    sessions = [
        make_session(rng, f"holdout-{scenario}-{index:02}", scenario)
        for scenario, count in protocol["sessions_by_scenario"].items()
        for index in range(count)
    ]
    pd.concat(sessions, ignore_index=True).to_csv(destination, index=False)


def evaluate_windows(windows, frozen, specialized_dir, forest_dir):
    windows = common_windows(windows)
    if set(windows["isAnomaly"]) != {0, 1}:
        raise ValueError("Les fenêtres évaluables doivent inclure des mesures normales et anormales.")
    detectors_path = specialized_dir / "detectors.joblib"
    forest_path = forest_dir / "models.joblib"
    if (
        frozen["scikit_learn_version"] != sklearn.__version__
        or sha256(detectors_path) != frozen["detectors_sha256"]
        or sha256(forest_path) != frozen["reference_models_sha256"]
        or frozen["confirmation"] != {
            "minimum_exceedances": 2, "trailing_windows": 3, "reset_per_session": True,
        }
    ):
        raise ValueError("La configuration figée ne correspond pas aux modèles ou à la règle d’alerte.")
    detectors = joblib.load(detectors_path)
    forest_models = joblib.load(forest_path)
    specialized_windows = add_residual(windows, detectors["expected_current"])
    scores = {"current": specialized_windows[RESIDUAL].to_numpy()}
    scores.update({
        name: signal_score(specialized_windows, *profile, detectors["signal_models"][name])
        for name, profile in detectors["profiles"].items()
    })
    masks = {
        name: confirm(windows, scores[name], frozen["specialized_thresholds"][name]).to_numpy()
        for name in SCENARIOS
    }
    specialized = summarize_events(windows, np.logical_or.reduce(list(masks.values())))
    specialized["false_alarm_events"] = sum(false_alarm_count(windows, mask) for mask in masks.values())
    specialized[FALSE_ALARMS] = specialized["false_alarm_events"] / specialized["normal_hours"]
    specialized["correctly_typed_events"] = sum(
        bool(masks[scenario][indexes].any()) for scenario, indexes in event_masks(windows)
    )

    forest_windows = add_residual(windows, forest_models["expected_current"])
    forest_scores = -forest_models["forest"].score_samples(forest_windows[FEATURES])
    forest = summarize_events(windows, confirm(windows, forest_scores, frozen["forest_threshold"]))
    return {
        "sessions": int(windows["sessionId"].nunique()),
        "windows": len(windows),
        "reference_forest": forest,
        "specialized_detectors": specialized,
    }


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Évaluer les seuils gelés sur de nouvelles sessions synthétiques.")
    parser.add_argument("--specialized-dir", type=Path, default=processed / VERSION)
    parser.add_argument("--forest-dir", type=Path, default=processed / CURRENT_VERSION)
    parser.add_argument("--output-dir", type=Path, default=processed / VERSION / "holdout")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    freeze_path = args.output_dir / "frozen_configuration.json"
    frozen = freeze_configuration(args.specialized_dir, args.forest_dir, freeze_path)
    print("Seuils gelés. Génération du nouveau lot.", flush=True)
    dataset = args.output_dir / "new_sessions.csv"
    generate_holdout(dataset, frozen["holdout"])
    windows, test_hash = load_windows(dataset, REFERENCE_POINTS)
    report = {
        "configuration_sha256": sha256(freeze_path),
        "holdout_sha256": test_hash,
        **evaluate_windows(windows, frozen, args.specialized_dir, args.forest_dir),
    }
    write_json(args.output_dir / "holdout_metrics.json", report)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
