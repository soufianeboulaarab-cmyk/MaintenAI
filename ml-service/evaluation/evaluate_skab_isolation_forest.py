import argparse
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest

SIGNALS = [
    "Accelerometer1RMS", "Accelerometer2RMS", "Current", "Pressure",
    "Temperature", "Thermocouple", "Voltage", "Volume Flow RateRMS",
]
WINDOW = 10
CONFIRMATION = 2
MAX_GAP_SECONDS = 2
QUANTILES = (0.90, 0.95, 0.975, 0.99, 0.995, 0.999)
FOREST_PARAMETERS = {"n_estimators": 200, "max_samples": "auto", "random_state": 42}


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_manifest(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    expected = {
        "entrainement": {"anomaly-free/anomaly-free"},
        "calibration": {"other/1", "other/2", "other/4"},
        "test_reserve": {f"valve{valve}/{run}" for valve, total in ((1, 16), (2, 4))
                         for run in range(total)},
    }
    if len(rows) != len({row["session_id"] for row in rows}):
        raise ValueError("Identifiants de session en double.")
    groups = {group: [row for row in rows if row["partition"] == group] for group in expected}
    if any({row["session_id"] for row in groups[group]} != ids for group, ids in expected.items()):
        raise ValueError("Les partitions diffèrent du protocole SKAB figé.")
    return groups


def load_session(root, row):
    path = root / row["source_path"]
    if fingerprint(path) != row["sha256"]:
        raise ValueError(f"Empreinte inattendue pour {row['session_id']}.")
    frame = pd.read_csv(path, sep=";")
    seconds = pd.to_datetime(frame["datetime"]).to_numpy(dtype="datetime64[s]").astype("int64")
    diffs = np.diff(seconds, prepend=seconds[0])
    if np.any(diffs[1:] <= 0):
        raise ValueError(f"Horodatages non croissants pour {row['session_id']}.")
    values = frame[SIGNALS]
    if not np.isfinite(values.to_numpy()).all():
        raise ValueError(f"Valeurs invalides pour {row['session_id']}.")
    groups = (diffs > MAX_GAP_SECONDS).cumsum()
    features = []
    for _, block in values.groupby(groups, sort=False):
        roll = block.rolling(WINDOW)
        features.append(pd.concat([
            block.add_suffix("_level"),
            roll.mean().add_suffix("_mean"),
            roll.std(ddof=0).add_suffix("_std"),
            block.diff(WINDOW - 1).add_suffix("_delta"),
        ], axis=1))
    labels = frame["anomaly"].to_numpy(dtype=float) if "anomaly" in frame else np.zeros(len(frame))
    if not np.isin(labels, [0, 1]).all() or int(labels.sum()) != int(row["anomaly_observations"]):
        raise ValueError(f"Annotations incompatibles pour {row['session_id']}.")
    valid = pd.concat(features).dropna()
    return {"id": row["session_id"], "family": row["session_id"].split("/")[0],
            "features": valid, "seconds": seconds, "labels": labels.astype(bool)}


def score_session(model, session):
    scores = np.full(len(session["seconds"]), np.nan)
    features = session.pop("features")
    scores[features.index] = -model.score_samples(features)
    return {**session, "scores": scores}


def alert_trace(session, threshold):
    scores = session["scores"]
    seconds = session["seconds"]
    alert = np.zeros(len(scores), dtype=bool)
    run = 0
    for i, score in enumerate(scores):
        if i and seconds[i] - seconds[i - 1] > MAX_GAP_SECONDS:
            run = 0
        run = run + 1 if score >= threshold else 0
        alert[i] = run >= CONFIRMATION
    return alert


def metrics(session, threshold):
    seconds, labels, scores = (session[name] for name in ("seconds", "labels", "scores"))
    alert = alert_trace(session, threshold)
    gaps = np.diff(seconds)
    close = gaps <= MAX_GAP_SECONDS
    starts = alert & ~np.r_[False, alert[:-1] & close]
    first_anomaly = np.flatnonzero(labels)[0]
    prefix = np.arange(len(labels)) < first_anomaly
    first_detection = np.flatnonzero(starts & labels)
    valid_pair = np.isfinite(scores[:-1]) & np.isfinite(scores[1:])
    healthy_pair = ~labels[:-1] & ~labels[1:] & valid_pair & close
    prefix_pair = healthy_pair & prefix[1:]
    return {
        "session": session["id"],
        "family": session["family"],
        "detected": bool(len(first_detection)),
        "anomaly_overlapped_by_alert": bool((alert & labels).any()),
        "first_detection_seconds_after_anomaly": (
            int(seconds[first_detection[0]] - seconds[first_anomaly]) if len(first_detection) else None
        ),
        "pre_anomaly_false_episodes": int((starts & prefix).sum()),
        "all_normal_false_episodes": int((starts & ~labels).sum()),
        "pre_anomaly_observed_seconds": int(gaps[prefix_pair].sum()),
        "all_normal_observed_seconds": int(gaps[healthy_pair].sum()),
        "pre_anomaly_alert_seconds": int(gaps[prefix_pair & alert[:-1]].sum()),
        "all_normal_alert_seconds": int(gaps[healthy_pair & alert[:-1]].sum()),
    }


def summarize(rows):
    totals = {
        key: sum(row[key] for row in rows)
        for key in ("pre_anomaly_false_episodes", "all_normal_false_episodes",
                    "pre_anomaly_observed_seconds", "all_normal_observed_seconds",
                    "pre_anomaly_alert_seconds", "all_normal_alert_seconds")
    }
    delays = [row["first_detection_seconds_after_anomaly"] for row in rows if row["detected"]]
    return {
        "sessions": len(rows),
        "detected": sum(row["detected"] for row in rows),
        "anomaly_overlapped_by_alert": sum(row["anomaly_overlapped_by_alert"] for row in rows),
        "sessions_with_pre_anomaly_false_alert": sum(row["pre_anomaly_false_episodes"] > 0 for row in rows),
        "median_detection_delay_seconds": float(np.median(delays)) if delays else None,
        **totals,
        "pre_anomaly_false_episodes_per_hour": (
            3600 * totals["pre_anomaly_false_episodes"] / totals["pre_anomaly_observed_seconds"]
        ),
        "all_normal_false_episodes_per_hour": (
            3600 * totals["all_normal_false_episodes"] / totals["all_normal_observed_seconds"]
        ),
    }


def calibrate(root, manifest, groups, output):
    model_path = output / "isolation-forest.joblib"
    output.mkdir(parents=True, exist_ok=True)
    if model_path.exists():
        raise FileExistsError("Le modèle de cette expérience est déjà figé.")
    training = load_session(root, groups["entrainement"][0])["features"]
    model = IsolationForest(**FOREST_PARAMETERS).fit(training)
    calibration = [score_session(model, load_session(root, row)) for row in groups["calibration"]]
    healthy = np.concatenate([session["scores"][:np.flatnonzero(session["labels"])[0]]
                              for session in calibration])
    healthy = healthy[np.isfinite(healthy)]
    candidates = []
    for q in QUANTILES:
        cutoff = float(np.quantile(healthy, q, method="higher"))
        rows = [metrics(session, cutoff) for session in calibration]
        candidates.append({"quantile": q, "threshold": cutoff, **summarize(rows)})
    choice = min(candidates, key=lambda row: (
        -row["detected"], row["pre_anomaly_false_episodes"],
        row["pre_anomaly_alert_seconds"], -row["threshold"],
    ))
    joblib.dump(model, model_path)
    frozen = {
        "model_sha256": fingerprint(model_path),
        "manifest_sha256": fingerprint(manifest),
        "sklearn_version": sklearn.__version__,
        "training_windows": len(training),
        "training_sessions": [row["session_id"] for row in groups["entrainement"]],
        "calibration_sessions": [row["session_id"] for row in groups["calibration"]],
        "forest_parameters": FOREST_PARAMETERS,
        "window_observations": WINDOW,
        "confirmation_observations": CONFIRMATION,
        "max_gap_seconds": MAX_GAP_SECONDS,
        "features": training.columns.tolist(),
        "healthy_calibration_scores": len(healthy),
        "selection": "Most detected calibration sessions, then fewest false episodes and alert seconds",
        "chosen": choice, "candidates": candidates,
    }
    write_json(output / "calibration.json", frozen)
    print(json.dumps(choice, ensure_ascii=False))


def test(root, manifest, groups, output):
    model_path = output / "isolation-forest.joblib"
    freeze_path = output / "calibration.json"
    frozen = json.loads(freeze_path.read_text(encoding="utf-8"))
    if frozen["manifest_sha256"] != fingerprint(manifest) or frozen["model_sha256"] != fingerprint(model_path):
        raise ValueError("Le manifeste ou le modèle a changé après calibration.")
    model = joblib.load(model_path)
    cutoff = frozen["chosen"]["threshold"]
    rows = [metrics(score_session(model, load_session(root, row)), cutoff) for row in groups["test_reserve"]]
    split = defaultdict(list)
    for row in rows:
        split[row["family"]].append(row)
    report = {
        "calibration_sha256": fingerprint(freeze_path),
        "threshold": cutoff,
        "overall": summarize(rows),
        "by_family": {family: summarize(records) for family, records in split.items()},
        "sessions": rows,
    }
    write_json(output / "test_evaluation.json", report)
    print(json.dumps({key: value for key, value in report.items() if key != "sessions"}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Calibrer et tester Isolation Forest sur SKAB.")
    parser.add_argument("stage", choices=("calibrate", "test"))
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    groups = read_manifest(args.manifest)
    run = calibrate if args.stage == "calibrate" else test
    run(args.data_root, args.manifest, groups, args.output_dir)


if __name__ == "__main__":
    main()
