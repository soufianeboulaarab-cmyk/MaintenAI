import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import HuberRegressor

from app.schemas.failure import FailureInput
from app.services.machine_tool import MODEL_VERSION, MachineToolAnomaly

BLOCK = 200
DURATION = 20
AMPLITUDES = (1.5, -1.5, 2.5, -2.5, 4.0, -4.0, 1.5, -1.5, 2.5, -2.5)


def consecutive(exceedances):
    flags = np.asarray(exceedances, dtype=bool)
    return flags & np.r_[False, flags[:-1]]


def episodes(flags):
    return int(np.count_nonzero(flags & ~np.r_[False, flags[:-1]]))


def evaluate_simulated_sessions(detector):
    """Generate new synthetic sessions without using AI4I rows or fitted values."""
    results = []
    for session in range(24):
        rng = np.random.default_rng(4600 + session)
        speed = [1300, 1500, 1800][session % 3]
        load = [28, 40, 52][(session // 3) % 3]
        drift = [0, 1.5, -1.5, 2.5, -2.5, 4, -4, 0][session // 3]
        flags = []
        for i in range(120):
            rpm = speed + 25 * np.sin(i / 10) + rng.normal(0, 12)
            torque = load + 1.5 * np.cos(i / 13) + rng.normal(0, 0.6)
            air = 24 + 0.015 * i + rng.normal(0, 0.12)
            nominal_gap = 10 + 0.015 * (torque - 40) + 0.25 * np.sin(i / 24) + rng.normal(0, 0.7)
            process = air + nominal_gap + (drift if 50 <= i < 80 else 0)
            observation = FailureInput(productType="M", rotationalSpeedRpm=rpm, torqueNm=torque,
                                       toolWearMin=i * 0.2, airTemperatureC=air, processTemperatureC=process)
            flags.append(detector.predict(observation)["exceedsThreshold"])
        alerts = consecutive(flags)
        hits = np.flatnonzero(alerts[50:80]) if drift else []
        healthy_end = 50 if drift else len(alerts)
        results.append({
            "seed": 4600 + session, "nominal_rpm": speed, "nominal_torque_nm": load, "drift_c": drift,
            "healthy_rows": healthy_end, "healthy_alert_rows": int(alerts[:healthy_end].sum()),
            "healthy_alert_episodes": episodes(alerts[:healthy_end]),
            "first_detection_samples": int(hits[0]) if len(hits) else None,
        })
    return results


def train(source: Path, output: Path):
    data = pd.read_csv(source).sort_values("UDI")
    if not np.array_equal(data["UDI"].to_numpy(), np.arange(1, 10001)):
        raise ValueError("Le corpus AI4I complet et ordonné par UDI est requis.")
    healthy = ~data[["Machine failure", "TWF", "HDF", "PWF", "OSF", "RNF"]].astype(bool).any(axis=1).to_numpy()
    gap = (data["Process temperature [K]"] - data["Air temperature [K]"]).to_numpy()
    speed = (data["Rotational speed [rpm]"].to_numpy() - 1500) / 500
    load = (data["Torque [Nm]"].to_numpy() - 40) / 20
    features = np.column_stack([speed, load, speed * load])

    regressor = HuberRegressor().fit(features[:6000][healthy[:6000]], gap[:6000][healthy[:6000]])
    calibration = np.abs(gap[6000:8000] - regressor.predict(features[6000:8000]))
    threshold = float(np.quantile(calibration[healthy[6000:8000]], 0.99, method="higher"))
    output.mkdir(parents=True, exist_ok=True)
    artifact = output / "thermal-model.json"
    artifact.write_text(json.dumps({
        "version": MODEL_VERSION, "intercept": regressor.intercept_,
        "coefficients": regressor.coef_.tolist(), "thresholdC": threshold,
    }, indent=2) + "\n", encoding="utf-8")

    detector = MachineToolAnomaly(artifact)
    runs = []
    for index, drift in enumerate(AMPLITUDES):
        start = 8000 + index * BLOCK
        stop = start + BLOCK
        section = data.iloc[start:stop]
        normal = healthy[start:stop]
        candidates = [i for i in range(40, 140) if normal[i - 1:i + DURATION].all()]
        if not candidates:
            raise ValueError(f"Pas de fenêtre saine pour le bloc de test {index + 1}.")
        onset = candidates[0]
        injected = np.zeros(BLOCK, dtype=bool)
        injected[onset:onset + DURATION] = True
        baseline = []
        for values in section.to_dict("records"):
            observation = FailureInput(
                productType=values["Type"], airTemperatureC=values["Air temperature [K]"] - 273.15,
                processTemperatureC=values["Process temperature [K]"] - 273.15,
                rotationalSpeedRpm=values["Rotational speed [rpm]"], torqueNm=values["Torque [Nm]"],
                toolWearMin=values["Tool wear [min]"],
            )
            residual = detector.predict(observation)["residualC"]
            baseline.append(residual)
        baseline = np.asarray(baseline)
        untouched = consecutive(np.abs(baseline) > threshold)
        altered = consecutive(np.abs(baseline + injected * drift) > threshold)
        hits = np.flatnonzero(altered & injected)
        runs.append({
            "udi": [start + 1, stop], "drift_c": drift, "injection_udi": start + onset + 1,
            "healthy_rows": int(normal.sum()), "healthy_alert_rows": int(np.count_nonzero(untouched & normal)),
            "healthy_alert_episodes": episodes(untouched & normal),
            "injected_alert_rows": len(hits), "first_detection_samples": int(hits[0] - onset) if len(hits) else None,
        })
    report = {
        "version": MODEL_VERSION,
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "train_udi": [1, 6000], "calibration_udi": [6001, 8000], "test_udi": [8001, 10000],
        "training_healthy": int(healthy[:6000].sum()), "calibration_healthy": int(healthy[6000:8000].sum()),
        "threshold_c": threshold, "confirmation_samples": 2, "injected_rows_per_block": DURATION,
        "test_blocks": runs,
        "simulated_test_sessions": evaluate_simulated_sessions(detector),
    }
    (output / "test_evaluation.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", type=Path, default=Path("../datasets/raw/ai4i2020.csv"))
    parser.add_argument("--output", type=Path, default=Path("../datasets/processed/ai4i-thermal-anomaly-v1"))
    args = parser.parse_args()
    print(json.dumps(train(args.csv, args.output), indent=2))
