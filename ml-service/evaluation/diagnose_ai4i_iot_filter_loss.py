import argparse
import json
from pathlib import Path

import numpy as np

from evaluation.ai4i_alert_interventions import results
from evaluation.ai4i_error_analysis import FAILURE_FLAGS
from evaluation.evaluate_ai4i_iot_alert_filter import read_frozen_filter, read_stream, score_v2_alerts
from evaluation.evaluate_frozen_anomalies import write_json
from preprocessing.ai4i_derived_features import FULL_FEATURES, add_ai4i_features
from preprocessing.select_ai4i_features import select_features
from training.train_ai4i import DATASETS, FEATURES
from training.train_ai4i_multisource import synthetic_holdout


def replay_fault(index, features, stream, batch_size):
    batch_index, position = divmod(index, batch_size)
    rng = np.random.default_rng(stream["seed"])
    batch_seeds = rng.integers(0, np.iinfo(np.int64).max, size=batch_index + 1)
    size = min(batch_size, stream["observations"] - batch_index * batch_size)
    replay = synthetic_holdout(size, int(batch_seeds[-1]), include_failure_modes=True)
    expected, labels = select_features(replay)
    logged = features.iloc[index]
    check = expected.iloc[position]
    if (
        not labels.iloc[position]
        or check["Type"] != logged["Type"]
        or not np.allclose(
            check[FEATURES[1:]].to_numpy(dtype=float), logged[FEATURES[1:]].to_numpy(dtype=float),
            rtol=0, atol=1e-10,
        )
    ):
        raise ValueError("Impossible de reproduire la ligne simulée avec la taille de lot indiquée.")
    active = [mode for mode in FAILURE_FLAGS if replay.iloc[position][mode]]
    derived = add_ai4i_features(features.iloc[[index]], FULL_FEATURES).iloc[0]
    return {"sequence": index + 1, "simulated_failure_modes": active, "observed_inputs": derived.to_dict()}


def main():
    parser = argparse.ArgumentParser(description="Analyser les pannes supprimées et abaisser le seuil du filtre IoT.")
    parser.add_argument("--stream-dir", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, required=True, help="Taille des lots utilisée pour générer le flux.")
    parser.add_argument("--filter-dir", type=Path, default=DATASETS / "processed" / "ai4i-iot-v2-demo" / "alert-filter")
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("La taille du lot doit être positive.")

    features, actual, _, baseline, stream = read_stream(args.stream_dir)
    previous = json.loads((args.stream_dir / "fixed-threshold-alert-filter" / "comparison.json").read_text(encoding="utf-8"))
    model, _, frozen = read_frozen_filter(stream, args.filter_dir)
    if (
        previous["stream_sha256"] != stream["stream_sha256"]
        or previous["filter_artifact_sha256"] != frozen["filter_artifact_sha256"]
        or stream["threshold"] != 0.21
    ):
        parser.error("Le flux, la V2 ou le filtre ne correspondent pas au test précédent.")
    prior_threshold = previous["applied_filter_threshold"]
    scores = score_v2_alerts(model, features, baseline)
    prior = baseline & (scores >= prior_threshold)
    if results(actual, baseline, prior) != previous["v2_with_filter"]:
        parser.error("Le filtre précédent ne reproduit pas ses résultats.")

    losses = np.flatnonzero(actual & baseline & ~prior)
    if not losses.size:
        parser.error("Le seuil précédent ne perd aucune panne sur le flux.")
    cutoff = float(scores[actual & baseline].min())
    adjusted = baseline & (scores >= cutoff)
    details = []
    for index in losses:
        event = replay_fault(int(index), features, stream, args.batch_size)
        details.append({**event, "filter_score": float(scores[index])})
    report = {
        "stream_sha256": stream["stream_sha256"],
        "filter_artifact_sha256": frozen["filter_artifact_sha256"],
        "rows": len(actual),
        "fault_rows": int(actual.sum()),
        "healthy_rows": int((~actual).sum()),
        "v2_threshold": stream["threshold"],
        "previous_filter_threshold": prior_threshold,
        "lower_threshold": cutoff,
        "selection": "retrospective maximum filter threshold that retains all V2 true positives on this same stream",
        "lost_faults_at_previous_threshold": details,
        "v2": results(actual, baseline, baseline),
        "previous_filter": results(actual, baseline, prior),
        "lower_filter": results(actual, baseline, adjusted),
    }
    output = args.stream_dir / "lower-alert-filter"
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "comparison.json", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
