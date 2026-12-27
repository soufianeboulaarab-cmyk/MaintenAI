import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.linear_model import LinearRegression
from sklearn.metrics import balanced_accuracy_score

from evaluation.compare_cora_spectral import FOREST_PARAMETERS, THRESHOLD_QUANTILE, spectral_blocks
from evaluation.evaluate_cora import SIGNALS, read_values, velocity_rms
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from training.compare_anomaly_current import CURRENT, RESIDUAL, SPEED, add_residual

CONDITIONS = {
    "H": "sain",
    "BD": "défaut de roulement",
    "HB": "demi-barre de rotor cassée",
    "M": "désalignement",
    "OB": "barre de rotor cassée",
    "U": "balourd",
    "W25": "usure d’engrenage 25 %",
    "W50": "usure d’engrenage 50 %",
    "W75": "usure d’engrenage 75 %",
}
REPETITIONS = (1, 2, 3, 4, 5)
BLOCK_SECONDS = 5
BLOCK_ENDS = (15, 20, 25, 30)
CHANNELS = ("currentA", "vibrationMmS", "rotationalSpeedRpm")
CLASSIFIER_PARAMETERS = {"n_estimators": 200, "class_weight": "balanced", "random_state": 42}


def recording_blocks(root, prefix, repetition, speed_time):
    signals = {}
    for signal in ("C1", "Vy"):
        _, rate = SIGNALS[signal]
        values = read_values(root / f"{prefix}_{signal}_{repetition}.tab")
        if len(values) != BLOCK_ENDS[-1] * rate:
            raise ValueError(f"Durée inattendue pour {prefix}/{signal}/{repetition}.")
        signals[signal] = values[(BLOCK_ENDS[0] - BLOCK_SECONDS) * rate:].reshape(-1, rate * BLOCK_SECONDS)
    speed = read_values(root / f"{prefix}_RPM_{repetition}.tab")
    if speed.shape != speed_time.shape or np.array_equal(speed, speed_time):
        raise ValueError(f"Signal RPM invalide pour {prefix}/{repetition}.")
    speed_indices = np.searchsorted(speed_time, (BLOCK_ENDS[0] - BLOCK_SECONDS, *BLOCK_ENDS))
    if np.any(np.diff(speed_indices) == 0):
        raise ValueError(f"Bloc vide pour le signal RPM de {prefix}/{repetition}.")
    blocks = pd.DataFrame({
        "currentA": np.sqrt(np.mean(signals["C1"] ** 2, axis=1)),
        "vibrationMmS": velocity_rms(signals["Vy"], SIGNALS["Vy"][1]),
        "rotationalSpeedRpm": [speed[start:end].mean() for start, end in zip(speed_indices, speed_indices[1:])],
    })
    return blocks.join(spectral_blocks(blocks, signals))


def load_regime(root, regime):
    recordings = {}
    for condition in CONDITIONS:
        prefix = f"{condition}_{regime}_T"
        for signal in ("C1", "Vy"):
            clock, rate = SIGNALS[signal]
            times = read_values(root / f"{prefix}_{clock}.tab")
            expected = np.arange(BLOCK_ENDS[-1] * rate) / rate
            if times.shape != expected.shape or not np.allclose(times, expected, rtol=0, atol=0.5 / rate):
                raise ValueError(f"Horodatages invalides pour {prefix}/{signal}.")
        speed_time = read_values(root / f"{prefix}_TimeRPM.tab")
        if np.any(np.diff(speed_time) <= 0) or speed_time[0] > 10 or speed_time[-1] < 29.5:
            raise ValueError(f"Horodatages RPM invalides pour {prefix}.")
        for repetition in REPETITIONS:
            recordings[(condition, repetition)] = recording_blocks(root, prefix, repetition, speed_time)
    return recordings


def window_features(blocks, reference):
    levels = blocks[list(CHANNELS)]
    rolling_mean = blocks.rolling(2).mean()
    features = {}
    for name in CHANNELS:
        features[f"{name}_mean"] = rolling_mean[name]
        features[f"{name}_std"] = levels[name].rolling(2).std(ddof=0)
        features[f"{name}_delta"] = levels[name].diff()
        features[f"{name}_reference_offset"] = rolling_mean[name] - reference[name]
    temporal = pd.DataFrame(features)
    spectral = rolling_mean.drop(columns=list(CHANNELS))
    spectral = spectral.sub(reference[spectral.columns]).add_suffix("_reference_offset")
    return temporal.join(spectral).iloc[1:]


