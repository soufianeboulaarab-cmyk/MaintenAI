import argparse
import csv
import itertools
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from evaluation.evaluate_skab_flow_improvement import REFERENCE_SECONDS, load_scores
from evaluation.evaluate_skab_isolation_forest import MAX_GAP_SECONDS, alert_trace, fingerprint, write_json

AXES = ["Accelerometer1RMS", "Accelerometer2RMS"]
FLOW_THRESHOLD = 0.03
CALIBRATION_SESSIONS = {"other/1", "other/2", "other/4", "other/5"}
SUPPORT_CANDIDATES = (0.05, 0.075, 0.10)
PEAK_CANDIDATES = (0.15, 0.20, 0.30, 0.50)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def detector_input(root, row, model):
    data = load_scores(root, row, model)
    elapsed = data["seconds"] - data["seconds"][0]
    valid = (elapsed >= REFERENCE_SECONDS) & np.isfinite(data["scores"])
    flow = np.where(valid, np.nan_to_num(data["flow"], nan=-1), np.nan)
    vibration = pd.read_csv(root / row["source_path"], sep=";", usecols=AXES)
    reference = vibration.loc[(elapsed >= REFERENCE_SECONDS / 2) & (elapsed < REFERENCE_SECONDS)].median()
    if not np.isfinite(reference.to_numpy()).all() or (reference <= 0).any():
        raise ValueError(f"Référence vibratoire invalide pour {row['session_id']}.")
    joint_rise = (vibration.div(reference) - 1).min(axis=1).to_numpy()
    return {**data, "valid": valid, "flow_alert": alert_trace({**data, "scores": flow}, FLOW_THRESHOLD),
            "joint_rise": joint_rise}


def vibration_alert(data, support, peak):
    level = data["joint_rise"]
    valid = data["valid"]
    close = np.diff(data["seconds"]) <= MAX_GAP_SECONDS
    pairs = (
        valid[1:] & valid[:-1] & close
        & (np.minimum(level[:-1], level[1:]) >= support)
        & (np.maximum(level[:-1], level[1:]) >= peak)
    )
    return np.r_[False, pairs]


def native_events(data, anomaly_type):
    labels = data["labels"]
    starts = np.flatnonzero(labels & ~np.r_[False, labels[:-1]])
    ends = np.flatnonzero(labels & ~np.r_[labels[1:], False])
    return [(anomaly_type, int(data["seconds"][start]), int(data["seconds"][end]))
            for start, end in zip(starts, ends)]


def measure(data, alert, events):
    time, labels, valid = (data[key] for key in ("seconds", "labels", "valid"))
    gaps = np.diff(time)
    close = gaps <= MAX_GAP_SECONDS
    starts = alert & ~np.r_[False, alert[:-1] & close]
    healthy = ~labels
    normal_pairs = healthy[1:] & healthy[:-1] & valid[1:] & valid[:-1] & close
    before = time < int(time[np.flatnonzero(labels)[0]])
    prefix_pairs = normal_pairs & before[1:]
    outcomes = []
    for kind, start, end in events:
        hit = np.flatnonzero(starts & (time >= start) & (time <= end))
        outcomes.append({
            "type": kind, "detected": bool(hit.size), "start_unix": start, "end_unix": end,
            "delay_seconds": int(time[hit[0]] - start) if hit.size else None,
        })
    return {
        "session": data["id"],
        "events": outcomes,
        "pre_anomaly_false_episodes": int((starts & before).sum()),
        "all_normal_false_episodes": int((starts & healthy).sum()),
        "pre_anomaly_observed_seconds": int(gaps[prefix_pairs].sum()),
        "all_normal_observed_seconds": int(gaps[normal_pairs].sum()),
        "all_normal_alert_seconds": int(gaps[normal_pairs & alert[:-1]].sum()),
    }


def summarize(rows):
    events = [event for row in rows for event in row["events"]]
    groups = {}
    for event in events:
        group = groups.setdefault(event["type"], {"events": 0, "detected": 0})
        group["events"] += 1
        group["detected"] += event["detected"]
    totals = {
        key: sum(row[key] for row in rows)
        for key in ("pre_anomaly_false_episodes", "all_normal_false_episodes",
                    "pre_anomaly_observed_seconds", "all_normal_observed_seconds",
                    "all_normal_alert_seconds")
    }
    return {
        "events": len(events), "detected": sum(event["detected"] for event in events),
        "by_type": groups, **totals,
        "pre_anomaly_false_episodes_per_hour": (
            3600 * totals["pre_anomaly_false_episodes"] / totals["pre_anomaly_observed_seconds"]
        ),
        "all_normal_false_episodes_per_hour": (
            3600 * totals["all_normal_false_episodes"] / totals["all_normal_observed_seconds"]
        ),
    }


def load_model(base, flow):
    model_path = base / "isolation-forest.joblib"
    freeze = read_json(flow / "calibration.json")
    if (fingerprint(model_path) != freeze["model_sha256"] or freeze["chosen"]["flow_threshold"] != FLOW_THRESHOLD
            or freeze["chosen"]["forest_threshold"] is not None):
        raise ValueError("Le modèle de référence ou la règle de débit a changé.")
    return joblib.load(model_path)


