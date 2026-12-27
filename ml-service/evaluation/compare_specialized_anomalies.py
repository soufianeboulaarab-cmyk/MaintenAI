import argparse
from itertools import product
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LinearRegression

from evaluation.confirm_anomaly_alerts import FALSE_ALARMS, QUANTILES, confirm
from training.compare_anomaly_current import (
    FEATURES, RESIDUAL, SPEED, VERSION as CURRENT_VERSION, add_residual,
)
from training.compare_anomaly_reference import REFERENCE_POINTS
from training.train_anomaly import CADENCE_SECONDS, DATASETS, DEFAULT_OUTPUT, WINDOW, load_windows, summarize_events

VERSION = "maintenai-specialized-anomalies-v4"
TEMPERATURE = "temperatureC_reference_offset"
VIBRATION = "vibrationMmS_reference_offset"
SCENARIOS = ("current", "vibration", "overheating")
MAX_FALSE_ALERTS = 2.63
JOINT_QUANTILES = (*QUANTILES, 0.9975, 0.999, 0.9995, 1.0)


def common_windows(windows):
    windows = windows.copy()
    # Combine two consecutive non-overlapping 12-observation means.
    for name in (TEMPERATURE, SPEED):
        previous = windows.groupby("sessionId", sort=False)[name].shift(WINDOW)
        windows[f"{name}_long"] = (windows[name] + previous) / 2
        if name == TEMPERATURE:
            windows["warming"] = windows[name] - previous
    return windows.dropna(subset=["warming"]).reset_index(drop=True)


def fit_signal(train, speed, level, change):
    regression = LinearRegression(fit_intercept=False).fit(train[[speed]], train[level])
    residual = train[level].to_numpy() - regression.predict(train[[speed]])
    scale = np.column_stack((residual, train[change]))
    center = np.median(scale, axis=0)
    spread = np.quantile(scale, 0.75, axis=0) - np.quantile(scale, 0.25, axis=0)
    if np.any(spread <= 0):
        raise ValueError("Variabilité normale insuffisante pour calibrer un capteur.")
    return regression, center, spread


def signal_score(windows, speed, level, change, fitted):
    regression, center, spread = fitted
    residual = windows[level].to_numpy() - regression.predict(windows[[speed]])
    values = np.column_stack((residual, windows[change]))
    return ((values - center) / spread).max(axis=1)


def false_alarm_count(windows, mask):
    active = mask & windows["isAnomaly"].eq(0).to_numpy()
    continues = np.r_[False, active[:-1]] & windows["sessionId"].eq(windows["sessionId"].shift()).to_numpy()
    return int(np.count_nonzero(active & ~continues))


def event_masks(windows):
    events = []
    for _, session in windows.groupby("sessionId", sort=False):
        actual = session["isAnomaly"].astype(bool)
        event_ids = (actual & ~actual.shift(fill_value=False)).cumsum()
        for _, event in session[actual].groupby(event_ids[actual]):
            events.append((event["scenario"].iloc[0], event.index.to_numpy()))
    return events