def run_split(train, calibration, test):
    healthy_blocks = pd.concat([blocks for (condition, _), blocks in train.items() if condition == "H"])
    reference = healthy_blocks.median()
    train_windows = pd.concat(
        [window_features(blocks, reference).assign(fault=condition != "H")
         for (condition, _), blocks in train.items()],
        ignore_index=True,
    )
    healthy_windows = train_windows.loc[~train_windows["fault"]]
    expected_current = LinearRegression(fit_intercept=False).fit(healthy_windows[[SPEED]], healthy_windows[CURRENT])
    train_windows = add_residual(train_windows, expected_current)
    plain = [column for column in train_windows if column.endswith(("_mean", "_std", "_delta", "_reference_offset"))
             and "_power_share_" not in column] + [RESIDUAL]
    enriched = [*plain, *(column for column in train_windows if "_power_share_" in column)]
    forest = IsolationForest(**FOREST_PARAMETERS).fit(train_windows.loc[~train_windows["fault"], plain])
    calibration_windows = add_residual(window_features(calibration, reference), expected_current)
    threshold = float(np.quantile(-forest.score_samples(calibration_windows[plain]),
                                  THRESHOLD_QUANTILE, method="higher"))
    classifiers = {
        name: (RandomForestClassifier(**CLASSIFIER_PARAMETERS).fit(train_windows[columns], train_windows["fault"]),
               columns)
        for name, columns in (("random_forest", plain), ("random_forest_spectral", enriched))
    }

    results = []
    for (condition, repetition), blocks in test.items():
        windows = add_residual(window_features(blocks, reference), expected_current)
        isolation_score = float(np.median(-forest.score_samples(windows[plain])))
        predictions = {"isolation_forest": {"score": isolation_score, "fault": isolation_score > threshold}}
        for name, (model, columns) in classifiers.items():
            score = float(np.median(model.predict_proba(windows[columns])[:, 1]))
            predictions[name] = {"score": score, "fault": score >= 0.5}
        results.append({"condition": condition, "repetition": repetition, "predictions": predictions})
    return results, threshold, enriched


def summarize(results):
    healthy = [row for row in results if row["condition"] == "H"]
    faulty = [row for row in results if row["condition"] != "H"]
    labels = [row["condition"] != "H" for row in results]
    summary = {}
    for name in results[0]["predictions"]:
        by_fault = {}
        for condition in CONDITIONS:
            if condition == "H":
                continue
            trials = [row for row in faulty if row["condition"] == condition]
            by_fault[condition] = {
                "detected": sum(row["predictions"][name]["fault"] for row in trials),
                "recordings": len(trials),
            }
        summary[name] = {
            "healthy_false_positives": sum(row["predictions"][name]["fault"] for row in healthy),
            "healthy_recordings": len(healthy),
            "detected_faults": sum(value["detected"] for value in by_fault.values()),
            "fault_recordings": len(faulty),
            "balanced_accuracy": balanced_accuracy_score(labels, [row["predictions"][name]["fault"] for row in results]),
            "by_fault": by_fault,
        }
    return summary


def evaluate_same_regime(recordings):
    results = []
    folds = []
    for test_rep in REPETITIONS:
        calibration_rep = test_rep % len(REPETITIONS) + 1
        train = {key: value for key, value in recordings.items() if key[1] not in (test_rep, calibration_rep)}
        test = {key: value for key, value in recordings.items() if key[1] == test_rep}
        rows, threshold, features = run_split(train, recordings["H", calibration_rep], test)
        results.extend(rows)
        folds.append({"test_repetition": test_rep, "calibration_repetition": calibration_rep, "threshold": threshold})
    return {"summary": summarize(results), "recordings": results}, folds, features


def main():
    parser = argparse.ArgumentParser(description="Comparer Random Forest et Isolation Forest sur CORA transitoire.")
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    f50 = load_regime(args.raw_dir, "F50")
    f5 = load_regime(args.raw_dir, "F5")
    f50_result, f50_folds, features = evaluate_same_regime(f50)
    f5_result, f5_folds, _ = evaluate_same_regime(f5)
    cross_regime, cross_threshold, _ = run_split(
        {key: value for key, value in f50.items() if key[1] != 5}, f50["H", 5], f5
    )
    report = {
        "source": "https://doi.org/10.34810/DATA2500",
        "scikit_learn_version": sklearn.__version__,
        "protocol": {
            "condition_labels": CONDITIONS,
            "temperature_available": False,
            "block_end_seconds": BLOCK_ENDS,
            "window_blocks": 2,
            "recording_score": "median of three overlapping 10-second window scores",
            "isolation_forest_parameters": FOREST_PARAMETERS,
            "isolation_forest_healthy_calibration_quantile": THRESHOLD_QUANTILE,
            "random_forest_parameters": CLASSIFIER_PARAMETERS,
            "random_forest_threshold": 0.5,
            "same_regime_folds": f50_folds,
            "f5_same_regime_folds": f5_folds,
            "cross_regime_train_repetitions": [1, 2, 3, 4],
            "cross_regime_calibration_repetition": 5,
            "cross_regime_isolation_threshold": cross_threshold,
        },
        "features": features,
        "input_sha256": {path.name: sha256(path) for path in sorted(args.raw_dir.glob("*.tab"))},
        "f50": f50_result,
        "f5": f5_result,
        "f50_to_f5": {"summary": summarize(cross_regime), "recordings": cross_regime},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, report)
    for test_name in ("f50", "f5", "f50_to_f5"):
        for model, metrics in report[test_name]["summary"].items():
            print(test_name, model, metrics["detected_faults"], "/", metrics["fault_recordings"],
                  "faux positifs", metrics["healthy_false_positives"], "/", metrics["healthy_recordings"])


if __name__ == "__main__":
    main()
