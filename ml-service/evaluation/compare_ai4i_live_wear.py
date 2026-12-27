"""Benchmark both CNC decisions on the dashboard's seeded observation stream."""

import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

from app.schemas.failure import AI4I_COLUMNS
from app.services.ai4i_wear import DelayedWearModel, finalize
from app.services.failure import FailureModel
from training.train_ai4i import DATASETS

DASHBOARD_GENERATOR = """
const [sampleUrl, scenarioUrl, rowCountText, offsetText] = process.argv.slice(1);
const { createAi4iSimulator } = await import(sampleUrl);
const { createMachineToolScenario } = await import(scenarioUrl);
function seeded(seed) {
  return () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
}
const rows = Number(rowCountText);
const offset = Number(offsetText);
const samples = {};
for (const [label, seed] of [["Tour CNC", 2701], ["Fraiseuse CNC", 2702]]) {
  const random = seeded(seed + offset);
  const simulate = createAi4iSimulator(random);
  const scenario = createMachineToolScenario(null, random);
  samples[label] = Array.from({length: rows}, () => simulate(scenario().thermalDriftC));
}
process.stdout.write(JSON.stringify(samples));
"""


def compare_stream(samples, baseline, candidate):
    frame = pd.DataFrame([sample["observation"] for sample in samples]).rename(columns=AI4I_COLUMNS)
    v2_scores = baseline.pipeline.predict_proba(frame)[:, 1]
    immediate, eligible = candidate.score_steps(frame, v2_scores)
    age = frame["Tool wear [min]"].to_numpy()
    reset = age[1:] < age[:-1]
    actual = np.array([sample["simulatedFailure"] for sample in samples[:-1]], dtype=bool)
    wear = np.array([sample["toolWearFailure"] for sample in samples[:-1]], dtype=bool)
    marked_replacements = np.array([sample["toolReplaced"] for sample in samples[1:]], dtype=bool)
    if not np.array_equal(reset, marked_replacements) or not np.all(reset[wear]):
        raise ValueError("Les fins de vie et remises à zéro du flux ne sont pas alignées.")
    if not np.all(age[1:][reset] == 0) or not np.isin(np.diff(age)[~reset], [2, 3, 5]).all():
        raise ValueError("L’usure ne suit pas les incréments attendus.")
    result, rescued_at_reset = map(np.array, zip(*(
        finalize(instant, can_rescue, previous, current)
        for instant, can_rescue, previous, current in zip(immediate, eligible, age[:-1], age[1:])
    )))
    v2 = v2_scores[:-1] >= baseline.threshold

    def metrics(decisions):
        return {
            "detected": int((actual & decisions).sum()),
            "missed": int((actual & ~decisions).sum()),
            "false_alerts": int((~actual & decisions).sum()),
            "wear_detected": int((wear & decisions).sum()),
        }

    return {
        "observations_compared": len(actual), "pending_last_observation": 1,
        "replacements": int(reset.sum()), "wear_failures": int(wear.sum()),
        "v2": metrics(v2), "delayed": metrics(result),
        "detected_gained": int((actual & result & ~v2).sum()),
        "detected_lost": int((actual & ~result & v2).sum()),
        "wear_gained": int((wear & result & ~v2).sum()),
        "wear_lost": int((wear & ~result & v2).sum()),
        "wear_detected_at_reset": int((wear & rescued_at_reset).sum()),
    }


def generate_streams(rows, seed_offset=0):
    frontend = DATASETS.parent / "frontend" / "src" / "services"
    raw = subprocess.check_output([
        "node", "--input-type=module", "--eval", DASHBOARD_GENERATOR,
        (frontend / "simulateAi4i.ts").as_uri(), (frontend / "machineToolScenario.ts").as_uri(), str(rows + 1),
        str(seed_offset),
    ], text=True, encoding="utf-8")
    return json.loads(raw)


def main(rows, output):
    processed = DATASETS / "processed"
    baseline = FailureModel(processed / "ai4i-random-forest-v2")
    candidate = DelayedWearModel(processed / "ai4i-wear-rescue", baseline.sha256)
    report = {name: compare_stream(samples, baseline, candidate) for name, samples in generate_streams(rows).items()}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=10000)
    parser.add_argument("--output", type=Path, default=DATASETS / "processed" / "ai4i-wear-rescue" / "simulation_comparison.json")
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows doit être positif.")
    main(args.rows, args.output)
