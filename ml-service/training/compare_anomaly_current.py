import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LinearRegression

from evaluation.confirm_anomaly_alerts import FALSE_ALARMS, QUANTILES, confirm
from training.compare_anomaly_reference import CANDIDATE_VERSION, REFERENCE_FEATURES, REFERENCE_POINTS
from training.train_anomaly import DATASETS, DEFAULT_OUTPUT, evaluate, load_windows

VERSION = "maintenai-current-residual-v3"
SPEED = "rotationalSpeedRpm_reference_offset"
CURRENT = "currentA_reference_offset"
RESIDUAL = "currentA_expected_residual"
FEATURES = [*REFERENCE_FEATURES, RESIDUAL]


def add_residual(windows, expected_current):
    return windows.assign(**{
        RESIDUAL: windows[CURRENT] - expected_current.predict(windows[[SPEED]])
    })


def confirmed_sweep(windows, scores):
    normal = scores[windows["isAnomaly"].eq(0)]
    results = []
    for quantile in QUANTILES:
        threshold = float(np.quantile(normal, quantile, method="higher"))
        results.append({
            "quantile": quantile,
            "threshold": threshold,
            "metrics": evaluate(windows, scores, threshold, confirmed=confirm(windows, scores, threshold)),
        })
    return results


def best_within_budget(rows, budget):
    feasible = [row for row in rows if row["metrics"][FALSE_ALARMS] <= budget]
    return max(feasible, key=lambda row: (
        row["metrics"]["by_scenario"]["current"]["detected"],
        row["metrics"]["detected"],
        -row["metrics"][FALSE_ALARMS],
    ), default=None)


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Évaluer l’écart entre courant mesuré et courant attendu.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--reference-dir", type=Path, default=processed / CANDIDATE_VERSION)
    parser.add_argument("--output-dir", type=Path, default=processed / VERSION)
    args = parser.parse_args()

    train, train_hash = load_windows(args.data_dir / "train.csv", REFERENCE_POINTS)
    validation, validation_hash = load_windows(args.data_dir / "validation.csv", REFERENCE_POINTS)
    if (train["isAnomaly"].any() or set(validation["isAnomaly"]) != {0, 1}
            or set(train["sessionId"]) & set(validation["sessionId"])
            or not validation.loc[validation["isAnomaly"].eq(1), "scenario"].eq("current").any()):
        parser.error("Il faut des sessions normales de train et des scénarios de courant distincts en validation.")

    source = json.loads((args.reference_dir / "validation_comparison.json").read_text(encoding="utf-8"))
    comparison = json.loads((args.reference_dir / "alert_confirmation_validation.json").read_text(encoding="utf-8"))
    if (source["train_sha256"] != train_hash or source["validation_sha256"] != validation_hash
            or comparison["validation_sha256"] != validation_hash):
        parser.error("Les lots ne correspondent pas aux références des essais précédents.")

    expected_current = LinearRegression(fit_intercept=False)
    expected_current.fit(train[[SPEED]], train[CURRENT])
    train = add_residual(train, expected_current)
    validation = add_residual(validation, expected_current)

    forest = IsolationForest(n_estimators=200, max_samples=256, random_state=42)
    forest.fit(train[FEATURES])
    scores_by_method = {
        "current_residual": validation[RESIDUAL].to_numpy(),
        "forest_with_current_residual": -forest.score_samples(validation[FEATURES]),
    }
    budget = comparison["false_alarm_budget_per_hour"]
    sweeps = {name: confirmed_sweep(validation, scores) for name, scores in scores_by_method.items()}
    best = {name: best_within_budget(rows, budget) for name, rows in sweeps.items()}
    report = {
        "experiment": VERSION,
        "scikit_learn_version": sklearn.__version__,
        "train_sha256": train_hash,
        "validation_sha256": validation_hash,
        "reference_observations": REFERENCE_POINTS,
        "current_slope_a_per_rpm": float(expected_current.coef_[0]),
        "features": FEATURES,
        "false_alarm_budget_per_hour": budget,
        "confirmation_rule": comparison["rule"],
        "previous_selection": comparison["selected_configuration"],
        "selection_rule": "maximize current events, then total events, then minimize false alerts within budget",
        "best_within_budget": best,
        "sweeps": sweeps,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({"expected_current": expected_current, "forest": forest}, args.output_dir / "models.joblib")
    (args.output_dir / "current_residual_validation.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    for name, result in best.items():
        if result is None:
            print(f"{name}: aucun réglage dans le budget de fausses alertes")
            continue
        metrics = result["metrics"]
        print(f"{name}: courant={metrics['by_scenario']['current']['detected']}, "
              f"total={metrics['detected']}/{metrics['events']}, "
              f"fausses alertes/h={metrics[FALSE_ALARMS]:.2f}")


if __name__ == "__main__":
    main()
