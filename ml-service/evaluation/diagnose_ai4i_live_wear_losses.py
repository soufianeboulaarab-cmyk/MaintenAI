"""Explain regressions against V2 and test two safeguards on the CNC simulator."""

import json
from collections import Counter

import numpy as np
import pandas as pd

from app.schemas.failure import AI4I_COLUMNS
from app.services.ai4i_wear import (
    GUARDED_VERSION, OVERSTRAIN_LIMIT, POWER_MAX_W, POWER_MIN_W, DelayedWearModel, WEAR, finalize, reference_scores,
)
from app.services.failure import FailureModel
from evaluation.compare_ai4i_live_wear import generate_streams
from preprocessing.ai4i_derived_features import FULL_FEATURES, add_ai4i_features
from training.train_ai4i import DATASETS

ROWS = 10_000


def compare(samples, baseline, candidate):
    frame = pd.DataFrame([sample["observation"] for sample in samples]).rename(columns=AI4I_COLUMNS)
    v2_score = baseline.pipeline.predict_proba(frame)[:-1, 1]
    features = frame.iloc[:-1]
    immediate, eligible = candidate.score_steps(features, v2_score)
    ages = frame[WEAR].to_numpy()
    reset = ages[1:] < ages[:-1]
    delayed = np.array([
        finalize(now, at_reset, previous, current)[0]
        for now, at_reset, previous, current in zip(immediate, eligible, ages[:-1], ages[1:])
    ])
    v2 = v2_score >= baseline.threshold
    actual = np.array([sample["simulatedFailure"] for sample in samples[:-1]], dtype=bool)
    wear_failure = np.array([sample["toolWearFailure"] for sample in samples[:-1]], dtype=bool)

    derived = add_ai4i_features(features, FULL_FEATURES)
    power = derived["mechanicalPowerW"].to_numpy()
    low_power, high_power = power < POWER_MIN_W, power > POWER_MAX_W
    strain = derived["wearTimesTorque"].to_numpy()
    overload = strain > features["Type"].map(OVERSTRAIN_LIMIT).to_numpy()
    heat_dissipation = ((derived["temperatureDeltaC"].round(2) < 8.6)
                        & (features["Rotational speed [rpm]"] < 1380)).to_numpy()
    guarded, guard_eligible, _ = candidate.score_with_physical_guard(features, v2_score, baseline.threshold)
    physical = np.array([
        finalize(now, at_reset, previous, current)[0]
        for now, at_reset, previous, current in zip(guarded, guard_eligible, ages[:-1], ages[1:])
    ])
    physical_and_reset = physical | (v2 & reset)
    lost = actual & v2 & ~delayed
    reference, specialist = reference_scores(features, v2_score, candidate.reference)
    causes = {"puissance basse": low_power, "puissance haute": high_power, "surcharge": overload,
              "usure de l’outil": wear_failure, "dissipation thermique": heat_dissipation}

    def metrics(decisions):
        return {
            "detected": int((actual & decisions).sum()),
            "missed": int((actual & ~decisions).sum()),
            "false_alerts": int((~actual & decisions).sum()),
            "wear_detected": int((wear_failure & decisions).sum()),
            "previous_losses_recovered": int((lost & decisions).sum()),
            "new_false_alerts_vs_delayed": int((~actual & decisions & ~delayed).sum()),
        }

    cases = []
    for index in np.flatnonzero(lost):
        cases.append({
            "step": int(index),
            "types": [name for name, mask in causes.items() if mask[index]] or ["panne non expliquée"],
            "power_w": round(float(power[index]), 3),
            "wear_times_torque": round(float(strain[index]), 3),
            "wear_min": int(ages[index]), "next_wear_min": int(ages[index + 1]),
            "v2_score": float(v2_score[index]), "reference_score": float(reference[index]),
            "physical_specialist_score": float(specialist[index]), "eligible_at_reset": bool(eligible[index]),
            "recovered_by_physical_rule": bool(physical[index]),
        })
    return {
        "observations": len(actual), "failures": int(actual.sum()), "wear_failures": int(wear_failure.sum()),
        "v2": metrics(v2), "delayed": metrics(delayed),
        "physical_rule": metrics(physical), "physical_and_reset_rule": metrics(physical_and_reset),
        "losses_by_type": dict(Counter(cause for case in cases for cause in case["types"])),
        "lost_cases": cases,
    }


def main():
    processed = DATASETS / "processed"
    baseline = FailureModel(processed / "ai4i-random-forest-v2")
    candidate = DelayedWearModel(processed / "ai4i-wear-rescue", baseline.sha256)
    report = {"v2_threshold": baseline.threshold, "guarded_version": GUARDED_VERSION, "physical_limits": {
        "power_w": [POWER_MIN_W, POWER_MAX_W], "wear_times_torque": OVERSTRAIN_LIMIT,
    }}
    for label, offset in (("original", 0), ("control_1", 400), ("control_2", 1000)):
        streams = generate_streams(ROWS, seed_offset=offset)
        report[label] = {"seed_offset": offset, "machines": {
            name: compare(samples, baseline, candidate) for name, samples in streams.items()
        }}
    target = processed / "ai4i-wear-rescue" / "simulation_loss_analysis.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(target)


if __name__ == "__main__":
    main()
