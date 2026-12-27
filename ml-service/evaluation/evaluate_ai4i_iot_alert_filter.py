import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from app.schemas.failure import AI4I_COLUMNS
from evaluation.ai4i_alert_interventions import results
from evaluation.evaluate_ai4i_correctors_external import load_verified_artifact
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from preprocessing.ai4i_derived_features import FULL_FEATURES
from training.improve_ai4i_forest import build_forest
from training.train_ai4i import DATASETS


def read_stream(directory):
    report = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    path = directory / "telemetry_predictions.ndjson"
    if sha256(path) != report["stream_sha256"]:
        raise ValueError("Le flux ne correspond pas au bilan de simulation.")
    rows = pd.read_json(path, lines=True, precise_float=True)
    features, actual, scores, baseline = decode_stream_rows(rows, report, 0)
    validate_stream_counts(report, len(rows), results(actual, baseline, baseline))
    return features, actual, scores, baseline, report


def decode_stream_rows(rows, report, offset):
    predictions = pd.DataFrame(rows["prediction"].tolist())
    features = pd.DataFrame(rows["inputs"].tolist()).rename(columns=AI4I_COLUMNS)
    actual = rows["simulatedFailure"].eq(1).to_numpy()
    scores = predictions["failureScore"].to_numpy()
    baseline = scores >= report["threshold"]
    if (
        not np.array_equal(rows["sequence"].to_numpy(), np.arange(offset + 1, offset + len(rows) + 1))
        or not np.array_equal(baseline, predictions["failureClass"].eq(1).to_numpy())
        or not predictions["decisionThreshold"].eq(report["threshold"]).all()
        or not predictions["modelVersion"].eq(report["model_version"]).all()
    ):
        raise ValueError("Les décisions enregistrées ou l'ordre des observations sont incohérents.")
    return features.assign(v2Score=scores), actual, scores, baseline


def validate_stream_counts(report, count, expected):
    if count != report["observations"] or (
        expected["detected"], expected["missed"], expected["false_alerts"]
    ) != (report["faults_detected"], report["faults_missed"], report["false_alerts"]):
        raise ValueError("Les effectifs ne correspondent pas au bilan de simulation.")


def retaining_cutoff(actual, baseline, scores):
    """Highest cutoff that keeps every V2 true alert on calibration."""
    retained = scores[actual & baseline]
    if not len(retained):
        raise ValueError("La calibration doit contenir des pannes détectées par la V2.")
    cutoff = float(retained.min())
    return cutoff if (~actual & baseline & (scores < cutoff)).any() else None


def evaluate_candidates(indices, actual, baseline, scores, filter_scores, global_cut, filter_cut):
    original = baseline[indices]
    return {
        "rows": len(actual[indices]),
        "fault_rows": int(actual[indices].sum()),
        "baseline": results(actual[indices], original, original),
        "higher_threshold": results(
            actual[indices], original, original & (scores[indices] >= global_cut) if global_cut is not None else original,
        ),
        "alert_filter": results(
            actual[indices], original,
            original & (filter_scores[indices] >= filter_cut) if filter_cut is not None else original,
        ),
    }


def read_frozen_filter(stream_report, filter_dir):
    saved = json.loads((filter_dir / "comparison.json").read_text(encoding="utf-8"))
    if saved["model_sha256"] != stream_report["model_sha256"] or saved["baseline_threshold"] != stream_report["threshold"]:
        raise ValueError("Le filtre a été réglé pour une autre version ou un autre seuil de la V2.")
    artifact = filter_dir / "v2-alert-filter.joblib"
    bundle = load_verified_artifact(artifact, saved["filter_artifact_sha256"])
    cutoff = bundle["threshold"]
    if cutoff != saved["filter_threshold"]:
        raise ValueError("Le seuil du filtre diffère du rapport de calibration.")
    return bundle["filter"], cutoff, saved


def score_v2_alerts(model, features, baseline):
    scores = np.zeros(len(baseline))
    if baseline.any():
        scores[baseline] = model.predict_proba(features.iloc[np.flatnonzero(baseline)])[:, 1]
    return scores


def fixed_filter_counts(model, features, actual, baseline, threshold, protect_tool_wear):
    filtered = baseline.copy()
    if threshold is not None and baseline.any():
        filtered = baseline & (score_v2_alerts(model, features, baseline) >= threshold)
    counts = {"v2": results(actual, baseline, baseline)}
    if protect_tool_wear:
        protected = baseline & features["Tool wear [min]"].between(200, 240).to_numpy()
        counts["v2_with_unprotected_filter"] = results(actual, baseline, filtered)
        filtered |= protected
    counts["v2_with_filter"] = results(actual, baseline, filtered)
    return counts