def search(windows, scores, budget):
    normal = windows["isAnomaly"].eq(0).to_numpy()
    normal_hours = normal.sum() * CADENCE_SECONDS / 3600
    events = event_masks(windows)
    options = []
    for scenario in SCENARIOS:
        levels = []
        for quantile in JOINT_QUANTILES:
            threshold = float(np.quantile(scores[scenario][normal], quantile, method="higher"))
            mask = confirm(windows, scores[scenario], threshold).to_numpy()
            false_count = false_alarm_count(windows, mask)
            if false_count / normal_hours <= budget:
                levels.append((quantile, threshold, mask, false_count))
        options.append(levels)

    best_key = None
    best = None
    feasible = 0
    for combination in product(*options):
        false_count = sum(option[3] for option in combination)
        if false_count / normal_hours > budget:
            continue
        feasible += 1
        masks = {scenario: option[2] for scenario, option in zip(SCENARIOS, combination)}
        combined = np.logical_or.reduce(list(masks.values()))
        delays = [
            int((detected[0] - indexes[0]) * CADENCE_SECONDS)
            for _, indexes in events
            if (detected := indexes[combined[indexes]]).size
        ]
        typed = sum(bool(masks[scenario][indexes].any()) for scenario, indexes in events)
        delay = float(np.median(delays)) if delays else float("inf")
        key = (len(delays), -false_count, typed, -delay)
        if best_key is None or key > best_key:
            best_key, best = key, (combination, masks, combined, false_count)
    if best is None:
        return None, feasible
    combination, masks, combined, false_count = best
    summary = summarize_events(windows, combined)
    summary["false_alarm_events"] = false_count
    summary[FALSE_ALARMS] = false_count / normal_hours
    summary["correctly_typed_events"] = sum(bool(masks[name][rows].any()) for name, rows in events)
    summary["by_detector"] = {
        scenario: {
            "quantile": option[0],
            "threshold": option[1],
            "false_alarm_events": option[3],
            "correctly_typed_events": sum(
                bool(masks[name][rows].any()) for name, rows in events if name == scenario
            ),
        }
        for scenario, option in zip(SCENARIOS, combination)
    }
    return summary, feasible


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Évaluer ensemble les trois détecteurs spécialisés.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--current-dir", type=Path, default=processed / CURRENT_VERSION)
    parser.add_argument("--output-dir", type=Path, default=processed / VERSION)
    args = parser.parse_args()

    train, train_hash = load_windows(args.data_dir / "train.csv", REFERENCE_POINTS)
    validation, validation_hash = load_windows(args.data_dir / "validation.csv", REFERENCE_POINTS)
    previous = json.loads((args.current_dir / "current_residual_validation.json").read_text(encoding="utf-8"))
    if (previous["train_sha256"], previous["validation_sha256"]) != (train_hash, validation_hash):
        parser.error("Les lots ne correspondent pas à l’essai précédent.")
    if train["isAnomaly"].any() or set(train["sessionId"]) & set(validation["sessionId"]):
        parser.error("L’entraînement exige des sessions normales distinctes de la validation.")
    train, validation = common_windows(train), common_windows(validation)
    if set(validation.loc[validation["isAnomaly"].eq(1), "scenario"]) != set(SCENARIOS):
        parser.error("Les trois scénarios anormaux doivent être observables après la période de référence.")

    models = joblib.load(args.current_dir / "models.joblib")
    validation = add_residual(validation, models["expected_current"])
    profiles = {
        "vibration": (SPEED, VIBRATION, "vibrationMmS_delta"),
        "overheating": (f"{SPEED}_long", f"{TEMPERATURE}_long", "warming"),
    }
    fitted = {name: fit_signal(train, *profile) for name, profile in profiles.items()}
    scores = {"current": validation[RESIDUAL].to_numpy()}
    scores.update({name: signal_score(validation, *profile, fitted[name]) for name, profile in profiles.items()})

    reference_settings = previous["best_within_budget"]["forest_with_current_residual"]
    reference_scores = -models["forest"].score_samples(validation[FEATURES])
    reference = summarize_events(validation, confirm(validation, reference_scores, reference_settings["threshold"]))
    budget = min(MAX_FALSE_ALERTS, reference[FALSE_ALARMS])
    selected, feasible = search(validation, scores, budget)
    report = {
        "experiment": VERSION,
        "train_sha256": train_hash,
        "validation_sha256": validation_hash,
        "validation_windows": len(validation),
        "temperature_window_observations": 2 * WINDOW,
        "confirmation": "two of the last three windows per detector and session",
        "false_alarm_counting": "sum of false alert episodes by detector",
        "threshold_quantiles": JOINT_QUANTILES,
        "false_alarm_budget_per_hour": budget,
        "feasible_configurations": feasible,
        "reference_forest": reference,
        "selected_combined": selected,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({"expected_current": models["expected_current"], "signal_models": fitted, "profiles": profiles},
                args.output_dir / "detectors.joblib")
    (args.output_dir / "specialized_validation.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
