import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LinearRegression

from evaluation.calibrate_cora import CALIBRATION_SECONDS, TEST_CONDITIONS
from evaluation.confirm_anomaly_alerts import confirm
from evaluation.evaluate_cora import (
    CADENCE_SECONDS, CHANNELS, DURATION_SECONDS, FEATURES, REFERENCE_POINTS, SIGNALS, WINDOW,
    build_windows, load_readings, recordings_result,
)
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from training.compare_anomaly_current import CURRENT, SPEED, add_residual

TRAIN_END_SECONDS = 600
THRESHOLD_QUANTILE = 0.95
FOREST_PARAMETERS = {"n_estimators": 200, "max_samples": "auto", "random_state": 42}
CURRENT_PEAK_HZ = (2, 100)
CURRENT_EDGES = (0.5, 0.9, 1.1, 2.5, 5, 15)
VIBRATION_EDGES = (0.5, 1.5, 3.5, 10, 30)


def block_power(values, sample_rate):
    centered = values - values.mean(axis=1, keepdims=True)
    tapered = centered * np.hanning(values.shape[1])
    frequencies = np.fft.rfftfreq(values.shape[1], d=1 / sample_rate)
    return frequencies, np.abs(np.fft.rfft(tapered, axis=1)) ** 2


def band_fractions(power, frequencies, fundamental, edges, prefix):
    if not np.isfinite(fundamental).all() or (fundamental <= 0).any():
        raise ValueError(f"Fréquence de référence invalide pour {prefix}.")
    orders = frequencies[None, :] / fundamental[:, None]
    bands = {
        f"{prefix}_power_share_{low:g}_{high:g}_order": np.sum(
            power, axis=1, where=(orders >= low) & (orders < high)
        )
        for low, high in zip(edges, edges[1:])
    }
    band_power = pd.DataFrame(bands)
    total = band_power.sum(axis=1)
    if not np.isfinite(total).all() or total.le(0).any():
        raise ValueError(f"Puissance spectrale inexploitable pour {prefix}.")
    return band_power.div(total, axis=0)


def spectral_blocks(readings, raw_signals):
    frequency, power = block_power(raw_signals["C1"], SIGNALS["C1"][1])
    peak_bins = (frequency >= CURRENT_PEAK_HZ[0]) & (frequency <= CURRENT_PEAK_HZ[1])
    current_peak = frequency[peak_bins][power[:, peak_bins].argmax(axis=1)]
    current = band_fractions(power, frequency, current_peak, CURRENT_EDGES, "current")
    frequency, power = block_power(raw_signals["Vy"], SIGNALS["Vy"][1])
    shaft_rate = readings["rotationalSpeedRpm"].to_numpy() / 60
    vibration = band_fractions(power, frequency, shaft_rate, VIBRATION_EDGES, "vibration")
    return current.join(vibration)


def session_windows(raw_dir, run, duration, reference=None):
    readings, arrays, _ = load_readings(raw_dir, run, duration)
    spectra = spectral_blocks(readings, arrays)
    if reference is None:
        reference = (
            readings[CHANNELS].iloc[:REFERENCE_POINTS].median(),
            spectra.iloc[:REFERENCE_POINTS].median(),
        )
    levels, spectral_reference = reference
    baseline = build_windows(readings, levels)
    spectral_offset = spectra.sub(spectral_reference).rolling(WINDOW).mean()
    spectral_offset.index = readings["second"]
    windows = baseline.join(spectral_offset, on="second", validate="one_to_one")
    return windows, reference, spectral_offset.columns.tolist()