def summarize_fixed_filter(provenance, counts, healthy, applied_threshold, specified_threshold, protect_tool_wear):
    initial, after = counts["v2"], counts["v2_with_filter"]
    protection = {}
    if protect_tool_wear:
        unprotected = counts["v2_with_unprotected_filter"]
        protection = {
            "tool_wear_protection_minutes_inclusive": [200, 240],
            "true_alerts_restored_by_protection": after["detected"] - unprotected["detected"],
            "false_alerts_restored_by_protection": after["false_alerts"] - unprotected["false_alerts"],
        }
    return {
        **provenance,
        "applied_filter_threshold": applied_threshold,
        "filter_threshold_source": "explicit_fixed_threshold" if specified_threshold is not None else "saved_filter",
        "fault_rows": initial["detected"] + initial["missed"],
        "healthy_rows": healthy,
        **counts,
        "false_alerts_removed": initial["false_alerts"] - after["false_alerts"],
        "false_alert_rate_per_healthy_row": {
            "v2": initial["false_alerts"] / healthy if healthy else None,
            "v2_with_filter": after["false_alerts"] / healthy if healthy else None,
        },
        **protection,
    }


def test_filter_in_chunks(stream_dir, filter_dir, specified_threshold, protect_tool_wear, chunk_size):
    stream = json.loads((stream_dir / "summary.json").read_text(encoding="utf-8"))
    path = stream_dir / "telemetry_predictions.ndjson"
    if sha256(path) != stream["stream_sha256"]:
        raise ValueError("Le flux ne correspond pas au bilan de simulation.")
    model, cutoff, saved = read_frozen_filter(stream, filter_dir)
    applied = cutoff if specified_threshold is None else specified_threshold
    totals = {}
    offset = 0
    healthy = 0
    for rows in pd.read_json(path, lines=True, precise_float=True, chunksize=chunk_size):
        features, actual, _, baseline = decode_stream_rows(rows, stream, offset)
        batch = fixed_filter_counts(model, features, actual, baseline, applied, protect_tool_wear)
        for name, metrics in batch.items():
            total = totals.setdefault(name, {})
            for key, value in metrics.items():
                total[key] = total.get(key, 0) + value
        offset += len(rows)
        healthy += int((~actual).sum())
    validate_stream_counts(stream, offset, totals["v2"])
    provenance = {
        "stream_sha256": stream["stream_sha256"],
        "filter_calibration_stream_sha256": saved["stream_sha256"],
        "v2_model_sha256": stream["model_sha256"],
        "filter_artifact_sha256": saved["filter_artifact_sha256"],
        "rows": offset,
        "v2_threshold": stream["threshold"],
        "frozen_filter_threshold": cutoff,
    }
    return summarize_fixed_filter(provenance, totals, healthy, applied, specified_threshold, protect_tool_wear)


def diagnose_lower_cutoff(model, features, actual, baseline, historical):
    first, last = historical["split_sequence_ranges_inclusive"]["test"]
    test = slice(first - 1, last)
    labels, alerts = actual[test], baseline[test]
    scores = score_v2_alerts(model, features.iloc[test], alerts)
    prior = historical["recalibrated_filter_threshold"]
    if prior is None:
        raise ValueError("Le rapport précédent ne contient aucun seuil recalibré.")
    detected_scores = scores[labels & alerts]
    if not detected_scores.size:
        raise ValueError("Le test doit contenir des pannes détectées par la V2.")
    cutoff = min(prior, float(detected_scores.min()))
    old = results(labels, alerts, alerts & (scores >= prior))
    if old != historical["test"]["recalibrated_filter"]:
        raise ValueError("Le seuil précédent ne reproduit pas le bilan sur le lot réservé.")
    return {
        "selection": "retrospective; highest lowered threshold preserving all V2 detections on this same test",
        "tested_sequence_range_inclusive": [first, last],
        "previous_recalibrated_threshold": prior,
        "lower_threshold": cutoff,
        "test": {
            "rows": len(labels),
            "fault_rows": int(labels.sum()),
            "healthy_rows": int((~labels).sum()),
            "v2": results(labels, alerts, alerts),
            "previous_recalibrated_filter": old,
            "lower_filter": results(labels, alerts, alerts & (scores >= cutoff)),
        },
    }


