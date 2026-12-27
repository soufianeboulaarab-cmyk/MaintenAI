import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn

from evaluation.evaluate_ai4i_correctors_external import load_verified_artifact, matching_inputs
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from preprocessing.ai4i_derived_features import FULL_FEATURES
from preprocessing.select_ai4i_features import TARGET, select_features
from training.improve_ai4i_forest import VERSION, build_forest, validation_threshold
from training.train_ai4i import DATASETS, FEATURES
from training.train_ai4i_multisource import make_training_split, read_source, summarize


WEIGHT_TRIALS = ((70, 20, 10), (80, 5, 15), (90, 5, 5), (98, 1, 1))
FAILURE_REGIONS = ("power", "heat_dissipation", "overstrain")


def physical_regions(raw):
    torque = raw["Torque [Nm]"].to_numpy()
    speed = raw["Rotational speed [rpm]"].to_numpy()
    temperature_delta = (raw["Process temperature [K]"] - raw["Air temperature [K]"]).abs().to_numpy()
    power = torque * speed * (2 * np.pi / 60)
    strain = torque * raw["Tool wear [min]"].to_numpy()
    limit = raw["Type"].map({"L": 11000, "M": 12000, "H": 13000}).to_numpy()
    active = np.column_stack((
        (power < 3500) | (power > 9000),
        (temperature_delta < 8.6) & (speed < 1380),
        strain > limit,
    ))
    distances = np.column_stack((
        np.minimum((power - 3500) / 3500, (9000 - power) / 9000),
        np.maximum((temperature_delta - 8.6) / 8.6, (speed - 1380) / 1380),
        (limit - strain) / limit,
    ))
    return active, distances.clip(min=0).argmin(axis=1)