def main():
    parser = argparse.ArgumentParser(description="Comparer Isolation Forest avec et sans spectre sur CORA.")
    parser.add_argument("--f50-dir", type=Path, required=True)
    parser.add_argument("--f5-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    healthy, _, spectral_features = session_windows(args.f50_dir, "H", CALIBRATION_SECONDS)
    train = healthy.loc[healthy["second"].le(TRAIN_END_SECONDS)]
    # The shared input pipeline uses up to two adjacent 12-block windows.
    calibration_start = TRAIN_END_SECONDS + 2 * WINDOW * CADENCE_SECONDS
    calibration = healthy.loc[healthy["second"].ge(calibration_start)]
    expected_current = LinearRegression(fit_intercept=False).fit(train[[SPEED]], train[CURRENT])
    train = add_residual(train, expected_current)
    calibration = add_residual(calibration, expected_current)

    variants = {"baseline": FEATURES, "spectral": [*FEATURES, *spectral_features]}
    models = {}
    for name, columns in variants.items():
        forest = IsolationForest(**FOREST_PARAMETERS).fit(train[columns])
        scores = -forest.score_samples(calibration[columns])
        threshold = float(np.quantile(scores, THRESHOLD_QUANTILE, method="higher"))
        models[name] = (forest, threshold)

    results = {}
    reference = None
    for run, condition in TEST_CONDITIONS.items():
        windows, reference, _ = session_windows(args.f5_dir, run, DURATION_SECONDS, reference)
        windows = add_residual(windows, expected_current)
        alerts = {}
        for name, (forest, threshold) in models.items():
            scores = -forest.score_samples(windows[variants[name]])
            mask = confirm(windows, scores, threshold).to_numpy()
            alerts[name] = recordings_result(windows, mask)
            # The second-largest score in a 3-window block governs confirmation.
            triples = np.lib.stride_tricks.sliding_window_view(scores, 3)
            alerts[name]["peak_confirmable_score"] = float(np.median(triples, axis=1).max())
        results[run] = {
            "condition": condition,
            "windows": len(windows),
            "confirmation_exposure_seconds": (len(windows) - 2) * CADENCE_SECONDS,
            "models": alerts,
        }

    summary = {}
    for name in variants:
        healthy_result = results["H"]
        false_alerts = healthy_result["models"][name]["alert_episodes"]
        duration_hours = healthy_result["confirmation_exposure_seconds"] / 3600
        faults = [result for run, result in results.items() if run != "H"]
        healthy_peak = healthy_result["models"][name]["peak_confirmable_score"]
        summary[name] = {
            "faulty_recordings_detected": sum(result["models"][name]["alert_episodes"] > 0 for result in faults),
            "faulty_recordings": len(faults),
            "healthy_alert_episodes": false_alerts,
            "observed_healthy_alert_episodes_per_hour": false_alerts / duration_hours,
            "faults_scoring_strictly_above_healthy": sum(
                result["models"][name]["peak_confirmable_score"] > healthy_peak for result in faults
            ),
        }
        print(f"{name}: {summary[name]}")

    report = {
        "source": "https://doi.org/10.34810/DATA2500",
        "scikit_learn_version": sklearn.__version__,
        "protocol": {
            "train_and_calibration_recording": "H_F50_S",
            "train_window_end_seconds": [int(train["second"].min()), int(train["second"].max())],
            "calibration_window_end_seconds": [int(calibration["second"].min()), int(calibration["second"].max())],
            "training_windows": len(train),
            "calibration_windows": len(calibration),
            "reference_points": REFERENCE_POINTS,
            "test_recordings": "previously inspected CORA F5 stationary recordings",
            "threshold_quantile": THRESHOLD_QUANTILE,
            "confirmation": "2 of 3 windows",
            "forest_parameters": FOREST_PARAMETERS,
            "current_peak_search_hz": CURRENT_PEAK_HZ,
            "current_order_edges": CURRENT_EDGES,
            "vibration_shaft_order_edges": VIBRATION_EDGES,
            "spectral_features": "Hann-windowed FFT power fractions, rolling mean minus healthy reference median",
        },
        "input_sha256": {
            label: {path.name: sha256(path) for path in sorted(folder.glob("*.tab"))}
            for label, folder in (("f50", args.f50_dir), ("f5", args.f5_dir))
        },
        "features": variants,
        "thresholds": {name: threshold for name, (_, threshold) in models.items()},
        "summary": summary,
        "recordings": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, report)


if __name__ == "__main__":
    main()