def calibrate(args, rows, model):
    path = args.output / "calibration.json"
    if path.exists():
        raise FileExistsError("Le réglage vibratoire est déjà figé.")
    known = [detector_input(args.raw, row, model) for row in rows if row["session_id"] in CALIBRATION_SESSIONS]
    if {row["id"] for row in known} != CALIBRATION_SESSIONS:
        raise ValueError("Les sessions de calibration diffèrent du protocole.")
    events = {data["id"]: native_events(data, "Déséquilibre rotor" if data["id"] == "other/5" else "Hydraulique")
              for data in known}
    before = summarize([measure(data, data["flow_alert"], events[data["id"]]) for data in known])
    candidates = []
    for support, peak in itertools.product(SUPPORT_CANDIDATES, PEAK_CANDIDATES):
        results = []
        rotor = None
        for data in known:
            vibration = vibration_alert(data, support, peak)
            actual = measure(data, data["flow_alert"] | vibration, events[data["id"]])
            results.append(actual)
            if data["id"] == "other/5":
                rotor = measure(data, vibration, events[data["id"]])["events"][0]["detected"]
        candidates.append({"support": support, "peak": peak, "rotor_detected_by_vibration": rotor,
                           **summarize(results)})
    choice = min(
        (row for row in candidates if row["rotor_detected_by_vibration"]),
        key=lambda row: (row["all_normal_false_episodes"], row["pre_anomaly_false_episodes"],
                         row["all_normal_alert_seconds"], -row["peak"], row["support"]),
    )
    write_json(path, {
        "manifest_sha256": fingerprint(args.manifest),
        "flow_calibration_sha256": fingerprint(args.flow / "calibration.json"),
        "calibration_sessions": sorted(CALIBRATION_SESSIONS),
        "flow_only": before, "chosen": choice, "candidates": candidates,
    })
    print(json.dumps(choice, ensure_ascii=False))


def test(args, rows, model):
    freeze_path = args.output / "calibration.json"
    freeze = read_json(freeze_path)
    if (freeze["manifest_sha256"] != fingerprint(args.manifest)
            or freeze["flow_calibration_sha256"] != fingerprint(args.flow / "calibration.json")):
        raise ValueError("Le manifeste ou la règle de débit a changé après le gel.")
    cut = freeze["chosen"]
    selected = read_json(args.new / "selection.json")["sessions"]
    if {row["session_id"] for row in selected} & CALIBRATION_SESSIONS:
        raise ValueError("Recouvrement entre calibration et test.")
    teaser_report = read_json(args.teaser / "test_evaluation.json")
    teaser_data = args.teaser / "skab-teaser-aligned.csv"
    count = int(pd.read_csv(teaser_data, sep=";", usecols=["anomaly"])["anomaly"].sum())
    teaser_row = {"session_id": "teaser/2019-07-08", "source_path": teaser_data.name,
                  "sha256": fingerprint(teaser_data), "anomaly_observations": count}
    teaser_events = [(event["type"], pd.Timestamp(event["start"]).value // 10**9,
                      pd.Timestamp(event["end"]).value // 10**9)
                     for event in teaser_report["flow"]["episodes"]]

    native = [detector_input(args.raw, row, model) for row in selected]
    earlier = [detector_input(args.raw, row, model) for row in rows if row["partition"] == "test_reserve"]
    teaser = detector_input(args.teaser, teaser_row, model)
    by_type = {row["session_id"]: row["anomaly_type"] for row in selected}
    groups = {
        "new_sessions": [(data, native_events(data, "Déséquilibre rotor"
                          if by_type[data["id"]].startswith("Déséquilibre rotor") else by_type[data["id"]]))
                         for data in native],
        "teaser": [(teaser, teaser_events)],
        "earlier_valve_test": [(data, native_events(data, data["family"])) for data in earlier],
    }
    report = {"calibration_sha256": fingerprint(freeze_path), "flow_threshold": FLOW_THRESHOLD,
              "vibration_thresholds": {"support": cut["support"], "peak": cut["peak"]}, "groups": {}}
    for name, entries in groups.items():
        flow_rows, combined_rows = [], []
        for data, events in entries:
            flow_rows.append(measure(data, data["flow_alert"], events))
            combined = data["flow_alert"] | vibration_alert(data, cut["support"], cut["peak"])
            combined_rows.append(measure(data, combined, events))
        report["groups"][name] = {
            "flow": summarize(flow_rows), "combined": summarize(combined_rows),
            "flow_sessions": flow_rows, "combined_sessions": combined_rows,
        }
    write_json(args.output / "test_evaluation.json", report)
    print(json.dumps({key: {k: v for k, v in group.items() if not k.endswith("_sessions")}
                      for key, group in report["groups"].items()}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Évaluer débit et vibrations sur les sessions SKAB déjà comparées.")
    parser.add_argument("stage", choices=("calibrate", "test"))
    for name in ("raw", "manifest", "baseline", "flow", "new", "teaser", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with args.manifest.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    model = load_model(args.baseline, args.flow)
    (calibrate if args.stage == "calibrate" else test)(args, rows, model)


if __name__ == "__main__":
    main()
