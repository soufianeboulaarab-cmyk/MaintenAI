import argparse
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

import joblib
import numpy as np
import pandas as pd

from evaluation.compare_specialized_anomalies import DATASETS, SPEED, VERSION, VIBRATION, signal_score
from evaluation.confirm_anomaly_alerts import confirm
from evaluation.evaluate_frozen_anomalies import sha256
from training.train_anomaly import CADENCE_SECONDS, WINDOW
from training.compare_anomaly_reference import REFERENCE_POINTS

SOURCE = "https://doi.org/10.5281/zenodo.22680719"
SAMPLE_PERIOD_MS = 655
BENCHMARK_GROUPS = {
    "normal": "normal",
    "unbalance_calibration": "unbalance",
    "unbalance_statistical": "unbalance",
    "misalignment_calibration": "misalignment",
    "misalignment_statistical": "misalignment",
}


def sample_at_five_seconds(archive, member):
    with archive.open(member) as stream:
        values = pd.read_csv(stream, usecols=["Value"])["Value"].to_numpy(dtype=float)
    if not np.isfinite(values).all() or np.any(values < 0):
        raise ValueError(f"Mesures de vibration invalides dans {member}.")
    spacing = CADENCE_SECONDS * 1000
    ticks = np.arange(0, (len(values) - 1) * SAMPLE_PERIOD_MS + 1, spacing)
    return pd.Series(values[ticks // SAMPLE_PERIOD_MS])


def main():
    parser = argparse.ArgumentParser(description="Évaluer le détecteur vibratoire figé sur BREAM.")
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--model-dir", type=Path, default=DATASETS / "processed" / VERSION)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    configuration_path = args.model_dir / "holdout" / "frozen_configuration.json"
    frozen = json.loads(configuration_path.read_text(encoding="utf-8"))
    artifact = args.model_dir / "detectors.joblib"
    if sha256(artifact) != frozen["detectors_sha256"]:
        parser.error("L’artefact ne correspond pas à la configuration figée.")
    model = joblib.load(artifact)
    threshold = frozen["specialized_thresholds"]["vibration"]
    rows = []
    with ZipFile(args.archive) as archive:
        calibration = next(member for member in archive.namelist()
                           if member.endswith("/normal/normal_001.csv"))
        normal = sample_at_five_seconds(archive, calibration)
        reference = float(normal.iloc[:REFERENCE_POINTS].median())
        for member in sorted(archive.namelist()):
            parts = PurePosixPath(member).parts
            if (len(parts) < 3 or parts[1] not in BENCHMARK_GROUPS
                    or not member.endswith(".csv") or member == calibration
                    or any(level in {"000p0g", "0p0mm"} for level in parts)):
                continue

            group = BENCHMARK_GROUPS[parts[1]]
            velocity = sample_at_five_seconds(archive, member)
            windows = pd.DataFrame({
                "sessionId": member,
                VIBRATION: velocity.rolling(WINDOW).mean() - reference,
                "vibrationMmS_delta": velocity.diff(WINDOW - 1),
                # The laboratory rig holds the same 1000-rpm setpoint in every run.
                SPEED: 0.0,
            }).iloc[WINDOW - 1:]
            scores = signal_score(windows, *model["profiles"]["vibration"], model["signal_models"]["vibration"])
            alerts = confirm(windows, scores, threshold)
            alert_starts = alerts & ~alerts.shift(fill_value=False)
            rows.append({
                "file": "/".join(parts[1:]),
                "group": group,
                "windows": len(windows),
                "alert_episodes": int(alert_starts.sum()),
                "seconds_to_first_confirmation": int(alerts[alerts].index[0] * CADENCE_SECONDS)
                if alerts.any() else None,
            })

    normal_rows = [row for row in rows if row["group"] == "normal"]
    fault_rows = [row for row in rows if row["group"] != "normal"]
    if len(normal_rows) != 49 or len(fault_rows) != 177:
        raise ValueError(f"Couverture inattendue : {len(normal_rows)} sains et {len(fault_rows)} avec défaut.")
    hours = sum(max(0, row["windows"] - 2) for row in normal_rows) * CADENCE_SECONDS / 3600
    false_alarms = sum(row["alert_episodes"] for row in normal_rows)
    grouped = {}
    for condition in ("unbalance", "misalignment"):
        subset = [row for row in fault_rows if row["group"] == condition]
        detected = [row["seconds_to_first_confirmation"] for row in subset
                    if row["seconds_to_first_confirmation"] is not None]
        grouped[condition] = {
            "recordings": len(subset),
            "detected": len(detected),
            "median_seconds_from_recording_start": float(np.median(detected)) if detected else None,
        }
    report = {
        "source": SOURCE,
        "source_commit": args.source_commit,
        "archive_sha256": sha256(args.archive),
        "configuration_sha256": sha256(configuration_path),
        "vibration_threshold": threshold,
        "calibration_file": PurePosixPath(calibration).name,
        "calibration_reference_mm_s": reference,
        "evaluated_healthy_recordings": len(normal_rows),
        "evaluated_fault_recordings": len(fault_rows),
        "fault_recordings_detected": sum(item["detected"] for item in grouped.values()),
        "normal_hours": hours,
        "false_alert_episodes": false_alarms,
        "false_alert_episodes_per_hour": false_alarms / hours,
        "by_condition": grouped,
        "recordings": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "recordings"}, indent=2))


if __name__ == "__main__":
    main()
