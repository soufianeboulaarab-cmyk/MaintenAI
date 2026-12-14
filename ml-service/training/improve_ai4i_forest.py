import argparse
import hashlib
import json
from itertools import product
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_curve
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder

from preprocessing.ai4i_derived_features import (
    FULL_FEATURES, PROCESS_FEATURES, PRODUCT_STRESS_FEATURES, THERMAL_FEATURES, add_ai4i_features,
)
from training.compare_ai4i import FOREST_PARAMS, FOREST_VERSION
from training.train_ai4i import CATEGORICAL, DATASETS, FEATURES, NUMERIC, evaluate_scores, load_split

VERSION = "ai4i-random-forest-v2"
EXTENDED_VERSION = "ai4i-random-forest-v3"
FEATURE_SETS = {"original": (), "process": PROCESS_FEATURES, "process_and_wear": FULL_FEATURES}
EXTENDED_FEATURE_SETS = {
    "process_and_wear": FULL_FEATURES,
    "thermal_interaction": THERMAL_FEATURES,
    "thermal_and_product_interactions": PRODUCT_STRESS_FEATURES,
}
PARAMETER_GRID = [
    {"min_samples_leaf": leaf, "max_features": features}
    for leaf, features in product((1, 4), ("sqrt", 1.0))
]
EXTENDED_PARAMETER_GRID = [
    {"min_samples_leaf": 1, "max_features": "sqrt"},
    {"min_samples_leaf": 1, "max_features": 0.65, "n_estimators": 600},
    {"min_samples_leaf": 1, "max_features": 1.0, "criterion": "entropy", "n_estimators": 450},
    {"min_samples_leaf": 2, "max_features": "sqrt", "class_weight": "balanced_subsample"},
    {"min_samples_leaf": 2, "max_features": 0.65, "class_weight": {0: 1, 1: 8}},
    {"min_samples_leaf": 3, "max_features": 1.0, "max_depth": 12},
]


def validation_threshold(target, scores, max_false_positives):
    false_rate, recall, thresholds = roc_curve(target, scores, drop_intermediate=False)
    false_positives = np.rint(false_rate * (target == 0).sum()).astype(int)
    eligible = np.flatnonzero((false_positives <= max_false_positives) & np.isfinite(thresholds))
    if not eligible.size:
        return None
    best = max(eligible, key=lambda index: (recall[index], -false_positives[index], thresholds[index]))
    return float(thresholds[best])


def ranking(row):
    metrics = row["validation"]
    return metrics["recall"], -metrics["confusion_matrix"][0][1], metrics["average_precision"]


