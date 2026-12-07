import argparse
import hashlib
import json
from io import BytesIO
from pathlib import Path

import joblib
import pandas as pd
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from preprocessing.select_ai4i_features import CELSIUS_COLUMNS, DATASETS, SOURCE_FEATURES, TARGET


FEATURES = [CELSIUS_COLUMNS.get(column, column) for column in SOURCE_FEATURES]
CATEGORICAL = ["Type"]
NUMERIC = [column for column in FEATURES if column not in CATEGORICAL]
THRESHOLD = 0.5
MODEL_VERSION = "ai4i-logistic-v1"


def load_split(path: Path):
    content = path.read_bytes()
    data = pd.read_csv(BytesIO(content))
    inputs = data.loc[:, FEATURES]
    target = data[TARGET]
    if inputs.isna().any().any() or set(target.unique()) != {0, 1}:
        raise ValueError(f"{path.name} doit contenir des valeurs complètes et les deux classes.")
    return inputs, target, hashlib.sha256(content).hexdigest()


def evaluate_scores(target, scores, threshold):
    predictions = scores >= threshold
    return {
        "accuracy": accuracy_score(target, predictions),
        "majority_accuracy": float((target == 0).mean()),
        "precision": precision_score(target, predictions, zero_division=0),
        "recall": recall_score(target, predictions, zero_division=0),
        "f1": f1_score(target, predictions, zero_division=0),
        "average_precision": average_precision_score(target, scores),
        "confusion_matrix": confusion_matrix(target, predictions, labels=[0, 1]).tolist(),
    }


def main():
    parser = argparse.ArgumentParser(description="Entraîner la baseline AI4I et évaluer sur la validation.")
    parser.add_argument("--splits-dir", type=Path, default=DATASETS / "processed" / "ai4i_splits")
    parser.add_argument("--output-dir", type=Path, default=DATASETS / "processed" / MODEL_VERSION)
    args = parser.parse_args()

    train_x, train_y, train_hash = load_split(args.splits_dir / "train.csv")
    valid_x, valid_y, valid_hash = load_split(args.splits_dir / "validation.csv")
    preprocessing = ColumnTransformer([
        ("product_type", OneHotEncoder(handle_unknown="error"), CATEGORICAL),
        ("numeric", StandardScaler(), NUMERIC),
    ])
    model = Pipeline([
        ("preprocessing", preprocessing),
        ("classifier", LogisticRegression(class_weight="balanced", max_iter=1000)),
    ])
    model.fit(train_x, train_y)

    scores = model.predict_proba(valid_x)[:, 1]
    metrics = evaluate_scores(valid_y, scores, THRESHOLD)
    report = {
        "model_version": MODEL_VERSION,
        "scikit_learn_version": sklearn.__version__,
        "features": FEATURES,
        "target": TARGET,
        "temperature_unit": "°C",
        "class_weight": "balanced",
        "threshold": THRESHOLD,
        "train": {"rows": len(train_y), "sha256": train_hash},
        "validation": {"rows": len(valid_y), "sha256": valid_hash, "metrics": metrics},
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, args.output_dir / "pipeline.joblib")
    (args.output_dir / "metrics.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
