import argparse
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.metrics import roc_curve
from sklearn.model_selection import StratifiedGroupKFold

from evaluation.ai4i_alert_interventions import compare_interventions
from evaluation.ai4i_error_analysis import FAILURE_FLAGS, analyze_errors
from evaluation.compare_ai4i_specialists import compare_specialists
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from preprocessing.ai4i_derived_features import FULL_FEATURES, PRODUCT_STRESS_FEATURES
from preprocessing.select_ai4i_features import select_features
from training.improve_ai4i_forest import VERSION, build_forest, ranking, validation_threshold
from training.train_ai4i import DATASETS, FEATURES, evaluate_scores, load_split


CALIBRATION_SEED = 42
PRODUCT_TYPES = ("L", "M", "H")
ADAPTATION_GRID = (
    (FULL_FEATURES, {"min_samples_leaf": 1, "max_features": "sqrt"}),
    (FULL_FEATURES, {"min_samples_leaf": 3, "max_features": 0.65}),
    (PRODUCT_STRESS_FEATURES, {"min_samples_leaf": 2, "max_features": 0.65, "class_weight": "balanced_subsample"}),
)


def evaluate_at_threshold(target, scores, threshold):
    metrics = evaluate_scores(target, scores, threshold)
    (tn, fp), (fn, tp) = metrics["confusion_matrix"]
    return {
        "fault_rows": tp + fn,
        "healthy_rows": tn + fp,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "true_negatives": tn,
        "false_positive_rate": fp / (tn + fp),
        "metrics": metrics,
    }


def external_split(features, target):
    groups, _ = pd.factorize(pd.MultiIndex.from_frame(features))
    split = StratifiedGroupKFold(n_splits=2, shuffle=True, random_state=CALIBRATION_SEED)
    calibration, test = next(split.split(features, target, groups))
    return calibration, test, groups


def compare_thresholds(features, target, scores, baseline):
    calibration, test, _ = external_split(features, target)
    calibration_target = target.iloc[calibration]
    calibration_scores = scores[calibration]
    test_target = target.iloc[test]
    if set(calibration_target.unique()) != {0, 1} or set(test_target.unique()) != {0, 1}:
        raise ValueError("Chaque moitié doit contenir des observations saines et des pannes.")

    initial = evaluate_at_threshold(calibration_target, calibration_scores, baseline)
    detected_scores = calibration_scores[(calibration_target.to_numpy() == 1) & (calibration_scores >= baseline)]
    # With score >= threshold, this is the highest threshold that retains every detected failure.
    max_threshold = float(detected_scores.min()) if detected_scores.size else 1.0
    best = evaluate_at_threshold(calibration_target, calibration_scores, max_threshold)
    selected = max_threshold if best["false_positives"] < initial["false_positives"] else baseline

    higher_scores = calibration_scores[calibration_scores > max_threshold]
    first_higher = None
    if higher_scores.size:
        higher_threshold = float(higher_scores.min())
        first_higher = {
            "threshold": higher_threshold,
            **evaluate_at_threshold(calibration_target, calibration_scores, higher_threshold),
        }

    return {
        "split": {
            "method": "first split of a two-fold stratified group split",
            "group": "identical values for the six model inputs",
            "random_state": CALIBRATION_SEED,
            "row_index_sha256": {
                name: hashlib.sha256(np.asarray(features.index[positions], dtype="<i8").tobytes()).hexdigest()
                for name, positions in (("calibration", calibration), ("test", test))
            },
        },
        "selection_rule": "raise the threshold only if it removes false positives without losing any baseline true positive in calibration",
        "baseline_threshold": baseline,
        "selected_threshold": selected,
        "highest_threshold_preserving_calibration_detections": max_threshold,
        "calibration": {
            "rows": len(calibration),
            "baseline": initial,
            "selected": best if selected != baseline else initial,
            "first_higher_threshold_losing_detections": first_higher,
        },
        "test": {
            "rows": len(test),
            "baseline": evaluate_at_threshold(test_target, scores[test], baseline),
            "selected": evaluate_at_threshold(test_target, scores[test], selected),
            "first_higher_threshold_losing_calibration_detections": (
                evaluate_at_threshold(test_target, scores[test], first_higher["threshold"])
                if first_higher is not None else None
            ),
        },
    }


