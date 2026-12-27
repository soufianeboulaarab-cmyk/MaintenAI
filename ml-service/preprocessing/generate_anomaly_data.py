import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from preprocessing.select_ai4i_features import DATASETS

CHANNELS = ["temperatureC", "vibrationMmS", "currentA", "rotationalSpeedRpm"]
CADENCE_SECONDS = 5
POINTS = 240
DEFAULT_OUTPUT = DATASETS / "raw" / "maintenai_anomaly_v1"
PLANS = {
    "train": (2101, {"normal": 40}),
    "validation": (2102, {"normal": 8, "overheating": 6, "vibration": 6, "current": 6}),
    "test": (2103, {"normal": 8, "overheating": 6, "vibration": 6, "current": 6}),
}
FAULTS = {
    "overheating": (0, 6.0, 18.0),
    "vibration": (1, 1.2, 4.0),
    "current": (2, 2.0, 7.0),
}


def make_session(rng, session_id, scenario):
    step = np.arange(POINTS)
    load = np.sin(2 * np.pi * step / rng.uniform(65, 145) + rng.uniform(0, 2 * np.pi))
    load += rng.uniform(0.15, 0.6) * (step >= rng.integers(40, 170))
    baseline = np.array([66.0, 2.7, 12.0, 1480.0]) + rng.normal(0, [1.7, 0.25, 0.65, 17])
    readings = baseline + load[:, None] * [2.3, 0.32, 1.1, 19]
    readings += rng.normal(0, [0.65, 0.18, 0.4, 5.0], (POINTS, len(CHANNELS)))
    labels = np.zeros(POINTS, dtype=int)
    if scenario != "normal":
        channel, low, high = FAULTS[scenario]
        start = int(rng.integers(65, 155))
        end = start + int(rng.integers(38, 70))
        ramp = np.linspace(0.2, 1.0, end - start)
        readings[start:end, channel] += rng.uniform(low, high) * ramp
        labels[start:end] = 1

    frame = pd.DataFrame(readings.round(4), columns=CHANNELS)
    frame.insert(0, "measuredAt", pd.date_range(
        "2026-01-01T00:00:00Z", periods=POINTS, freq=f"{CADENCE_SECONDS}s"
    ))
    frame.insert(0, "sessionId", session_id)
    frame["scenario"] = scenario
    frame["isAnomaly"] = labels
    return frame


def main():
    parser = argparse.ArgumentParser(description="Générer les scénarios synthétiques MaintenAI.")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    for split, (seed, scenarios) in PLANS.items():
        rng = np.random.default_rng(seed)
        sessions = [
            make_session(rng, f"{split}-{scenario}-{index:02}", scenario)
            for scenario, count in scenarios.items()
            for index in range(count)
        ]
        data = pd.concat(sessions, ignore_index=True)
        data.to_csv(args.output_dir / f"{split}.csv", index=False)
        print(f"{split}: {len(sessions)} sessions, {len(data)} mesures, {data.isAnomaly.sum()} points anormaux")
    (args.output_dir / "manifest.json").write_text(json.dumps({
        "source": "synthetic_maintenai_anomaly_v1",
        "cadence_seconds": CADENCE_SECONDS,
        "points_per_session": POINTS,
        "plans": {split: {"seed": seed, "sessions": scenarios} for split, (seed, scenarios) in PLANS.items()},
        "fault_amplitudes": {scenario: [low, high] for scenario, (_, low, high) in FAULTS.items()},
    }, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