def test_frozen_filter(
    features, actual, baseline, stream_report, filter_dir, recalibrate=False, lower_report=None,
    specified_threshold=None, protect_tool_wear=False,
):
    model, cutoff, saved = read_frozen_filter(stream_report, filter_dir)
    provenance = {
        "stream_sha256": stream_report["stream_sha256"],
        "filter_calibration_stream_sha256": saved["stream_sha256"],
        "v2_model_sha256": stream_report["model_sha256"],
        "filter_artifact_sha256": saved["filter_artifact_sha256"],
        "rows": len(actual),
        "v2_threshold": stream_report["threshold"],
        "frozen_filter_threshold": cutoff,
    }
    if lower_report is not None:
        if any(lower_report[field] != provenance[field] for field in (
            "stream_sha256", "filter_artifact_sha256", "v2_model_sha256", "v2_threshold",
        )):
            raise ValueError("Le rapport précédent utilise un autre flux ou modèle.")
        return {**provenance, **diagnose_lower_cutoff(model, features, actual, baseline, lower_report)}
    if recalibrate:
        half = len(actual) // 2
        calibration = slice(0, half)
        test = slice(half, None)
        inputs = features.drop(columns="v2Score")
        if pd.MultiIndex.from_frame(inputs.iloc[test]).isin(pd.MultiIndex.from_frame(inputs.iloc[calibration])).any():
            raise ValueError("Une observation du test existe déjà sur la moitié de calibration.")
        calibration_scores = score_v2_alerts(model, features.iloc[calibration], baseline[calibration])
        recalibrated = retaining_cutoff(actual[calibration], baseline[calibration], calibration_scores)
        print(f"Seuil du filtre figé sur la première moitié : {recalibrated}.", flush=True)
        test_scores = score_v2_alerts(model, features.iloc[test], baseline[test])
        report = {
            **provenance,
            "recalibrated_filter_threshold": recalibrated,
            "split_sequence_ranges_inclusive": {"calibration": [1, half], "test": [half + 1, len(actual)]},
        }
        for name, span, scores in (("calibration", calibration, calibration_scores), ("test", test, test_scores)):
            labels, alerts = actual[span], baseline[span]
            historical = alerts if cutoff is None else alerts & (scores >= cutoff)
            candidate = alerts if recalibrated is None else alerts & (scores >= recalibrated)
            report[name] = {
                "rows": len(labels),
                "fault_rows": int(labels.sum()),
                "healthy_rows": int((~labels).sum()),
                "v2": results(labels, alerts, alerts),
                "original_filter": results(labels, alerts, historical),
                "recalibrated_filter": results(labels, alerts, candidate),
            }
        return report

    applied_threshold = cutoff if specified_threshold is None else specified_threshold
    counts = fixed_filter_counts(model, features, actual, baseline, applied_threshold, protect_tool_wear)
    return summarize_fixed_filter(
        provenance, counts, int((~actual).sum()), applied_threshold, specified_threshold, protect_tool_wear,
    )


