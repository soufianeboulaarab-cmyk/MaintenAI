import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score, confusion_matrix, f1_score, precision_score, recall_score

from preprocessing.generate_anomaly_data import CADENCE_SECONDS, CHANNELS, DATASETS, DEFAULT_OUTPUT

VERSION = "maintenai-isolation-forest-v1"
WINDOW = 12
NORMAL_SCORE_QUANTILE = 0.99
FEATURES = [
    f"{channel}_{statistic}"
    for channel in CHANNELS
    for statistic in ("mean", "std", "delta")
]


def load_windows(path: Path, reference_points: int = 0):
    content = path.read_bytes()
    data = pd.read_csv(BytesIO(content), parse_dates=["measuredAt"])
    windows = []
    for _, session in data.groupby("sessionId", sort=False):
        values = session[CHANNELS]
        first_window = reference_points + WINDOW - 1
        if (
            len(session) <= first_window
            or not np.isfinite(values.to_numpy()).all()
            or not session["isAnomaly"].isin([0, 1]).all()
            or not session["measuredAt"].diff().iloc[1:].eq(pd.Timedelta(seconds=CADENCE_SECONDS)).all()
        ):
            raise ValueError(f"Session invalide dans {path.name}.")
        rolling = values.rolling(WINDOW)
        derived = pd.DataFrame({
            f"{channel}_{statistic}": statistics[channel]
            for statistic, statistics in (
                ("mean", rolling.mean()), ("std", rolling.std(ddof=0)), ("delta", values.diff(WINDOW - 1))
            )
            for channel in CHANNELS
        })
        if reference_points:
            if session["isAnomaly"].iloc[:reference_points].any():
                raise ValueError(f"La période de référence contient une anomalie dans {path.name}.")
            reference = values.iloc[:reference_points].median()
            for channel in CHANNELS:
                derived[f"{channel}_reference_offset"] = derived[f"{channel}_mean"] - reference[channel]
        meta = session[["sessionId", "scenario", "isAnomaly", "measuredAt"]]
        windows.append(meta.join(derived).iloc[first_window:])
    return pd.concat(windows, ignore_index=True), hashlib.sha256(content).hexdigest()


def summarize_events(windows, predictions):
    annotated = windows.assign(predicted=predictions)
    false_alarm_events = 0
    normal_points = 0
    by_scenario = {}
    for _, session in annotated.groupby("sessionId", sort=False):
        actual = session["isAnomaly"].astype(bool)
        normal_points += int((~actual).sum())
        false_alarm = session["predicted"] & ~actual
        false_alarm_events += int((false_alarm & ~false_alarm.shift(fill_value=False)).sum())
        event_id = (actual & ~actual.shift(fill_value=False)).cumsum()
        for _, event in session[actual].groupby(event_id[actual]):
            record = by_scenario.setdefault(event["scenario"].iloc[0], {"events": 0, "delays": []})
            record["events"] += 1
            detected = event[event["predicted"]]
            if not detected.empty:
                delay = detected["measuredAt"].iloc[0] - event["measuredAt"].iloc[0]
                record["delays"].append(delay.total_seconds())

    delays = [delay for record in by_scenario.values() for delay in record["delays"]]
    events = sum(record["events"] for record in by_scenario.values())
    normal_hours = normal_points * CADENCE_SECONDS / 3600
    return {
        "events": events,
        "detected": len(delays),
        "event_recall": len(delays) / events if events else None,
        "median_detection_delay_seconds": float(np.median(delays)) if delays else None,
        "false_alarm_events": false_alarm_events,
        "normal_hours": normal_hours,
        "false_alarm_events_per_normal_hour": false_alarm_events / normal_hours,
        "by_scenario": {
            name: {
                "events": record["events"],
                "detected": len(record["delays"]),
                "median_detection_delay_seconds": float(np.median(record["delays"])) if record["delays"] else None,
            }
            for name, record in by_scenario.items()
        },
    }


def evaluate(windows, scores, threshold, *, confirmed=None):
    actual = windows["isAnomaly"]
    predicted = scores > threshold if confirmed is None else confirmed
    return {
        "sessions": int(windows["sessionId"].nunique()),
        "windows": len(windows),
        "anomaly_windows": int(actual.sum()),
        "precision": precision_score(actual, predicted, zero_division=0),
        "recall": recall_score(actual, predicted, zero_division=0),
        "f1": f1_score(actual, predicted, zero_division=0),
        "average_precision": average_precision_score(actual, scores),
        "confusion_matrix": confusion_matrix(actual, predicted, labels=[0, 1]).tolist(),
        **summarize_events(windows, predicted),
    }


def main():
    parser = argparse.ArgumentParser(description="Entraîner et évaluer Isolation Forest pour MaintenAI.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--output-dir", type=Path, default=DATASETS / "processed" / VERSION)
    args = parser.parse_args()

    train, train_hash = load_windows(args.data_dir / "train.csv")
    validation, validation_hash = load_windows(args.data_dir / "validation.csv")
    if train["isAnomaly"].any() or set(validation["isAnomaly"]) != {0, 1}:
        parser.error("L’entraînement exige des données normales, la validation exige les deux classes.")
    train_sessions = set(train["sessionId"])
    validation_sessions = set(validation["sessionId"])
    if train_sessions & validation_sessions:
        parser.error("Une session est partagée entre entraînement et validation.")

    model = IsolationForest(n_estimators=200, max_samples=256, random_state=42)
    model.fit(train[FEATURES])
    validation_scores = -model.score_samples(validation[FEATURES])
    threshold = float(np.quantile(
        validation_scores[validation["isAnomaly"].eq(0)], NORMAL_SCORE_QUANTILE, method="higher"
    ))
    validation_metrics = evaluate(validation, validation_scores, threshold)

    test, test_hash = load_windows(args.data_dir / "test.csv")
    if set(test["isAnomaly"]) != {0, 1} or set(test["sessionId"]) & (train_sessions | validation_sessions):
        parser.error("Le test doit contenir les deux classes et des sessions distinctes.")
    test_scores = -model.score_samples(test[FEATURES])
    report = {
        "model_version": VERSION,
        "scikit_learn_version": sklearn.__version__,
        "features": FEATURES,
        "window_observations": WINDOW,
        "cadence_seconds": CADENCE_SECONDS,
        "score": "negative_score_samples",
        "threshold": threshold,
        "threshold_rule": "score > 99th percentile of normal validation windows",
        "train": {"sessions": len(train_sessions), "windows": len(train), "sha256": train_hash},
        "validation": {"sha256": validation_hash, **validation_metrics},
        "test": {"sha256": test_hash, **evaluate(test, test_scores, threshold)},
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, args.output_dir / "isolation_forest.joblib")
    (args.output_dir / "metrics.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
