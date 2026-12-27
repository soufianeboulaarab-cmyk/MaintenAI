import hashlib
import json

import joblib
import numpy as np
from sklearn.metrics import roc_curve

from evaluation.compare_ai4i_specialists import combine_scores, specialist_development_splits
from evaluation.evaluate_frozen_anomalies import sha256
from preprocessing.ai4i_derived_features import FULL_FEATURES
from training.improve_ai4i_forest import build_forest


SCORE_COLUMNS = ("score_v2", "score_surcharge", "score_usure")
HARD_NEGATIVE_WEIGHT = 4
FOREST_PARAMETERS = {"min_samples_leaf": 3, "max_features": 0.65}


def results(target, baseline, alarms):
    return {
        "detected": int((target & alarms).sum()),
        "missed": int((target & ~alarms).sum()),
        "false_alerts": int((~target & alarms).sum()),
        "failures_recovered": int((target & alarms & ~baseline).sum()),
        "failures_lost": int((target & baseline & ~alarms).sum()),
    }


def roc_counts(target, score):
    false_rate, true_rate, thresholds = roc_curve(target, score, drop_intermediate=False)
    thresholds[0] = np.nextafter(score.max(), np.inf)
    false_counts = np.rint(false_rate * (~target).sum()).astype(int)
    true_counts = np.rint(true_rate * target.sum()).astype(int)
    return false_counts, true_counts, thresholds


def choose_interventions(target, baseline, score):
    rescued_fp, rescued_tp, rescue_thresholds = roc_counts(target[~baseline], score[~baseline])
    kept_fp, kept_tp, veto_thresholds = roc_counts(target[baseline], score[baseline])
    possible_fp = rescued_fp[:, None] + kept_fp
    possible_tp = rescued_tp[:, None] + kept_tp
    budget = int((~target & baseline).sum()) - 1
    feasible = possible_fp <= budget
    max_tp = possible_tp[feasible].max()
    best_recall = feasible & (possible_tp == max_tp)
    min_fp = possible_fp[best_recall].min()
    candidates = np.argwhere(best_recall & (possible_fp == min_fp))
    rescue, veto = max(candidates, key=lambda pair: (kept_tp[pair[1]], -rescued_fp[pair[0]]))
    return {"rescue_threshold": float(rescue_thresholds[rescue]), "veto_threshold": float(veto_thresholds[veto])}


def intervention_results(target, baseline, score, cuts):
    rescued = ~baseline & (score >= cuts["rescue_threshold"])
    kept = baseline & (score >= cuts["veto_threshold"])
    return {
        "baseline": results(target, baseline, baseline),
        "rescue_only": results(target, baseline, baseline | rescued),
        "veto_only": results(target, baseline, kept),
        "combined": results(target, baseline, kept | rescued),
    }


def intervention_inputs(features, v2_scores, bundle):
    matrix = np.column_stack([
        v2_scores, *(bundle["specialists"][mode].predict_proba(features)[:, 1] for mode in ("OSF", "TWF")),
    ])
    baseline_score = combine_scores(matrix, bundle["combination"], bundle["logistic"])
    annotated = features.assign(**{name: matrix[:, index] for index, name in enumerate(SCORE_COLUMNS)})
    return annotated, baseline_score


def fit_corrector(annotated, actual, train, sample_weight):
    corrector = build_forest(FULL_FEATURES, FOREST_PARAMETERS, additional_numeric=SCORE_COLUMNS)
    return corrector.fit(annotated.iloc[train], actual[train], classifier__sample_weight=sample_weight)


def compare_interventions(features, target, v2_scores, development, test, source, reference_dir, output_dir):
    reference = json.loads((reference_dir / "comparison.json").read_text(encoding="utf-8"))
    reference_artifact = reference_dir / reference["artifact"]
    test_hash = hashlib.sha256(np.asarray(features.index[test], dtype="<i8").tobytes()).hexdigest()
    if (
        reference["input_sha256"] != source["input_sha256"]
        or reference["model_sha256"] != source["model_sha256"]
        or reference["test_row_index_sha256"] != test_hash
        or reference["artifact_sha256"] != sha256(reference_artifact)
    ):
        raise ValueError("La combinaison de référence ou le lot réservé ne correspond pas au rapport précédent.")
    bundle = joblib.load(reference_artifact)
    actual = target.eq(1).to_numpy()
    _, train, validation = specialist_development_splits(features, actual, development)
    annotated, baseline_score = intervention_inputs(features, v2_scores, bundle)
    baseline = baseline_score >= bundle["combination"]["threshold"]

    false_fire = ~actual[train] & baseline[train]
    if not false_fire.any():
        raise ValueError("L’entraînement ne contient aucune fausse alerte de la combinaison de référence.")
    median_false_score = float(np.median(baseline_score[train][false_fire]))
    hard = false_fire & (baseline_score[train] >= median_false_score)
    weights = np.ones(len(train))
    weights[hard] = HARD_NEGATIVE_WEIGHT

    analyses = {}
    for name, sample_weight in (("unweighted", np.ones(len(train))), ("hard_negative_weighting", weights)):
        corrector = fit_corrector(annotated, actual, train, sample_weight)
        validation_scores = corrector.predict_proba(annotated.iloc[validation])[:, 1]
        cuts = choose_interventions(actual[validation], baseline[validation], validation_scores)
        validation_results = intervention_results(actual[validation], baseline[validation], validation_scores, cuts)
        test_scores = corrector.predict_proba(annotated.iloc[test])[:, 1]
        analyses[name] = {
            **cuts,
            "validation": validation_results,
            "test": intervention_results(actual[test], baseline[test], test_scores, cuts),
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    artifact = output_dir / "ai4i-alert-interventions.joblib"
    joblib.dump({"corrector": corrector, "cuts": cuts, "score_columns": SCORE_COLUMNS}, artifact)
    return {
        "reference_artifact_sha256": reference["artifact_sha256"],
        "test_row_index_sha256": test_hash,
        "artifact": artifact.name,
        "artifact_sha256": sha256(artifact),
        "training_rows": len(train),
        "validation_rows": len(validation),
        "test_rows": len(test),
        "test_fault_rows": int(actual[test].sum()),
        "hard_negatives_weighted": int(hard.sum()),
        "hard_negative_weight": HARD_NEGATIVE_WEIGHT,
        "hard_negative_minimum_reference_score": median_false_score,
        "selection_rule": "maximize validation detections with fewer false alerts than the frozen combination",
        "analyses": analyses,
    }