def main():
    default_dir = DATASETS / "processed" / "ai4i-iot-v2-demo"
    parser = argparse.ArgumentParser(description="Réduire les fausses alertes en rejouant le flux IoT enregistré.")
    parser.add_argument("--stream-dir", type=Path, default=default_dir)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--frozen-filter-dir", type=Path, help="Applique le filtre existant sans entraînement ni calibration.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--recalibrate-frozen-filter", action="store_true", help="Règle le seuil du filtre existant sur la première moitié.")
    mode.add_argument("--diagnose-lower-filter", action="store_true", help="Teste un seuil abaissé sur le même lot réservé, a posteriori.")
    mode.add_argument("--fixed-filter-threshold", type=float, help="Applique ce seuil à l'artefact figé sans nouvel ajustement.")
    parser.add_argument("--protect-tool-wear", action="store_true", help="Préserve les alertes V2 entre 200 et 240 minutes d'usure.")
    parser.add_argument("--chunk-size", type=int, help="Nombre d'observations lues à la fois pour un filtre figé.")
    args = parser.parse_args()
    if (
        args.recalibrate_frozen_filter or args.diagnose_lower_filter or args.fixed_filter_threshold is not None
    ) and args.frozen_filter_dir is None:
        parser.error("Le réglage d'un filtre existant nécessite --frozen-filter-dir.")
    if args.fixed_filter_threshold is not None and not 0 <= args.fixed_filter_threshold <= 1:
        parser.error("Le seuil fixe doit être compris entre zéro et un.")
    if args.protect_tool_wear and (
        args.frozen_filter_dir is None or args.recalibrate_frozen_filter or args.diagnose_lower_filter
    ):
        parser.error("La protection d'usure s'applique uniquement avec un filtre et un seuil figés.")
    if args.chunk_size is not None:
        if args.chunk_size < 1 or args.frozen_filter_dir is None or args.recalibrate_frozen_filter or args.diagnose_lower_filter:
            parser.error("--chunk-size nécessite un filtre figé et une taille strictement positive.")
        report = test_filter_in_chunks(
            args.stream_dir, args.frozen_filter_dir, args.fixed_filter_threshold, args.protect_tool_wear, args.chunk_size,
        )
        output_dir = args.output_dir or args.stream_dir / (
            "tool-wear-protected-filter" if args.protect_tool_wear else "fixed-threshold-alert-filter"
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        write_json(output_dir / "comparison.json", report)
        print(json.dumps(report, indent=2))
        return
    features, actual, scores, baseline, original_report = read_stream(args.stream_dir)
    if args.frozen_filter_dir is not None:
        lower_report = None
        default_name = "recalibrated-alert-filter" if args.recalibrate_frozen_filter else "frozen-alert-filter"
        if args.diagnose_lower_filter:
            previous = args.stream_dir / "recalibrated-alert-filter" / "comparison.json"
            lower_report = json.loads(previous.read_text(encoding="utf-8"))
            default_name = "lower-alert-filter"
        if args.fixed_filter_threshold is not None:
            default_name = "fixed-threshold-alert-filter"
        if args.protect_tool_wear:
            default_name = "tool-wear-protected-filter"
        report = test_frozen_filter(
            features, actual, baseline, original_report, args.frozen_filter_dir,
            recalibrate=args.recalibrate_frozen_filter, lower_report=lower_report,
            specified_threshold=args.fixed_filter_threshold,
            protect_tool_wear=args.protect_tool_wear,
        )
        output_dir = args.output_dir or args.stream_dir / default_name
        output_dir.mkdir(parents=True, exist_ok=True)
        write_json(output_dir / "comparison.json", report)
        print(json.dumps(report, indent=2))
        return

    output_dir = args.output_dir or args.stream_dir / "alert-filter"
    half = len(features) // 2
    training_end = half * 3 // 5
    calibration = slice(training_end, half)
    test = slice(half, None)
    alarm_training = np.flatnonzero(baseline[:training_end])
    if set(actual[alarm_training]) != {False, True}:
        parser.error("La première tranche d'alertes doit contenir des pannes et des observations saines.")

    inputs_only = features.drop(columns="v2Score")
    if pd.MultiIndex.from_frame(inputs_only.iloc[test]).isin(
        pd.MultiIndex.from_frame(inputs_only.iloc[:half])
    ).any():
        parser.error("Une observation du test existe déjà dans les tranches de développement.")
    filter_model = build_forest(
        FULL_FEATURES, {"min_samples_leaf": 4, "max_features": 0.65}, additional_numeric=("v2Score",)
    ).fit(features.iloc[alarm_training], actual[alarm_training])

    global_cut = retaining_cutoff(actual[calibration], baseline[calibration], scores[calibration])
    filter_scores = np.zeros(len(actual))
    calibration_alerts = training_end + np.flatnonzero(baseline[calibration])
    filter_scores[calibration_alerts] = filter_model.predict_proba(features.iloc[calibration_alerts])[:, 1]
    filter_cut = retaining_cutoff(actual[calibration], baseline[calibration], filter_scores[calibration])
    print(f"Seuil global et seuil du filtre figés : {global_cut}, {filter_cut}.", flush=True)

    test_alerts = half + np.flatnonzero(baseline[test])
    filter_scores[test_alerts] = filter_model.predict_proba(features.iloc[test_alerts])[:, 1]
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "v2-alert-filter.joblib"
    joblib.dump({"filter": filter_model, "threshold": filter_cut}, path)
    report = {
        "model_sha256": original_report["model_sha256"],
        "stream_sha256": original_report["stream_sha256"],
        "stream_rows": len(features),
        "baseline_threshold": original_report["threshold"],
        "split_sequence_ranges_inclusive": {
            "training": [1, training_end], "calibration": [training_end + 1, half],
            "test": [half + 1, len(features)],
        },
        "filter_training_alerts": len(alarm_training),
        "filter_training_true_alerts": int(actual[alarm_training].sum()),
        "global_threshold": global_cut,
        "filter_threshold": filter_cut,
        "selection_rule": "remove false alerts while keeping every V2 true positive in calibration; null means no change",
        "filter_artifact_sha256": sha256(path),
        "calibration": evaluate_candidates(calibration, actual, baseline, scores, filter_scores, global_cut, filter_cut),
        "test": evaluate_candidates(test, actual, baseline, scores, filter_scores, global_cut, filter_cut),
    }
    write_json(output_dir / "comparison.json", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
