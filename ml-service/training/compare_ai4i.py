import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import precision_recall_curve
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from training.train_ai4i import (
    CATEGORICAL, DATASETS, FEATURES, MODEL_VERSION, NUMERIC, THRESHOLD, evaluate_scores, load_split,
)

FOREST_VERSION = "ai4i-random-forest-v1"
FOREST_PARAMS = {"n_estimators": 300, "class_weight": "balanced", "random_state": 42}


def choose_threshold(target, scores):
    precision, recall, thresholds = precision_recall_curve(target, scores)
    f1 = 2 * precision[:-1] * recall[:-1] / np.maximum(
        precision[:-1] + recall[:-1], np.finfo(float).eps
    )
    # In case of equal F1, prefer detecting more failures.
    best = max(range(len(thresholds)), key=lambda index: (f1[index], recall[index]))
    return float(thresholds[best])


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Comparer les baselines AI4I sur la validation.")
    parser.add_argument("--splits-dir", type=Path, default=processed / "ai4i_splits")
    parser.add_argument("--logistic-dir", type=Path, default=processed / MODEL_VERSION)
    parser.add_argument("--output-dir", type=Path, default=processed / "ai4i_comparison")
    args = parser.parse_args()

    train_x, train_y, train_hash = load_split(args.splits_dir / "train.csv")
    valid_x, valid_y, valid_hash = load_split(args.splits_dir / "validation.csv")
    logistic_report = json.loads((args.logistic_dir / "metrics.json").read_text(encoding="utf-8"))
    if (logistic_report["train"]["sha256"], logistic_report["validation"]["sha256"]) != (
        train_hash, valid_hash
    ):
        parser.error("Les lots ont changé. Réentraîne d’abord la régression logistique.")
    if logistic_report["scikit_learn_version"] != sklearn.__version__:
        parser.error("Réentraîne la régression logistique avec la version actuelle de scikit-learn.")

    logistic = joblib.load(args.logistic_dir / "pipeline.joblib")
    forest = Pipeline([
        ("preprocessing", ColumnTransformer([
            ("product_type", OneHotEncoder(handle_unknown="error"), CATEGORICAL),
            ("numeric", "passthrough", NUMERIC),
        ])),
        ("classifier", RandomForestClassifier(**FOREST_PARAMS)),
    ])
    forest.fit(train_x, train_y)

    report = {
        "scikit_learn_version": sklearn.__version__,
        "features": FEATURES,
        "temperature_unit": "°C",
        "train_sha256": train_hash,
        "validation_sha256": valid_hash,
        "threshold_rule": "max_validation_f1_then_recall",
        "forest_parameters": FOREST_PARAMS,
        "models": {},
    }
    for name, model in [(MODEL_VERSION, logistic), (FOREST_VERSION, forest)]:
        scores = model.predict_proba(valid_x)[:, 1]
        threshold = choose_threshold(valid_y, scores)
        report["models"][name] = {
            "reference": {"threshold": THRESHOLD, **evaluate_scores(valid_y, scores, THRESHOLD)},
            "selected": {"threshold": threshold, **evaluate_scores(valid_y, scores, threshold)},
        }
    report["selected_model"] = max(
        report["models"],
        key=lambda name: (report["models"][name]["selected"]["f1"],
                          report["models"][name]["selected"]["recall"]),
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(forest, args.output_dir / f"{FOREST_VERSION}.joblib")
    (args.output_dir / "validation_comparison.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    for name, values in report["models"].items():
        metrics = values["selected"]
        print(f"{name}: seuil={metrics['threshold']:.6f}, F1={metrics['f1']:.4f}, "
              f"rappel={metrics['recall']:.4f}, precision={metrics['precision']:.4f}")
    print(f"Modele retenu sur validation : {report['selected_model']}")


if __name__ == "__main__":
    main()
