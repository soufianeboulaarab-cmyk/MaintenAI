import hashlib

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold

from evaluation.evaluate_frozen_anomalies import sha256
from preprocessing.ai4i_derived_features import FULL_FEATURES, PRODUCT_STRESS_FEATURES
from training.compare_ai4i import choose_threshold
from training.improve_ai4i_forest import build_forest, ranking, validation_threshold
from training.train_ai4i import evaluate_scores


SPECIALISTS = {"OSF": PRODUCT_STRESS_FEATURES, "TWF": FULL_FEATURES}
SCORE_WEIGHTS = ((0.1, 0.1), (0.25, 0.25), (0.5, 0.5), (0.5, 0.1), (0.1, 0.5))
SEED = 42


def combine_scores(matrix, configuration, logistic):
    if configuration["method"] == "logistic":
        return logistic.predict_proba(matrix)[:, 1]
    return matrix[:, 0] + matrix[:, 1:] @ configuration["weights"]


def specialist_development_splits(features, actual, development):
    groups, _ = pd.factorize(pd.MultiIndex.from_frame(features.iloc[development]))
    splitter = StratifiedGroupKFold(n_splits=4, shuffle=True, random_state=SEED)
    folds = [development[held] for _, held in splitter.split(features.iloc[development], actual[development], groups)]
    validation, blend = folds[:2]
    return np.concatenate(folds[2:]), blend, validation


def compare_specialists(features, target, flags, baseline_scores, baseline_threshold, development, test, output_dir):
    if not flags.isin([0, 1]).all().all():
        raise ValueError("Les indicateurs de panne doivent être binaires.")
    actual = target.eq(1).to_numpy()
    train, blend, validation = specialist_development_splits(features, actual, development)

    # Preserve the binary target for the final comparison. Exclude only ambiguous subtype labels.
    consistent = actual == flags.eq(1).any(axis=1).to_numpy()
    train_consistent = train[consistent[train]]
    validation_consistent = validation[consistent[validation]]
    matrix = np.empty((len(features), 1 + len(SPECIALISTS)))
    matrix[:, 0] = baseline_scores
    specialists = {}
    specialist_thresholds = {}
    label_counts = {}
    for column, (mode, feature_columns) in enumerate(SPECIALISTS.items(), 1):
        subtype = flags[mode].eq(1).to_numpy()
        model = build_forest(feature_columns, {"min_samples_leaf": 2, "max_features": 0.65})
        model.fit(features.iloc[train_consistent], subtype[train_consistent])
        matrix[:, column] = model.predict_proba(features)[:, 1]
        specialists[mode] = model
        specialist_thresholds[mode] = choose_threshold(
            subtype[validation_consistent], matrix[validation_consistent, column]
        )
        label_counts[mode] = int(subtype[train_consistent].sum())

    logistic = LogisticRegression(class_weight="balanced", random_state=SEED).fit(matrix[blend], actual[blend])
    baseline_validation = evaluate_scores(actual[validation], baseline_scores[validation], baseline_threshold)
    budget = baseline_validation["confusion_matrix"][0][1] - 1
    if budget < 0:
        raise ValueError("Le seuil de référence ne produit aucune fausse alerte sur la validation.")
    configurations = [{"method": "logistic"}, *(
        {"method": "weighted", "weights": weights} for weights in SCORE_WEIGHTS
    )]
    trials = []
    for configuration in configurations:
        scores = combine_scores(matrix[validation], configuration, logistic)
        threshold = validation_threshold(actual[validation], scores, budget)
        if threshold is not None:
            trials.append({
                **configuration,
                "threshold": threshold,
                "validation": evaluate_scores(actual[validation], scores, threshold),
            })
    if not trials:
        raise ValueError("Aucun seuil de combinaison ne respecte le budget de validation.")
    selected = max(trials, key=ranking)
    print(f"Combinaison figée sur la validation : {selected['method']}, seuil={selected['threshold']:.6f}", flush=True)

    test_baseline = baseline_scores[test]
    test_combined = combine_scores(matrix[test], selected, logistic)
    test_target = actual[test]
    baseline_alert = test_baseline >= baseline_threshold
    combined_alert = test_combined >= selected["threshold"]
    by_failure = {}
    for column, mode in enumerate(SPECIALISTS, 1):
        subtype = flags[mode].eq(1).to_numpy()[test] & test_target
        specialist_alert = matrix[test, column] >= specialist_thresholds[mode]
        by_failure[mode] = {
            "flagged_failures": int(subtype.sum()),
            "baseline_detected": int((subtype & baseline_alert).sum()),
            "specialist_detected": int((subtype & specialist_alert).sum()),
            "combined_detected": int((subtype & combined_alert).sum()),
            "specialist_false_alerts_on_healthy": int((~test_target & specialist_alert).sum()),
        }
    output_dir.mkdir(parents=True, exist_ok=True)
    artifact = output_dir / "ai4i-random-forest-specialists.joblib"
    joblib.dump({
        "specialists": specialists,
        "specialist_thresholds": specialist_thresholds,
        "combination": selected,
        "logistic": logistic if selected["method"] == "logistic" else None,
        "score_order": ("v2", *SPECIALISTS),
    }, artifact)
    return {
        "scope": "Kaggle S3E17; OSF and TWF are auxiliary training labels only",
        "artifact": artifact.name,
        "artifact_sha256": sha256(artifact),
        "test_row_index_sha256": hashlib.sha256(
            np.asarray(features.index[test], dtype="<i8").tobytes()
        ).hexdigest(),
        "train_rows": len(train),
        "excluded_ambiguous_train_rows": len(train) - len(train_consistent),
        "specialist_positive_training_rows": label_counts,
        "blend_rows": len(blend),
        "validation_rows": len(validation),
        "validation_false_positive_budget": budget,
        "baseline_validation": baseline_validation,
        "candidate": selected,
        "trials": trials,
        "specialist_thresholds": specialist_thresholds,
        "test": {
            "rows": len(test),
            "fault_rows": int(test_target.sum()),
            "healthy_rows": int((~test_target).sum()),
            "baseline": evaluate_scores(test_target, test_baseline, baseline_threshold),
            "combined": evaluate_scores(test_target, test_combined, selected["threshold"]),
            "failures_gained": int((test_target & combined_alert & ~baseline_alert).sum()),
            "failures_lost": int((test_target & baseline_alert & ~combined_alert).sum()),
            "by_failure": by_failure,
        },
    }