def threshold_options(target, scores, budget):
    false_rate, true_rate, thresholds = roc_curve(target, scores, drop_intermediate=False)
    false_counts = np.rint(false_rate * (target == 0).sum()).astype(int)
    true_counts = np.rint(true_rate * (target == 1).sum()).astype(int)
    thresholds[0] = np.nextafter(scores.max(), np.inf)
    options = {}
    most_detections = -1
    for false_count, true_count, threshold in zip(false_counts, true_counts, thresholds):
        if false_count > budget:
            break
        if true_count > most_detections:
            options[int(false_count)] = (int(true_count), float(threshold))
            most_detections = true_count
    return options


def choose_product_thresholds(products, target, scores, budget):
    # At each total false-positive count, keep the combination that detects the most failures.
    frontier = {0: (0, ())}
    for product in PRODUCT_TYPES:
        mask = products == product
        options = threshold_options(target[mask], scores[mask], budget)
        combined = {}
        for previous_fp, (previous_tp, previous_thresholds) in frontier.items():
            for product_fp, (product_tp, threshold) in options.items():
                total_fp = previous_fp + product_fp
                if total_fp > budget:
                    break
                total_tp = previous_tp + product_tp
                if total_fp not in combined or total_tp > combined[total_fp][0]:
                    combined[total_fp] = (total_tp, (*previous_thresholds, threshold))
        frontier = combined
    best_fp = max(frontier, key=lambda count: (frontier[count][0], -count))
    return dict(zip(PRODUCT_TYPES, frontier[best_fp][1]))


def evaluate_product_thresholds(target, scores, products, baseline, thresholds):
    per_row_threshold = np.array([thresholds[product] for product in products])
    return {
        "rows": len(target),
        "baseline": evaluate_at_threshold(target, scores, baseline),
        "by_product_threshold": evaluate_at_threshold(target, scores, per_row_threshold),
        "by_product": {
            product: {
                "baseline": evaluate_at_threshold(target[mask], scores[mask], baseline),
                "by_product_threshold": evaluate_at_threshold(target[mask], scores[mask], thresholds[product]),
            }
            for product in PRODUCT_TYPES
            for mask in (products == product,)
        },
    }


def compare_product_thresholds(features, target, scores, baseline):
    calibration, test, _ = external_split(features, target)
    products = features["Type"].to_numpy()
    target = target.to_numpy()
    initial = evaluate_at_threshold(target[calibration], scores[calibration], baseline)
    budget = initial["false_positives"] - 1
    if budget < 0:
        raise ValueError("Le seuil de référence ne produit aucune fausse alerte sur la calibration.")
    thresholds = choose_product_thresholds(products[calibration], target[calibration], scores[calibration], budget)
    print(f"Seuils par produit figés avant le test : {thresholds}", flush=True)
    return {
        "split": {
            "group": "identical values for the six model inputs",
            "random_state": CALIBRATION_SEED,
            "test_row_index_sha256": hashlib.sha256(
                np.asarray(features.index[test], dtype="<i8").tobytes()
            ).hexdigest(),
        },
        "selection_rule": "maximize validation true positives with strictly fewer false positives than the global threshold",
        "validation_false_positive_budget": budget,
        "baseline_threshold": baseline,
        "product_thresholds": thresholds,
        "calibration": evaluate_product_thresholds(
            target[calibration], scores[calibration], products[calibration], baseline, thresholds
        ),
        "test": evaluate_product_thresholds(target[test], scores[test], products[test], baseline, thresholds),
    }


