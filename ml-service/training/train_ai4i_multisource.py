import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.model_selection import train_test_split

from evaluation.evaluate_ai4i_correctors_external import (
    FIGSHARE_COLUMNS, FIGSHARE_SOURCE, load_verified_artifact, matching_inputs,
)
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from preprocessing.ai4i_derived_features import FULL_FEATURES
from preprocessing.select_ai4i_features import TARGET, select_features
from training.improve_ai4i_forest import VERSION, build_forest, validation_threshold
from training.train_ai4i import DATASETS, FEATURES, evaluate_scores


SEED = 20261213
TEST_ROWS = 20000
TEST_GENERATOR = "https://github.com/danmcleran/tinymind/blob/master/examples/predictive_maintenance/predictive_maintenance.cpp"
AI4I_SOURCE = "https://doi.org/10.24432/C5HS5C"
KAGGLE_SOURCE = "https://www.kaggle.com/competitions/playground-series-s3e17/data"


def synthetic_holdout(n, seed, include_failure_modes=False):
    # Independent NumPy implementation of the published TinyMind fallback assumptions.
    rng = np.random.default_rng(seed)
    product = rng.choice(["L", "M", "H"], n, p=[0.5, 0.3, 0.2])
    air = 300 + rng.normal(0, 2, n)
    process = air + 10 + rng.normal(0, 1, n)
    torque = rng.normal(40, 10, n).clip(3.8, 76.6)
    rpm = rng.normal(1538, 180, n).clip(1168, 2886)
    wear = rng.uniform(0, 253, n)
    power = torque * rpm * (2 * np.pi / 60)
    strain_limit = np.select([product == "L", product == "M"], [11000, 12000], default=13000)
    modes = {
        "TWF": (wear >= 200) & (wear <= 240) & (rng.random(n) < 0.10),
        "HDF": (np.abs(process - air) < 8.6) & (rpm < 1380),
        "PWF": (power < 3500) | (power > 9000),
        "OSF": wear * torque > strain_limit,
        "RNF": rng.random(n) < 0.001,
    }
    failure = np.logical_or.reduce(list(modes.values()))
    data = pd.DataFrame({
        "Type": product,
        "Air temperature [K]": air,
        "Process temperature [K]": process,
        "Rotational speed [rpm]": rpm,
        "Torque [Nm]": torque,
        "Tool wear [min]": wear,
        TARGET: failure.astype(int),
    })
    return data.assign(**modes) if include_failure_modes else data


def read_source(path, source):
    if source == "figshare":
        raw = pd.read_csv(path, sep=";").rename(columns=FIGSHARE_COLUMNS)
        raw["Type"] = raw["Type"].map({0: "L", 1: "M", 2: "H"})
    else:
        raw = pd.read_csv(path)
    features, target = select_features(raw)
    return features.assign(**{TARGET: target}, source=source)


def summarize(target, scores, threshold):
    metrics = evaluate_scores(target, scores, threshold)
    (tn, fp), (fn, tp) = metrics["confusion_matrix"]
    return {
        "threshold": threshold, "faults_detected": tp, "faults_missed": fn,
        "false_alerts": fp, "healthy_rows": tn + fp, "false_alert_rate_per_healthy_row": fp / (tn + fp),
        "metrics": metrics,
    }


