"""Audit missed AI4I tool wear failures and evaluate a causal rescue rule."""

import argparse
import hashlib
import json
from itertools import product
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from app.services.ai4i_wear import VERSION as WEAR_VERSION, WEAR_COLUMNS, reference_scores
from preprocessing.ai4i_derived_features import FULL_FEATURES, add_ai4i_features
from training.compare_ai4i_v2_specialists import aligned_labels, compared_detections
from training.improve_ai4i_forest import VERSION
from training.train_ai4i import DATASETS, evaluate_scores, load_split

WEAR = "Tool wear [min]"
RISK_COLUMNS = [WEAR, "wearAbove190", "wearAbove210", "powerSpread", "thermalMean",
                "toolCuts", "increment", "producedL", "producedM"]


def history_features(raw_inputs):
    features = add_ai4i_features(raw_inputs, FULL_FEATURES)
    life = features[WEAR].diff().lt(0).cumsum()
    cycles = features.groupby(life, sort=False)
    return features.assign(
        wearAbove190=(features[WEAR] - 190).clip(lower=0),
        wearAbove210=(features[WEAR] - 210).clip(lower=0),
        powerSpread=cycles["mechanicalPowerW"].transform(lambda x: x.rolling(5, min_periods=1).std(ddof=0)),
        thermalMean=cycles["temperatureDeltaC"].transform(lambda x: x.rolling(5, min_periods=1).mean()),
        toolCuts=cycles.cumcount() + 1,
        increment=cycles[WEAR].diff().fillna(0),
        producedL=features["Type"].eq("L").astype(int).groupby(life).cumsum() / (cycles.cumcount() + 1),
        producedM=features["Type"].eq("M").astype(int).groupby(life).cumsum() / (cycles.cumcount() + 1),
    )


def pick_rule(scores, physical, risk, target, wear, reference, threshold, budget):
    # Search only the validation lot. Preserve every non-wear failure the
    # reference already detects and reject every rule over the false-alert budget.
    protected = target & ~wear & reference
    best = None
    best_rank = None
    for cutoff, high_confidence in product((threshold, 0.24, 0.3, 0.4, 0.55), (None, 0.5, 0.8)):
        core = scores >= cutoff
        if high_confidence is not None:
            core |= physical >= high_confidence
        false_alarms = int((core & ~target).sum())
        if false_alarms > budget:
            continue
        eligible = np.flatnonzero(~core & np.isfinite(risk))
        ordered = eligible[np.argsort(-risk[eligible], kind="stable")]
        boundaries = np.flatnonzero(np.r_[risk[ordered][1:] != risk[ordered][:-1], True]) if ordered.size else []
        positions = np.r_[-1, np.asarray(boundaries, dtype=int)]
        gains = [np.r_[0, np.cumsum(mask[ordered])] for mask in (wear, target, ~target, protected)]
        for position in positions:
            count = position + 1
            false_count = false_alarms + int(gains[2][count])
            if false_count > budget or int((protected & core).sum()) + int(gains[3][count]) != int(protected.sum()):
                continue
            true_count = int((target & core).sum()) + int(gains[1][count])
            if true_count < int((target & reference).sum()):
                continue
            wear_count = int((wear & core).sum()) + int(gains[0][count])
            rank = wear_count, true_count, -false_count
            if best_rank is None or rank > best_rank:
                best = {"cutoff": cutoff, "physical_cutoff": high_confidence,
                        "rescue_cutoff": float(risk[ordered[position]]) if count else None,
                        "validation": {"wear_detected": wear_count, "failures_detected": true_count,
                                       "false_alerts": false_count}}
                best_rank = rank
    return best, best_rank


def decisions(rule, scores, physical, risk):
    alerts = scores >= rule["cutoff"]
    if rule["physical_cutoff"] is not None:
        alerts |= physical >= rule["physical_cutoff"]
    if rule["rescue_cutoff"] is not None:
        alerts |= risk >= rule["rescue_cutoff"]
    return alerts


def wear_reset_after(features):
    # Score the preceding cut only once the subsequent observation has arrived.
    wear = features[WEAR].to_numpy()
    return np.r_[wear[1:] < wear[:-1], False]


def decision_comparison(actual, flags, reference_alert, alerts):
    result = compared_detections(actual, flags, reference_alert, alerts)
    for counts in result["by_type"].values():
        counts["reference_detected"] = counts.pop("v2_detected")
    return result


