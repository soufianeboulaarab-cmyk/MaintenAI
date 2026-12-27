"""Fit AI4I failure specialists and compare them to the frozen V2."""

import argparse
import hashlib
import json
from itertools import product
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.tree import DecisionTreeClassifier

from app.services.ai4i_wear import SPECIALISTS, add_wear_score, combine, specialist_scores
from preprocessing.ai4i_derived_features import FULL_FEATURES, add_ai4i_features
from preprocessing.select_ai4i_features import select_features
from training.improve_ai4i_forest import VERSION, build_forest, ranking, validation_threshold
from training.train_ai4i import DATASETS, FEATURES, NUMERIC, evaluate_scores, load_split

FAILURE_TYPES = (*SPECIALISTS, "TWF", "RNF")
PRODUCTS = ("L", "M", "H")


def aligned_labels(raw, start, features, target):
    segment = raw.iloc[start:start + len(features)].reset_index(drop=True)
    inputs, expected_target = select_features(segment)
    if (not np.array_equal(inputs["Type"], features["Type"])
            or not np.allclose(inputs[NUMERIC], features[NUMERIC], rtol=0, atol=1e-9)
            or not np.array_equal(expected_target, target)):
        raise ValueError("Les annotations brutes ne correspondent pas au découpage AI4I.")
    flags = segment.loc[:, FAILURE_TYPES]
    if not flags.isin([0, 1]).all().all():
        raise ValueError("Les étiquettes de panne doivent être binaires.")
    return flags


def fit_specialists(features, flags, consistent, depth, leaf):
    models = {}
    for mode, columns in SPECIALISTS.items():
        for variant in PRODUCTS if mode == "OSF" else (None,):
            mask = consistent if variant is None else consistent & features["Type"].eq(variant)
            target = flags.loc[mask, mode]
            if target.nunique() != 2:
                raise ValueError(f"Échantillons insuffisants pour {mode}, variante {variant}.")
            model = DecisionTreeClassifier(max_depth=depth, min_samples_leaf=leaf, random_state=42)
            models[mode, variant] = model.fit(features.loc[mask, list(columns)], target)
    return models


def fit_wear_models(features, flags, consistent):
    wear = ["Tool wear [min]"]
    target = flags.loc[consistent, "TWF"]
    fitted = {}
    for depth in (2, 4):
        columns = wear if depth == 2 else [*wear, "wearTimesTorque", "mechanicalPowerW", "temperatureDeltaC"]
        tree = DecisionTreeClassifier(max_depth=depth, min_samples_leaf=12, random_state=42)
        fitted[f"wear_tree_{depth}"] = (tree.fit(features.loc[consistent, columns], target), columns)
    forest = build_forest(FULL_FEATURES, {"min_samples_leaf": 8, "max_features": 0.65,
                                         "n_estimators": 150, "class_weight": None})
    fitted["wear_forest"] = (forest.fit(features.loc[consistent, FEATURES], target), FEATURES)
    return fitted


def compared_detections(target, flags, baseline, candidate):
    recovered = target & candidate & ~baseline
    lost = target & baseline & ~candidate
    report = {
        "failures_recovered": int(recovered.sum()),
        "failures_lost": int(lost.sum()),
        "false_alerts_removed": int((~target & baseline & ~candidate).sum()),
        "false_alerts_added": int((~target & candidate & ~baseline).sum()),
        "by_type": {},
    }
    masks = {mode: target & flags[mode].eq(1).to_numpy() for mode in FAILURE_TYPES}
    masks["untyped"] = target & ~flags.eq(1).any(axis=1).to_numpy()
    for mode, mask in masks.items():
        report["by_type"][mode] = {
            "failures": int(mask.sum()),
            "v2_detected": int((mask & baseline).sum()),
            "candidate_detected": int((mask & candidate).sum()),
        }
    return report