def make_training_split(pooled):
    conflicting = pooled.groupby(FEATURES, sort=False)[TARGET].transform("nunique").gt(1)
    consistent = pooled.loc[~conflicting]
    cleaned = consistent.drop_duplicates(FEATURES)
    train, validation = train_test_split(
        cleaned, test_size=0.2, random_state=SEED,
        stratify=cleaned["source"] + ":" + cleaned[TARGET].astype(str),
    )
    return train, validation, int(conflicting.sum()), len(consistent) - len(cleaned)


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Comparer la v2 à une forêt entraînée sur trois sources AI4I compatibles.")
    parser.add_argument("--ai4i", type=Path, default=DATASETS / "raw" / "ai4i2020.csv")
    parser.add_argument("--kaggle", type=Path, required=True)
    parser.add_argument("--figshare", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=processed / "ai4i-random-forest-multisource")
    args = parser.parse_args()

    sources = {"ai4i": args.ai4i, "kaggle": args.kaggle, "figshare": args.figshare}
    source_tables = {name: read_source(path, name) for name, path in sources.items()}
    pooled = pd.concat(source_tables.values(), ignore_index=True)
    train, validation, conflicts, duplicates = make_training_split(pooled)
    source_weights = len(train) / (len(sources) * train["source"].value_counts())
    sample_weight = train["source"].map(source_weights).to_numpy()

    v2_dir = processed / VERSION
    reference = json.loads((v2_dir / "comparison.json").read_text(encoding="utf-8"))
    if reference["scikit_learn_version"] != sklearn.__version__ or reference["features"] != FEATURES:
        parser.error("Le modèle historique n'est pas compatible avec cet environnement.")
    v2 = load_verified_artifact(v2_dir / f"{VERSION}.joblib", reference["model_sha256"])
    v2_threshold = reference["candidate"]["threshold"]
    historical_validation = summarize(validation[TARGET], v2.predict_proba(validation[FEATURES])[:, 1], v2_threshold)

    parameters = {key: reference["candidate"][key] for key in ("min_samples_leaf", "max_features")}
    model = build_forest(FULL_FEATURES, parameters)
    model.fit(train[FEATURES], train[TARGET], classifier__sample_weight=sample_weight)
    validation_scores = model.predict_proba(validation[FEATURES])[:, 1]
    threshold = validation_threshold(validation[TARGET], validation_scores, historical_validation["false_alerts"])
    if threshold is None:
        parser.error("Aucun seuil candidat ne respecte le budget de fausses alertes sur la validation.")
    validation_result = summarize(validation[TARGET], validation_scores, threshold)
    print(f"Forêt entraînée sur {len(train)} lignes; seuil figé à {threshold:.6f}.", flush=True)

    raw_holdout = synthetic_holdout(TEST_ROWS, SEED)
    test_x, test_y = select_features(raw_holdout)
    overlap = matching_inputs(test_x, pooled[FEATURES])
    test_x, test_y = test_x.loc[~overlap], test_y.loc[~overlap]
    if (matching_inputs(validation[FEATURES], train[FEATURES]).any() or set(test_y.unique()) != {0, 1}):
        parser.error("Les lots ne satisfont pas le protocole d'évaluation.")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    artifact = args.output_dir / "ai4i-random-forest-multisource.joblib"
    joblib.dump(model, artifact)
    test_path = args.output_dir / "synthetic_holdout.csv"
    raw_holdout.loc[~overlap].to_csv(test_path, index=False)
    report = {
        "model_sha256": sha256(artifact),
        "v2_model_sha256": reference["model_sha256"],
        "scikit_learn_version": sklearn.__version__,
        "features": FEATURES,
        "derived_features": FULL_FEATURES,
        "seed": SEED,
        "sources": {
            name: {"url": url, "sha256": sha256(sources[name]), "input_rows": len(source_tables[name]),
                   "training_rows": int(train["source"].eq(name).sum()),
                   "validation_rows": int(validation["source"].eq(name).sum())}
            for name, url in (("ai4i", AI4I_SOURCE), ("kaggle", KAGGLE_SOURCE), ("figshare", FIGSHARE_SOURCE))
        },
        "rows_dropped_conflicting_targets": conflicts,
        "rows_dropped_exact_duplicates": duplicates,
        "training_source_weighting": "each of the three sources has the same total sample weight before class weighting",
        "selection_rule": "maximize validation recall at or below the frozen v2 validation false alert count",
        "validation": {"rows": len(validation), "v2": historical_validation, "multisource": validation_result},
        "test": {
            "generator_reference": TEST_GENERATOR,
            "synthetic": True,
            "input_rows": TEST_ROWS,
            "overlaps_removed": int(overlap.sum()),
            "rows": len(test_y),
            "faults": int(test_y.sum()),
            "sha256": sha256(test_path),
            "v2": summarize(test_y, v2.predict_proba(test_x)[:, 1], v2_threshold),
            "multisource": summarize(test_y, model.predict_proba(test_x)[:, 1], threshold),
        },
    }
    write_json(args.output_dir / "comparison.json", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