def audit(raw_test, actual, wear, reference, scores, immediate, delayed):
    rows = []
    for index in np.flatnonzero(wear & ~reference):
        row = raw_test.iloc[index]
        neighbors = raw_test[WEAR].between(row[WEAR] - 5, row[WEAR] + 5)
        healthy_neighbors = (~actual) & neighbors.to_numpy() & raw_test["Type"].eq(row["Type"]).to_numpy()
        rows.append({"udi": int(row["UDI"]), "product_type": row["Type"], "wear_min": int(row[WEAR]),
                     "torque_nm": float(row["Torque [Nm]"]), "speed_rpm": int(row["Rotational speed [rpm]"]),
                     "reference_score": float(scores[index]), "healthy_same_type_within_5_min": int(healthy_neighbors.sum()),
                     "next_row_resets_wear": bool(index + 1 < len(raw_test) and raw_test.iloc[index + 1][WEAR] < row[WEAR]),
                     "rescued_immediately": bool(immediate[index]), "rescued_with_delay": bool(delayed[index])})
    lower = min(row["wear_min"] for row in rows)
    upper = max(row["wear_min"] for row in rows)
    healthy_in_range = ~actual & raw_test[WEAR].between(lower, upper).to_numpy()
    return {"missed_wear_range_min": [lower, upper],
            "healthy_in_that_range": int(healthy_in_range.sum()),
            "healthy_resets_in_that_range": int((healthy_in_range & wear_reset_after(raw_test)).sum()),
            "missed_rows": rows}