def compare(raw_path, splits, reference, output):
    train_x, train_y, train_digest = load_split(splits / "train.csv")
    valid_x, valid_y, valid_digest = load_split(splits / "validation.csv")
    metadata = json.loads((reference / "test_evaluation.json").read_text(encoding="utf-8"))
    baseline_config = json.loads((reference / "comparison.json").read_text(encoding="utf-8"))
    with (reference / f"{VERSION}.joblib").open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if (metadata["model_version"] != VERSION or metadata["model_sha256"] != digest
                or baseline_config["model_sha256"] != digest or metadata["threshold"] != 0.21
                or metadata["scikit_learn_version"] != sklearn.__version__ or metadata["features"] != FEATURES
                or (train_digest, valid_digest) != (baseline_config["train_sha256"], baseline_config["validation_sha256"])):
            raise ValueError("Le modèle, le seuil ou le découpage ne correspond pas à la V2 de référence.")
        stream.seek(0)
        baseline = joblib.load(stream)

    raw = pd.read_csv(raw_path)
    train_flags = aligned_labels(raw, 0, train_x, train_y)
    consistent = train_y.eq(train_flags.eq(1).any(axis=1))
    train_features = add_ai4i_features(train_x, FULL_FEATURES)
    valid_features = add_ai4i_features(valid_x, FULL_FEATURES)
    valid_v2 = baseline.predict_proba(valid_x)[:, 1]
    baseline_validation = evaluate_scores(valid_y, valid_v2, metadata["threshold"])
    budget = baseline_validation["confusion_matrix"][0][1] - 1
    v2_adjusted_threshold = validation_threshold(valid_y, valid_v2, budget)
    trials = []
    best = None
    best_models = None
    for depth, leaf in product((2, 3, 5), (1, 3, 8)):
        models = fit_specialists(train_features, train_flags, consistent, depth, leaf)
        mode_scores = specialist_scores(models, valid_features)
        choices = [("max", 0.0), *product(("max", "blend"), (0.25, 0.5, 0.75, 1.0))]
        for method, weight in choices:
            scores = combine(mode_scores, valid_v2, method, weight)
            threshold = validation_threshold(valid_y, scores, budget)
            if threshold is None:
                continue
            trial = {"depth": depth, "min_samples_leaf": leaf, "method": method, "v2_weight": weight,
                     "threshold": threshold, "validation": evaluate_scores(valid_y, scores, threshold)}
            trials.append(trial)
            if best is None or ranking(trial) > ranking(best):
                best, best_models = trial, models
    if best is None:
        raise ValueError("Aucun candidat ne respecte le budget fixé sur la validation.")
    wear_models = fit_wear_models(train_features, train_flags, consistent)
    wear_best = None
    references = {
        "physical": combine(specialist_scores(best_models, valid_features), valid_v2, best["method"], best["v2_weight"]),
        "v2": valid_v2,
    }
    for name, (model, columns) in wear_models.items():
        wear = model.predict_proba(valid_features[columns])[:, 1]
        for base, method, weight in product(references, ("max", "blend"), (0.25, 0.5, 1.0, 2.0, 4.0)):
            scores = add_wear_score(references[base], wear, method, weight)
            threshold = validation_threshold(valid_y, scores, budget)
            if threshold is None:
                continue
            trial = {"wear_model": name, "base": base, "method": method, "wear_weight": weight,
                     "threshold": threshold, "validation": evaluate_scores(valid_y, scores, threshold)}
            trials.append(trial)
            if wear_best is None or ranking(trial) > ranking(wear_best):
                wear_best = trial
    if wear_best is None:
        raise ValueError("Aucune variante incluant l’usure ne respecte le budget de validation.")
    choose_wear = ranking(wear_best) > ranking(best)
    selected = wear_best if choose_wear else best
    print(f"Candidat figé sur la validation : {selected}", flush=True)

    test_x, test_y, test_digest = load_split(splits / "test.csv")
    if test_digest != metadata["test"]["sha256"] or test_digest in (train_digest, valid_digest):
        raise ValueError("La comparaison doit utiliser le lot de test d'origine.")
    test_flags = aligned_labels(raw, len(train_y) + len(valid_y), test_x, test_y)
    test_v2 = baseline.predict_proba(test_x)[:, 1]
    test_features = add_ai4i_features(test_x, FULL_FEATURES)
    test_modes = specialist_scores(best_models, test_features)
    test_physical = combine(test_modes, test_v2, best["method"], best["v2_weight"])
    model, columns = wear_models[wear_best["wear_model"]]
    wear_base = test_physical if wear_best["base"] == "physical" else test_v2
    test_wear = add_wear_score(wear_base, model.predict_proba(test_features[columns])[:, 1],
                               wear_best["method"], wear_best["wear_weight"])
    test_candidate = test_wear if choose_wear else test_physical
    actual = test_y.eq(1).to_numpy()
    baseline_alert = test_v2 >= metadata["threshold"]
    test = {
        "rows": len(test_y), "sha256": test_digest,
        "v2": evaluate_scores(test_y, test_v2, metadata["threshold"]),
        "v2_threshold_only": {"threshold": v2_adjusted_threshold,
                              "metrics": evaluate_scores(test_y, test_v2, v2_adjusted_threshold)},
        "candidate": evaluate_scores(test_y, test_candidate, selected["threshold"]),
        "wear_variant": {"configuration": wear_best, "metrics": evaluate_scores(test_y, test_wear, wear_best["threshold"]),
                         **compared_detections(actual, test_flags, baseline_alert, test_wear >= wear_best["threshold"])},
        **compared_detections(actual, test_flags, baseline_alert, test_candidate >= selected["threshold"]),
    }
    output.mkdir(parents=True, exist_ok=True)
    artifact = output / "specialists.joblib"
    joblib.dump({"models": best_models, "physical_configuration": best, "wear_model": (model, columns) if choose_wear else None,
                 "configuration": selected, "v2_sha256": digest}, artifact)
    report = {
        "reference": VERSION, "reference_sha256": digest, "reference_threshold": metadata["threshold"],
        "artifact_sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
        "features": FEATURES, "scikit_learn_version": sklearn.__version__,
        "training_rows": len(train_y), "excluded_ambiguous_training_rows": int((~consistent).sum()),
        "train_sha256": train_digest, "validation_sha256": valid_digest,
        "validation_false_alert_budget": budget, "v2_validation": baseline_validation,
        "selected": selected, "trials": trials, "test": test,
    }
    (output / "comparison.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return test


if __name__ == "__main__":
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=DATASETS / "raw" / "ai4i2020.csv")
    parser.add_argument("--splits", type=Path, default=processed / "ai4i_splits")
    parser.add_argument("--reference", type=Path, default=processed / VERSION)
    parser.add_argument("--output", type=Path, default=processed / "ai4i-v2-physical-specialists")
    args = parser.parse_args()
    print(json.dumps(compare(args.raw, args.splits, args.reference, args.output), indent=2))
