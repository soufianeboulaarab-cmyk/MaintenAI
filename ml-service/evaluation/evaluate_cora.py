import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn

from evaluation.compare_specialized_anomalies import (
    CURRENT_VERSION, DATASETS, FEATURES, REFERENCE_POINTS, RESIDUAL, SCENARIOS, VERSION,
    add_residual, common_windows, signal_score,
)
from evaluation.confirm_anomaly_alerts import confirm
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from preprocessing.generate_anomaly_data import CADENCE_SECONDS, CHANNELS
from training.train_anomaly import WINDOW

CONDITIONS = {"H": "healthy", "BD": "bearing_defect", "U": "unbalance", "M": "misalignment"}
SIGNALS = {"C1": ("TimeCu", 4000), "Vy": ("TimeVi", 3000), "T1": ("TimeTemp", 1000)}
DURATION_SECONDS = 480
VELOCITY_MIN_HZ = 5.0
MAX_SPEED_AGE_SECONDS = 31.0


def velocity_rms(acceleration_g, sampling_hz):
    acceleration = (acceleration_g - acceleration_g.mean(axis=1, keepdims=True)) * 9.80665
    spectrum = np.fft.rfft(acceleration, axis=1)
    frequencies = np.fft.rfftfreq(acceleration.shape[1], d=1 / sampling_hz)
    included = frequencies >= VELOCITY_MIN_HZ
    spectrum[:, included] /= 2j * np.pi * frequencies[included]
    spectrum[:, ~included] = 0
    velocity = np.fft.irfft(spectrum, n=acceleration.shape[1], axis=1)
    return 1000 * np.sqrt(np.mean(velocity ** 2, axis=1))


def read_values(path):
    values = np.loadtxt(path, ndmin=1)
    if values.ndim != 1 or not np.isfinite(values).all():
        raise ValueError(f"Signal CORA invalide : {path.name}.")
    return values


def load_readings(raw, run, duration=DURATION_SECONDS):
    ends = np.arange(CADENCE_SECONDS, duration + 1, CADENCE_SECONDS)
    arrays = {}
    for signal, (clock, rate) in SIGNALS.items():
        values = read_values(raw / f"{run}_{signal}.tab")
        time = read_values(raw / f"{clock}.tab")
        count = duration * rate
        if len(values) != count or len(time) != count or not np.allclose(
            time, np.arange(count) / rate, rtol=0, atol=1 / (2 * rate)
        ):
            raise ValueError(f"Cadence ou horodatages incompatibles pour {run}/{signal}.")
        arrays[signal] = values.reshape(-1, rate * CADENCE_SECONDS)

    rpm = read_values(raw / f"{run}_RPM.tab")
    times = read_values(raw / "TimeRPM.tab")
    index = np.searchsorted(times, ends, side="right") - 1
    if rpm.shape != times.shape or np.any(np.diff(times) <= 0) or np.any(index < 0):
        raise ValueError(f"Horodatages RPM incompatibles pour {run}.")
    age = ends - times[index]
    if max(age) > MAX_SPEED_AGE_SECONDS:
        raise ValueError(f"Valeur RPM trop ancienne pour {run}.")
    readings = pd.DataFrame({
        "sessionId": run,
        "second": ends,
        "temperatureC": arrays["T1"].mean(axis=1),
        "vibrationMmS": velocity_rms(arrays["Vy"], SIGNALS["Vy"][1]),
        "currentA": np.sqrt(np.mean(arrays["C1"] ** 2, axis=1)),
        "rotationalSpeedRpm": rpm[index],
    })
    return readings, arrays, float(max(age))


def make_readings(raw, run, duration=DURATION_SECONDS):
    readings, _, rpm_age = load_readings(raw, run, duration)
    return readings, rpm_age


def build_windows(measurements, reference):
    measured = measurements.iloc[REFERENCE_POINTS:].reset_index(drop=True)
    readings = measured[CHANNELS]
    rolling = readings.rolling(WINDOW)
    features = measured[["sessionId", "second"]].copy()
    for channel in CHANNELS:
        mean = rolling.mean()[channel]
        features[f"{channel}_mean"] = mean
        features[f"{channel}_std"] = rolling.std(ddof=0)[channel]
        features[f"{channel}_delta"] = readings[channel].diff(WINDOW - 1)
        features[f"{channel}_reference_offset"] = mean - reference[channel]
    return common_windows(features.iloc[WINDOW - 1:])