def adapt_forest(features, target, baseline_scores, baseline, output_dir):
    development, test, groups = external_split(features, target)
    split = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=CALIBRATION_SEED)
    train_positions, validation_positions = next(split.split(
        features.iloc[development], target.iloc[development], groups[development]
    ))
    train, validation = development[train_positions], development[validation_positions]
    valid_y = target.iloc[validation]
    reference = evaluate_at_threshold(valid_y, baseline_scores[validation], baseline)
    budget = max(0, reference["false_positives"] - 1)
    trials = []
    best = None
    best_model = None
    for columns, parameters in ADAPTATION_GRID:
        model = build_forest(columns, parameters).fit(features.iloc[train], target.iloc[train])
        scores = model.predict_proba(features.iloc[validation])[:, 1]
        threshold = validation_threshold(valid_y, scores, budget)
        trial = {"derived_features": columns, "parameters": parameters, "threshold": threshold}
        trials.append(trial)
        if threshold is None:
            continue
        trial["validation"] = evaluate_scores(valid_y, scores, threshold)
        if best is None or ranking(trial) > ranking(best):
            best, best_model = trial, model
    if best is None:
        raise ValueError("Aucun seuil d’adaptation ne respecte le budget de fausses alertes.")
    print(f"Seuil de la forêt adaptée figé : {best['threshold']:.6f}", flush=True)

    test_y = target.iloc[test]
    test_scores = best_model.predict_proba(features.iloc[test])[:, 1]
    output_dir.mkdir(parents=True, exist_ok=True)
    artifact = output_dir / "ai4i-random-forest-kaggle-adapted.joblib"
    joblib.dump(best_model, artifact)
    return {
        "adapted_model": artifact.name,
        "adapted_model_sha256": sha256(artifact),
        "split": {
            "group": "identical values for the six model inputs",
            "random_state": CALIBRATION_SEED,
            "train_rows": len(train),
            "validation_rows": len(validation),
            "test_rows": len(test),
            "test_row_index_sha256": hashlib.sha256(
                np.asarray(features.index[test], dtype="<i8").tobytes()
            ).hexdigest(),
        },
        "selection_rule": "maximize validation recall with strictly fewer false positives than the frozen v2",
        "validation_false_positive_budget": budget,
        "baseline_validation": reference,
        "candidate": best,
        "trials": trials,
        "test": {
            "baseline": evaluate_at_threshold(test_y, baseline_scores[test], baseline),
            "adapted": evaluate_at_threshold(test_y, test_scores, best["threshold"]),
        },
    }