def compare(raw_path, splits, v2_dir, reference_dir, output, budget):
    train_x, train_y, train_hash = load_split(splits / "train.csv")
    valid_x, valid_y, valid_hash = load_split(splits / "validation.csv")
    reference = json.loads((reference_dir / "comparison.json").read_text(encoding="utf-8"))
    if (train_hash, valid_hash) != (reference["train_sha256"], reference["validation_sha256"]):
        raise ValueError("Découpage différent du modèle de référence.")
    model_path = reference_dir / "specialists.joblib"
    baseline_path = v2_dir / f"{VERSION}.joblib"
    for path, digest in ((model_path, reference["artifact_sha256"]), (baseline_path, reference["reference_sha256"])):
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Empreinte inattendue pour {path.name}.")
    saved = joblib.load(model_path)
    baseline = joblib.load(baseline_path)
    threshold = saved["configuration"]["threshold"]

    raw = pd.read_csv(raw_path)
    train_flags = aligned_labels(raw, 0, train_x, train_y)
    valid_flags = aligned_labels(raw, len(train_y), valid_x, valid_y)
    consistent = train_y.eq(train_flags.eq(1).any(axis=1))
    train_wear = train_flags["TWF"].eq(1)
    lo, hi = train_x.loc[train_wear, WEAR].min(), train_x.loc[train_wear, WEAR].max()
    history = history_features(pd.concat([train_x, valid_x], ignore_index=True))
    train_features = history.iloc[:len(train_x)]
    valid_features = history.iloc[len(train_x):]
    valid_scores, valid_physical = reference_scores(valid_x, baseline.predict_proba(valid_x)[:, 1], saved)
    valid_actual = valid_y.eq(1).to_numpy()
    wear = valid_actual & valid_flags["TWF"].eq(1).to_numpy()

    configurations = [
        ("wear_only", WEAR_COLUMNS, make_pipeline(StandardScaler(), LogisticRegression(C=0.3))),
        ("wear_history", RISK_COLUMNS, make_pipeline(StandardScaler(), LogisticRegression(C=0.3))),
        ("wear_history_forest", RISK_COLUMNS, RandomForestClassifier(
            n_estimators=240, min_samples_leaf=15, max_depth=5, random_state=42, n_jobs=-1)),
    ]
    selected = None
    delayed_rule = None
    best = None
    delayed_model = None
    rank = None
    delayed_rank = None
    valid_reset = wear_reset_after(valid_features)
    for name, columns, estimator in configurations:
        estimator.fit(train_features.loc[consistent, columns], train_wear[consistent])
        probabilities = estimator.predict_proba(valid_features[columns])[:, 1]
        eligible = valid_features[WEAR].between(lo, hi).to_numpy()
        for bonus in (0, 0.02, 0.05):
            risk = np.where(eligible, probabilities + bonus * valid_scores, -np.inf)
            rule, score = pick_rule(valid_scores, valid_physical, risk, valid_actual, wear,
                                    valid_scores >= threshold, threshold, budget)
            if score is not None and (rank is None or score > rank):
                selected = {**rule, "model": name, "reference_bonus": bonus}
                best = estimator, columns
                rank = score
            delayed, delayed_score = pick_rule(valid_scores, valid_physical,
                np.where(valid_reset, risk, -np.inf), valid_actual, wear, valid_scores >= threshold, threshold, budget)
            if delayed_score is not None and (delayed_rank is None or delayed_score > delayed_rank):
                delayed_rule = {**delayed, "model": name, "reference_bonus": bonus, "delay_observations": 1}
                delayed_model = estimator, columns
                delayed_rank = delayed_score
    print(f"Règle figée sur la validation : {selected}", flush=True)
    print(f"Règle avec décalage figée sur la validation : {delayed_rule}", flush=True)

    test_x, test_y, test_hash = load_split(splits / "test.csv")
    if test_hash != reference["test"]["sha256"]:
        raise ValueError("Le lot de test diffère du lot historique.")
    test_start = len(train_x) + len(valid_x)
    test_flags = aligned_labels(raw, test_start, test_x, test_y)
    test_features = history_features(pd.concat([train_x, valid_x, test_x], ignore_index=True)).iloc[test_start:]
    scores, physical = reference_scores(test_x, baseline.predict_proba(test_x)[:, 1], saved)
    reference_alert = scores >= threshold
    if selected:
        estimator, columns = best
        probabilities = estimator.predict_proba(test_features[columns])[:, 1]
        test_risk = np.where(test_features[WEAR].between(lo, hi).to_numpy(),
                             probabilities + selected["reference_bonus"] * scores, -np.inf)
        alerts = decisions(selected, scores, physical, test_risk)
    else:
        alerts = reference_alert
    delayed_alerts = reference_alert
    if delayed_rule:
        estimator, columns = delayed_model
        probabilities = estimator.predict_proba(test_features[columns])[:, 1]
        delayed_risk = np.where(test_features[WEAR].between(lo, hi).to_numpy() & wear_reset_after(test_features),
                                probabilities + delayed_rule["reference_bonus"] * scores, -np.inf)
        delayed_alerts = decisions(delayed_rule, scores, physical, delayed_risk)
    actual = test_y.eq(1).to_numpy()
    metrics = evaluate_scores(actual, alerts.astype(float), 0.5)
    metrics.pop("average_precision")  # The rescue rule emits decisions without a common ranking.
    delayed_metrics = evaluate_scores(actual, delayed_alerts.astype(float), 0.5)
    delayed_metrics.pop("average_precision")
    report = {
        "test_sha256": test_hash, "false_alert_budget": budget, "wear_eligibility_min": [float(lo), float(hi)],
        "rows": len(test_y), "selection": selected, "reference": evaluate_scores(actual, scores, threshold),
        "candidate": metrics, "respects_budget": metrics["confusion_matrix"][0][1] <= budget,
        "comparison": decision_comparison(actual, test_flags, reference_alert, alerts),
        "delayed_variant": {"selection": delayed_rule, "metrics": delayed_metrics,
                            "respects_budget": delayed_metrics["confusion_matrix"][0][1] <= budget,
                            "comparison": decision_comparison(actual, test_flags, reference_alert, delayed_alerts)},
        "audit": audit(raw.iloc[test_start:].reset_index(drop=True), actual,
                       actual & test_flags["TWF"].eq(1).to_numpy(), reference_alert, scores, alerts, delayed_alerts),
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "comparison.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if delayed_rule and delayed_rule["rescue_cutoff"] is not None and delayed_model[1] == WEAR_COLUMNS:
        path = output / "wear-delayed.joblib"
        joblib.dump({"reference": saved, "estimator": delayed_model[0], "rule": delayed_rule,
                     "wear_range": [float(lo), float(hi)]}, path)
        metadata = {"version": WEAR_VERSION, "v2_sha256": reference["reference_sha256"],
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "sklearn": sklearn.__version__}
        (output / "deployment.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=DATASETS / "raw" / "ai4i2020.csv")
    parser.add_argument("--splits", type=Path, default=processed / "ai4i_splits")
    parser.add_argument("--v2", type=Path, default=processed / VERSION)
    parser.add_argument("--reference", type=Path, default=processed / "ai4i-v2-physical-specialists")
    parser.add_argument("--output", type=Path, default=processed / "ai4i-wear-rescue")
    parser.add_argument("--budget", type=int, default=21)
    args = parser.parse_args()
    print(json.dumps(compare(args.raw, args.splits, args.v2, args.reference, args.output, args.budget), indent=2))