def build_forest(extra_columns, parameters, additional_numeric=()):
    return Pipeline([
        ("derived", FunctionTransformer(add_ai4i_features, kw_args={"columns": extra_columns})),
        ("preprocessing", ColumnTransformer([
            ("product_type", OneHotEncoder(handle_unknown="error"), CATEGORICAL),
            ("numeric", "passthrough", [*NUMERIC, *additional_numeric, *extra_columns]),
        ])),
        ("classifier", RandomForestClassifier(**{**FOREST_PARAMS, **parameters}, n_jobs=-1)),
    ])


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Améliorer Random Forest AI4I à budget de fausses alertes constant.")
    parser.add_argument("--splits-dir", type=Path, default=processed / "ai4i_splits")
    parser.add_argument("--reference-dir", type=Path, default=processed / "ai4i_comparison")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--max-validation-false-positives", type=int)
    args = parser.parse_args()
    version = EXTENDED_VERSION if args.extended else VERSION
    output_dir = args.output_dir or processed / version
    feature_sets = EXTENDED_FEATURE_SETS if args.extended else FEATURE_SETS
    parameter_grid = EXTENDED_PARAMETER_GRID if args.extended else PARAMETER_GRID

    train_x, train_y, train_hash = load_split(args.splits_dir / "train.csv")
    valid_x, valid_y, valid_hash = load_split(args.splits_dir / "validation.csv")
    reference_validation = json.loads((args.reference_dir / "validation_comparison.json").read_text(encoding="utf-8"))
    reference_test = json.loads((args.reference_dir / "test_evaluation.json").read_text(encoding="utf-8"))
    reference_path = args.reference_dir / f"{FOREST_VERSION}.joblib"
    with reference_path.open("rb") as stream:
        reference_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if (
        (train_hash, valid_hash) != (reference_validation["train_sha256"], reference_validation["validation_sha256"])
        or reference_test["scikit_learn_version"] != sklearn.__version__
        or reference_test["model_sha256"] != reference_digest
        or reference_test["features"] != FEATURES
        or reference_test["model_version"] != FOREST_VERSION
    ):
        parser.error("Les lots ou le modèle de référence ne correspondent pas à l'expérience AI4I précédente.")
    reference = joblib.load(reference_path)
    reference_threshold = reference_test["threshold"]
    reference_metrics = evaluate_scores(valid_y, reference.predict_proba(valid_x)[:, 1], reference_threshold)
    max_false_positives = reference_metrics["confusion_matrix"][0][1]
    if args.max_validation_false_positives is not None:
        if not 0 <= args.max_validation_false_positives <= int((valid_y == 0).sum()):
            parser.error("Le budget de faux positifs doit être compris entre zéro et le nombre de lignes saines.")
        max_false_positives = args.max_validation_false_positives

    trials = []
    best = None
    best_model = None
    for (name, columns), parameters in product(feature_sets.items(), parameter_grid):
        model = build_forest(columns, parameters).fit(train_x, train_y)
        validation_scores = model.predict_proba(valid_x)[:, 1]
        threshold = validation_threshold(valid_y, validation_scores, max_false_positives)
        trial = {"feature_set": name, **parameters, "threshold": threshold}
        trials.append(trial)
        if threshold is None:
            continue
        trial["validation"] = evaluate_scores(valid_y, validation_scores, threshold)
        if best is None or ranking(trial) > ranking(best):
            best, best_model = trial, model
    if best is None:
        parser.error("Aucun modèle candidat ne respecte le budget de fausses alertes.")
    print(f"Configuration figée sur la validation : {best['feature_set']}, seuil={best['threshold']:.6f}", flush=True)

    test_x, test_y, test_hash = load_split(args.splits_dir / "test.csv")
    if test_hash != reference_test["test"]["sha256"] or test_hash in {train_hash, valid_hash}:
        parser.error("La comparaison exige le même lot de test, distinct de la validation et de l'entraînement.")
    baseline_result = evaluate_scores(test_y, reference.predict_proba(test_x)[:, 1], reference_threshold)
    candidate_result = evaluate_scores(test_y, best_model.predict_proba(test_x)[:, 1], best["threshold"])
    output_dir.mkdir(parents=True, exist_ok=True)
    model_path = output_dir / f"{version}.joblib"
    joblib.dump(best_model, model_path)
    with model_path.open("rb") as stream:
        model_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    report = {
        "model_version": version,
        "model_sha256": model_digest,
        "scikit_learn_version": sklearn.__version__,
        "features": FEATURES,
        "derived_features": feature_sets[best["feature_set"]],
        "temperature_unit": reference_test["temperature_unit"],
        "training_rows": len(train_y),
        "train_sha256": train_hash,
        "validation_sha256": valid_hash,
        "validation_max_false_positives": max_false_positives,
        "validation_selection_rule": "maximize recall, then minimize false positives, then maximize average precision",
        "forest_parameters": FOREST_PARAMS,
        "reference_model": FOREST_VERSION,
        "reference_threshold": reference_threshold,
        "reference_validation": reference_metrics,
        "candidate": best,
        "trials": trials,
        "test": {"rows": len(test_y), "failures": int(test_y.sum()), "sha256": test_hash,
                 "reference": baseline_result, "candidate": candidate_result},
    }
    (output_dir / "comparison.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    for name, result in ((FOREST_VERSION, baseline_result), (version, candidate_result)):
        print(f"{name}: F1={result['f1']:.4f}, matrice={result['confusion_matrix']}")


if __name__ == "__main__":
    main()
