import argparse
import json
import signal
from pathlib import Path
from time import monotonic, sleep

import numpy as np
import sklearn

from app.schemas.failure import AI4I_COLUMNS
from evaluation.evaluate_ai4i_correctors_external import load_verified_artifact
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from preprocessing.select_ai4i_features import select_features
from training.improve_ai4i_forest import VERSION
from training.train_ai4i import DATASETS, FEATURES
from training.train_ai4i_multisource import TEST_GENERATOR, synthetic_holdout


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def main():
    parser = argparse.ArgumentParser(description="Émettre un flux AI4I simulé et mesurer la v2 jusqu'à l'arrêt.")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--stop-file", type=Path, help="Arrête le flux après le lot en cours quand ce fichier apparaît.")
    parser.add_argument("--model-dir", type=Path, default=DATASETS / "processed" / VERSION)
    parser.add_argument("--seed", type=int, default=731502)
    parser.add_argument("--batch-size", type=int, default=200)
    parser.add_argument("--max-observations", type=int, help="Arrête le flux après ce nombre exact d'observations.")
    parser.add_argument("--pause-seconds", type=float, default=1)
    parser.add_argument("--simulated-cadence-seconds", type=int, default=5)
    args = parser.parse_args()
    if (
        args.batch_size < 1 or args.simulated_cadence_seconds < 1 or args.seed < 0
        or (args.max_observations is not None and args.max_observations < 1)
        or not np.isfinite(args.pause_seconds) or not 0 <= args.pause_seconds <= 60
    ):
        parser.error("Taille du lot, cadence, graine ou pause invalide.")
    if args.stop_file and args.stop_file.exists():
        parser.error("Le fichier d'arrêt existe déjà.")

    report = json.loads((args.model_dir / "comparison.json").read_text(encoding="utf-8"))
    if (
        report["model_version"] != VERSION or report["scikit_learn_version"] != sklearn.__version__
        or report["features"] != FEATURES
    ):
        parser.error("Le rapport et le modèle v2 ne correspondent pas à l'environnement.")
    threshold = report["candidate"]["threshold"]
    model = load_verified_artifact(args.model_dir / f"{VERSION}.joblib", report["model_sha256"])
    args.output_dir.mkdir(parents=True, exist_ok=False)
    stream_path = args.output_dir / "telemetry_predictions.ndjson"
    rng = np.random.default_rng(args.seed)
    fields = {column: field for field, column in AI4I_COLUMNS.items()}
    count = tp = tn = fp = fn = 0
    stop_reason = None

    def request_stop(signum, _frame):
        nonlocal stop_reason
        stop_reason = signal.Signals(signum).name

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    started = monotonic()
    with stream_path.open("w", encoding="utf-8", newline="\n") as stream:
        while stop_reason is None:
            if args.stop_file and args.stop_file.exists():
                stop_reason = "stop_file"
                break
            batch_size = args.batch_size
            if args.max_observations is not None:
                batch_size = min(batch_size, args.max_observations - count)
            batch_seed = int(rng.integers(0, np.iinfo(np.int64).max))
            features, labels = select_features(synthetic_holdout(batch_size, batch_seed))
            scores = model.predict_proba(features)[:, 1]
            actual = labels.eq(1).to_numpy()
            predicted = scores >= threshold
            for index, (payload, score, decision, label) in enumerate(
                zip(features.rename(columns=fields).to_dict(orient="records"), scores, predicted, actual), count + 1,
            ):
                message = {
                    "sequence": index,
                    "simulatedSecond": index * args.simulated_cadence_seconds,
                    "inputs": payload,
                    "prediction": {
                        "modelVersion": VERSION,
                        "failureScore": float(score),
                        "failureClass": int(decision),
                        "decisionThreshold": threshold,
                    },
                    "simulatedFailure": int(label),
                }
                stream.write(json.dumps(message, ensure_ascii=False) + "\n")
            stream.flush()
            tp += int((actual & predicted).sum())
            tn += int((~actual & ~predicted).sum())
            fp += int((~actual & predicted).sum())
            fn += int((actual & ~predicted).sum())
            count += len(actual)
            print(f"{count} observations · {tp} pannes détectées · {fn} manquées · {fp} fausses alertes", flush=True)
            if count == args.max_observations and stop_reason is None:
                stop_reason = "observation_limit"
            # Poll throughout the pause so a stop request is acknowledged promptly.
            deadline = monotonic() + args.pause_seconds
            while stop_reason is None and monotonic() < deadline:
                if args.stop_file and args.stop_file.exists():
                    stop_reason = "stop_file"
                    break
                sleep(min(0.1, max(0, deadline - monotonic())))

    result = {
        "model_version": VERSION,
        "model_sha256": report["model_sha256"],
        "threshold": threshold,
        "seed": args.seed,
        "generator_reference": TEST_GENERATOR,
        "synthetic_independent_observations": True,
        "simulated_cadence_seconds": args.simulated_cadence_seconds,
        "stop_reason": stop_reason,
        "elapsed_wall_seconds": round(monotonic() - started, 3),
        "observations": count,
        "fault_rows": tp + fn,
        "healthy_rows": tn + fp,
        "faults_detected": tp,
        "faults_missed": fn,
        "false_alerts": fp,
        "correct_healthy": tn,
        "recall": ratio(tp, tp + fn),
        "precision": ratio(tp, tp + fp),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "false_alert_rate_per_healthy_row": ratio(fp, tn + fp),
        "stream_sha256": sha256(stream_path),
    }
    write_json(args.output_dir / "summary.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