def recordings_result(windows, mask):
    active = np.flatnonzero(mask)
    starts = np.count_nonzero(mask & ~np.r_[False, mask[:-1]])
    return {
        "alert_episodes": int(starts),
        "first_alert_at_recording_second": int(windows.iloc[active[0]]["second"]) if active.size else None,
    }


def score_detectors(windows, detectors, forest_models):
    features = add_residual(windows, detectors["expected_current"])
    scores = {"current": features[RESIDUAL].to_numpy()}
    scores.update({
        name: signal_score(windows, *profile, detectors["signal_models"][name])
        for name, profile in detectors["profiles"].items()
    })
    forest_input = add_residual(windows, forest_models["expected_current"])
    scores["forest"] = -forest_models["forest"].score_samples(forest_input[FEATURES])
    return scores


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Évaluer quatre essais CORA F50 avec les seuils figés.")
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--specialized-dir", type=Path, default=processed / VERSION)
    parser.add_argument("--forest-dir", type=Path, default=processed / CURRENT_VERSION)
    args = parser.parse_args()

    config = args.specialized_dir / "holdout" / "frozen_configuration.json"
    frozen = json.loads(config.read_text(encoding="utf-8"))
    detector_file = args.specialized_dir / "detectors.joblib"
    forest_file = args.forest_dir / "models.joblib"
    if (sha256(detector_file) != frozen["detectors_sha256"]
            or sha256(forest_file) != frozen["reference_models_sha256"]
            or sklearn.__version__ != frozen["scikit_learn_version"]):
        parser.error("Les modèles doivent correspondre à la configuration figée.")
    detectors = joblib.load(detector_file)
    forest_models = joblib.load(forest_file)

    results = {}
    for run, condition in CONDITIONS.items():
        readings, max_rpm_age = make_readings(args.raw_dir, run)
        if run == "H":
            reference = readings.iloc[:REFERENCE_POINTS][CHANNELS].median()
        windows = build_windows(readings, reference)
        scores = score_detectors(windows, detectors, forest_models)
        masks = {
            name: confirm(windows, scores[name], frozen["specialized_thresholds"][name]).to_numpy()
            for name in SCENARIOS
        }
        forest = confirm(windows, scores["forest"], frozen["forest_threshold"]).to_numpy()
        combined = recordings_result(windows, np.logical_or.reduce(list(masks.values())))
        combined["by_detector"] = {name: recordings_result(windows, mask) for name, mask in masks.items()}
        combined["alert_episodes_by_detector_total"] = sum(
            details["alert_episodes"] for details in combined["by_detector"].values()
        )
        results[run] = {
            "source_condition": condition,
            "max_rpm_age_seconds": max_rpm_age,
            "scored_windows": len(windows),
            "confirmation_exposure_seconds": (len(windows) - 2) * CADENCE_SECONDS,
            "reference_forest": recordings_result(windows, forest),
            "specialized_detectors": combined,
        }

    report = {
        "source": "https://doi.org/10.34810/DATA2500",
        "configuration_sha256": sha256(config),
        "input_sha256": {path.name: sha256(path) for path in sorted(args.raw_dir.glob("*.tab"))},
        "protocol": {
            "operating_condition": "F50 stationary",
            "seconds_read_per_run": DURATION_SECONDS,
            "temperature": "mean T1 Celsius", "current": "RMS C1 A",
            "vibration": f"Vy acceleration integrated in frequency domain above {VELOCITY_MIN_HZ:g} Hz, RMS mm/s",
            "speed": "last measured RPM at or before the block end",
            "reference": "median of first 36 five-second blocks of the healthy run",
            "fault_labels": "whole recordings; onset is not annotated",
        },
        "healthy_reference": reference.to_dict(),
        "recordings": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, report)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