def main():
    parser = argparse.ArgumentParser(description="Tester la forêt AI4I v2 figée sur un autre lot compatible.")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--source", required=True, help="URL de provenance du CSV évalué")
    parser.add_argument("--model-dir", type=Path, default=DATASETS / "processed" / VERSION)
    parser.add_argument("--splits-dir", type=Path, default=DATASETS / "processed" / "ai4i_splits")
    parser.add_argument("--specialists-dir", type=Path, default=DATASETS / "processed" / "ai4i-random-forest-specialists")
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--calibrate-threshold", action="store_true", help="Réserver une moitié pour le test du seuil.")
    mode.add_argument("--calibrate-by-product", action="store_true", help="Comparer un seuil global à des seuils pour L, M et H.")
    mode.add_argument("--adapt-forest", action="store_true", help="Entraîner et régler une autre forêt sur la moitié de développement.")
    mode.add_argument("--analyze-errors", action="store_true", help="Analyser les erreurs de la v2 au seuil figé sur la moitié de test.")
    mode.add_argument("--compare-specialists", action="store_true", help="Comparer les classifieurs OSF et TWF à la v2.")
    mode.add_argument("--compare-interventions", action="store_true", help="Tester l’ajout et le retrait d’alertes.")
    args = parser.parse_args()

    report = json.loads((args.model_dir / "comparison.json").read_text(encoding="utf-8"))
    artifact = args.model_dir / f"{VERSION}.joblib"
    model_digest = sha256(artifact)
    if (
        report["model_version"] != VERSION or report["model_sha256"] != model_digest
        or report["scikit_learn_version"] != sklearn.__version__ or report["features"] != FEATURES
    ):
        parser.error("Le modèle et son rapport d’entraînement ne correspondent pas.")
    threshold = report["candidate"]["threshold"]
    reference_splits = []
    for split, expected in (
        ("train", report["train_sha256"]),
        ("validation", report["validation_sha256"]),
        ("test", report["test"]["sha256"]),
    ):
        features, _, digest = load_split(args.splits_dir / f"{split}.csv")
        if digest != expected:
            parser.error(f"Le lot AI4I {split} ne correspond pas au rapport du modèle.")
        reference_splits.append(features)

    data = pd.read_csv(args.input)
    features, target = select_features(data)
    if not features["Type"].isin(("L", "M", "H")).all() or not np.isfinite(features[FEATURES[1:]]).all().all():
        parser.error("Les entrées externes doivent respecter le schéma et les catégories AI4I.")
    known = pd.MultiIndex.from_frame(pd.concat(reference_splits).drop_duplicates())
    overlap = pd.MultiIndex.from_frame(features).isin(known)
    test_x, test_y = features.loc[~overlap], target.loc[~overlap]
    if set(test_y.unique()) != {0, 1}:
        parser.error("Le lot inédit doit contenir des observations saines et des pannes.")

    model = joblib.load(artifact)
    scores = model.predict_proba(test_x)[:, 1]
    result = {
        "source": args.source,
        "model_version": VERSION,
        "model_sha256": model_digest,
        "scikit_learn_version": sklearn.__version__,
        "input_sha256": sha256(args.input),
        "threshold": threshold,
        "features": FEATURES,
        "input_rows": len(data),
        "rows_matching_ai4i_features": int(overlap.sum()),
        "overlap_rule": "exact match on all six model inputs after Celsius conversion; AI4I train, validation and test",
        "evaluated_rows": len(test_y),
        "duplicates_by_input_within_evaluated_lot": int(test_x.duplicated().sum()),
    }
    if args.calibrate_threshold:
        result.update(compare_thresholds(test_x, test_y, scores, threshold))
    elif args.calibrate_by_product:
        result.update(compare_product_thresholds(test_x, test_y, scores, threshold))
    elif args.adapt_forest:
        result.update(adapt_forest(test_x, test_y, scores, threshold, args.output.parent))
    elif args.analyze_errors:
        _, reserved, _ = external_split(test_x, test_y)
        reserved_x, reserved_y = test_x.iloc[reserved], test_y.iloc[reserved]
        reserved_scores = scores[reserved]
        flags = data.loc[reserved_x.index, list(FAILURE_FLAGS)]
        result["test"] = {
            "rows": len(reserved),
            "row_index_sha256": hashlib.sha256(
                np.asarray(reserved_x.index, dtype="<i8").tobytes()
            ).hexdigest(),
            **evaluate_at_threshold(reserved_y, reserved_scores, threshold),
            **analyze_errors(reserved_x, reserved_y, reserved_scores, flags, threshold),
        }
    elif args.compare_specialists:
        development, reserved, _ = external_split(test_x, test_y)
        flags = data.loc[test_x.index, list(FAILURE_FLAGS)]
        result.update(compare_specialists(
            test_x, test_y, flags, scores, threshold, development, reserved, args.output.parent
        ))
    elif args.compare_interventions:
        development, reserved, _ = external_split(test_x, test_y)
        result.update(compare_interventions(
            test_x, test_y, scores, development, reserved, result, args.specialists_dir, args.output.parent
        ))
    else:
        result.update(evaluate_at_threshold(test_y, scores, threshold))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, result)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
