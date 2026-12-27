import argparse
import json
from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from evaluation.evaluate_skab_isolation_forest import (
    MAX_GAP_SECONDS, fingerprint, load_session, metrics, read_manifest,
    score_session, summarize, write_json,
)

FLOW = "Volume Flow RateRMS"
REFERENCE_SECONDS = 60
MIN_REFERENCE_POINTS = 30
FLOW_WINDOW = 10
FALSE_ALERT_BUDGET = 7.33
FLOW_GRID = (0.005, 0.01, 0.015, 0.02, 0.025, 0.03, 0.04, 0.05, 0.075, 0.1, None)
FOREST_GRID = (0.635, 0.64, 0.645, 0.65, 0.66, 0.68, 0.7, None)


def load_scores(root, row, forest):
    session = score_session(forest, load_session(root, row))
    raw = pd.read_csv(root / row["source_path"], sep=";", usecols=[FLOW])[FLOW]
    time = session["seconds"] - session["seconds"][0]
    reference = (time >= REFERENCE_SECONDS / 2) & (time < REFERENCE_SECONDS)
    if reference.sum() < MIN_REFERENCE_POINTS / 2:
        raise ValueError(f"Référence de débit insuffisante pour {session['id']}.")
    level = float(raw.iloc[reference].median())
    if level <= 0:
        raise ValueError(f"Référence de débit non positive pour {session['id']}.")
    groups = (np.diff(time, prepend=time[0]) > MAX_GAP_SECONDS).cumsum()
    smooth = raw.groupby(groups, sort=False).transform(lambda block: block.rolling(FLOW_WINDOW).median())
    flow = np.abs(smooth.to_numpy() / level - 1)
    flow[time < REFERENCE_SECONDS] = np.nan
    return {**session, "flow": flow, "flow_reference": level}


def candidate(session, forest_cut, flow_cut):
    original = session["scores"]
    # Enable the flow branch only when the reference and the causal median exist.
    forest_margin = original - forest_cut if forest_cut is not None else np.full_like(original, -np.inf)
    flow_margin = session["flow"] - flow_cut if flow_cut is not None else np.full_like(original, -np.inf)
    combined = np.fmax(forest_margin, flow_margin)
    # Keep the same evaluable timestamps as the reference detector.
    combined[np.isneginf(combined)] = -1.0
    combined[~np.isfinite(original)] = np.nan
    return metrics({**session, "scores": combined}, 0.0)


def calibrate(root, manifest, partitions, baseline, output):
    frozen_path = output / "calibration.json"
    output.mkdir(parents=True, exist_ok=True)
    if frozen_path.exists():
        raise FileExistsError("Cette amélioration est déjà réglée.")
    baseline_config = json.loads((baseline / "calibration.json").read_text(encoding="utf-8"))
    model_path = baseline / "isolation-forest.joblib"
    if baseline_config["model_sha256"] != fingerprint(model_path):
        raise ValueError("Empreinte inattendue du modèle de référence.")
    if baseline_config["manifest_sha256"] != fingerprint(manifest):
        raise ValueError("Manifeste différent de celui du modèle initial.")
    forest = joblib.load(model_path)
    calibration = [load_scores(root, row, forest) for row in partitions["calibration"]]
    base = baseline_config["chosen"]["threshold"]
    candidates = []
    for forest_cut in (base, *FOREST_GRID):
        for flow_cut in FLOW_GRID:
            if forest_cut is None and flow_cut is None:
                continue
            outcomes = [candidate(session, forest_cut, flow_cut) for session in calibration]
            candidates.append({"forest_threshold": forest_cut, "flow_threshold": flow_cut, **summarize(outcomes)})
    acceptable = [row for row in candidates if row["pre_anomaly_false_episodes_per_hour"] <= FALSE_ALERT_BUDGET]
    choice = min(acceptable, key=lambda row: (
        -row["detected"], row["pre_anomaly_false_episodes"],
        row["pre_anomaly_alert_seconds"], row["all_normal_false_episodes"],
        -(row["forest_threshold"] if row["forest_threshold"] is not None else np.inf),
        -(row["flow_threshold"] if row["flow_threshold"] is not None else np.inf),
    ))
    frozen = {
        "manifest_sha256": fingerprint(manifest),
        "model_sha256": fingerprint(model_path),
        "baseline_threshold": base,
        "false_alert_budget_per_hour": FALSE_ALERT_BUDGET,
        "reference_seconds": [REFERENCE_SECONDS / 2, REFERENCE_SECONDS],
        "flow_window_observations": FLOW_WINDOW,
        "calibration_sessions": [session["id"] for session in calibration],
        "chosen": choice,
        "candidates": candidates,
    }
    write_json(frozen_path, frozen)
    print(json.dumps(choice, ensure_ascii=False))


def test(root, manifest, partitions, baseline, output):
    frozen_path = output / "calibration.json"
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
    model_path = baseline / "isolation-forest.joblib"
    if frozen["manifest_sha256"] != fingerprint(manifest) or frozen["model_sha256"] != fingerprint(model_path):
        raise ValueError("Manifeste ou modèle différent depuis la calibration.")
    forest = joblib.load(model_path)
    selected = frozen["chosen"]
    scores = [load_scores(root, row, forest) for row in partitions["test_reserve"]]
    results = [candidate(row, selected["forest_threshold"], selected["flow_threshold"]) for row in scores]
    before = [metrics(row, frozen["baseline_threshold"]) for row in scores]
    reference_ids = {row["session"] for row in before if row["detected"]}
    candidate_ids = {row["session"] for row in results if row["detected"]}
    families = defaultdict(list)
    for row in results:
        families[row["family"]].append(row)
    report = {
        "exploratory_replay_of_previously_examined_test_set": True,
        "calibration_sha256": fingerprint(frozen_path),
        "baseline": summarize(before),
        "overall": summarize(results),
        "by_family": {family: summarize(rows) for family, rows in families.items()},
        "newly_detected": sorted(candidate_ids - reference_ids),
        "detections_lost": sorted(reference_ids - candidate_ids),
        "sessions": results,
    }
    write_json(output / "test_evaluation.json", report)
    print(json.dumps({key: value for key, value in report.items() if key != "sessions"}, ensure_ascii=False))

    # Compare both rules only after the flow reference is available.
    for row in scores:
        row["scores"][row["seconds"] - row["seconds"][0] < REFERENCE_SECONDS] = np.nan
    reference_rows = [metrics(row, frozen["baseline_threshold"]) for row in scores]
    flow_rows = [candidate(row, selected["forest_threshold"], selected["flow_threshold"]) for row in scores]
    matched = {}
    for label, group in (("isolation_forest", reference_rows), ("flow", flow_rows)):
        matched[label] = {
            "overall": summarize(group),
            "by_family": {
                family: summarize([row for row in group if row["family"] == family])
                for family in families
            },
        }
    write_json(output / "matched_exposure.json", matched)


def main():
    parser = argparse.ArgumentParser(description="Comparer Isolation Forest SKAB et un suivi du débit.")
    parser.add_argument("stage", choices=("calibrate", "test"))
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--baseline-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    partitions = read_manifest(args.manifest)
    stage = calibrate if args.stage == "calibrate" else test
    stage(args.data_root, args.manifest, partitions, args.baseline_dir, args.output_dir)


if __name__ == "__main__":
    main()