def evaluate_by_region(target, scores, threshold, active, nearest):
    result = summarize(target, scores, threshold)
    alerts = scores >= threshold
    healthy_alerts = target.eq(0).to_numpy() & alerts
    faults = target.eq(1).to_numpy()
    result["by_region"] = {
        region: {
            "faults_in_region": int((faults & active[:, index]).sum()),
            "missed_faults": int((faults & ~alerts & active[:, index]).sum()),
            "false_alerts_nearest_region": int((healthy_alerts & (nearest == index)).sum()),
        }
        for index, region in enumerate(FAILURE_REGIONS)
    }
    other = faults & ~active.any(axis=1)
    result["other_faults"] = {"faults": int(other.sum()), "missed_faults": int((other & ~alerts).sum())}
    return result


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Comparer différents poids de sources sur le même test AI4I réservé.")
    parser.add_argument("--ai4i", type=Path, default=DATASETS / "raw" / "ai4i2020.csv")
    parser.add_argument("--kaggle", type=Path, required=True)
    parser.add_argument("--figshare", type=Path, required=True)
    parser.add_argument("--original-dir", type=Path, default=processed / "ai4i-random-forest-multisource")
    parser.add_argument("--output-dir", type=Path, default=processed / "ai4i-random-forest-source-weights")
    args = parser.parse_args()

    original = json.loads((args.original_dir / "comparison.json").read_text(encoding="utf-8"))
    test_path = args.original_dir / "synthetic_holdout.csv"
    paths = {"ai4i": args.ai4i, "kaggle": args.kaggle, "figshare": args.figshare}
    if (
        sha256(test_path) != original["test"]["sha256"]
        or any(sha256(path) != original["sources"][name]["sha256"] for name, path in paths.items())
        or original["scikit_learn_version"] != sklearn.__version__
    ):
        parser.error("Une source, le lot réservé ou la version de scikit-learn a changé.")
    pooled = pd.concat([read_source(path, name) for name, path in paths.items()], ignore_index=True)
    train, validation, conflicts, duplicates = make_training_split(pooled)
    if (
        conflicts != original["rows_dropped_conflicting_targets"]
        or duplicates != original["rows_dropped_exact_duplicates"]
        or any(int(train["source"].eq(name).sum()) != prior["training_rows"]
               or int(validation["source"].eq(name).sum()) != prior["validation_rows"]
               for name, prior in original["sources"].items())
    ):
        parser.error("Les lots d'apprentissage et de validation ne correspondent pas au benchmark initial.")

    v2_dir = processed / VERSION
    reference = json.loads((v2_dir / "comparison.json").read_text(encoding="utf-8"))
    v2 = load_verified_artifact(v2_dir / f"{VERSION}.joblib", original["v2_model_sha256"])
    equal = load_verified_artifact(args.original_dir / "ai4i-random-forest-multisource.joblib", original["model_sha256"])
    v2_threshold = reference["candidate"]["threshold"]
    budget = original["validation"]["v2"]["false_alerts"]
    parameters = {key: reference["candidate"][key] for key in ("min_samples_leaf", "max_features")}
    models = {
        "v2": (v2, v2_threshold, None, original["validation"]["v2"]),
        "equal": (equal, original["validation"]["multisource"]["threshold"],
                  dict.fromkeys(paths, 100 / len(paths)), original["validation"]["multisource"]),
    }
    source_count = train["source"].value_counts()
    for shares in WEIGHT_TRIALS:
        label = "_".join(map(str, shares))
        weights = dict(zip(paths, shares))
        per_row = train["source"].map(len(train) * pd.Series(weights) / (100 * source_count))
        model = build_forest(FULL_FEATURES, parameters)
        model.fit(train[FEATURES], train[TARGET], classifier__sample_weight=per_row.to_numpy())
        scores = model.predict_proba(validation[FEATURES])[:, 1]
        threshold = validation_threshold(validation[TARGET], scores, budget)
        if threshold is None:
            parser.error(f"Aucun seuil admissible pour les poids {label}.")
        models[label] = (model, threshold, weights, summarize(validation[TARGET], scores, threshold))
        print(f"Poids {label}, seuil figé sur validation : {threshold:.6f}.", flush=True)

    def ranking(key):
        metrics = models[key][3]
        return metrics["faults_detected"], -metrics["false_alerts"], metrics["metrics"]["average_precision"]

    selected = max((key for key in models if key != "v2"), key=ranking)
    raw = pd.read_csv(test_path)
    test_x, test_y = select_features(raw)
    if matching_inputs(test_x, pooled[FEATURES]).any():
        parser.error("Le lot réservé contient des entrées présentes dans les données de développement.")
    active, nearest = physical_regions(raw)
    if (active.any(axis=1) & test_y.eq(0).to_numpy()).any():
        parser.error("Les régions de panne ne correspondent pas aux étiquettes du simulateur.")
    evaluations = {}
    for key, (model, threshold, weights, validation_metrics) in models.items():
        evaluations[key] = {
            "source_weights_percent_before_class_weighting": weights,
            "validation": validation_metrics,
            "test": evaluate_by_region(test_y, model.predict_proba(test_x)[:, 1], threshold, active, nearest),
        }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    artifact = args.output_dir / "selected-on-validation.joblib"
    joblib.dump(models[selected][0], artifact)
    report = {
        "test_sha256": original["test"]["sha256"],
        "test_rows": len(test_y),
        "test_faults": int(test_y.sum()),
        "validation_false_alert_budget": budget,
        "selected_on_validation": selected,
        "selected_model_sha256": sha256(artifact),
        "missed_fault_region_counts_can_overlap": True,
        "false_alert_region_definition": (
            "Each healthy alert is assigned to the closest of the three boundaries by relative margin. "
            "For heat use the maximum of the temperature and speed margins since both conditions must hold. "
            "This is a geometric attribution, not a diagnosis."
        ),
        "models": evaluations,
    }
    write_json(args.output_dir / "comparison.json", report)
    for key, value in evaluations.items():
        metrics = value["test"]
        print(key, metrics["faults_detected"], metrics["faults_missed"], metrics["false_alerts"])


if __name__ == "__main__":
    main()
