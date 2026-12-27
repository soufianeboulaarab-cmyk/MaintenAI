import argparse
import json
from pathlib import Path

import pandas as pd
import sklearn

from evaluation.ai4i_alert_interventions import intervention_inputs, results
from evaluation.evaluate_ai4i_correctors_external import load_verified_artifact, stored_cuts
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from evaluation.figshare_added_alerts import guard_mask
from preprocessing.ai4i_derived_features import FULL_FEATURES, add_ai4i_features
from preprocessing.select_ai4i_features import select_features
from training.improve_ai4i_forest import VERSION
from training.train_ai4i import DATASETS


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Tester la combinaison AI4I complète sur le lot réservé du benchmark multisource.")
    parser.add_argument("--output", type=Path, default=processed / "ai4i-alert-interventions" / "full_stack_holdout.json")
    args = parser.parse_args()

    v2_dir = processed / VERSION
    specialists_dir = processed / "ai4i-random-forest-specialists"
    interventions_dir = processed / "ai4i-alert-interventions"
    figshare_dir = interventions_dir / "figshare"
    test_dir = processed / "ai4i-random-forest-multisource"
    v2_report = json.loads((v2_dir / "comparison.json").read_text(encoding="utf-8"))
    specialists_report = json.loads((specialists_dir / "comparison.json").read_text(encoding="utf-8"))
    interventions_report = json.loads((interventions_dir / "comparison.json").read_text(encoding="utf-8"))
    guard_report = json.loads((figshare_dir / "figshare_added_alerts_analysis.json").read_text(encoding="utf-8"))
    multisource_report = json.loads((test_dir / "comparison.json").read_text(encoding="utf-8"))
    test_path = test_dir / "synthetic_holdout.csv"
    test_hash = sha256(test_path)
    cuts = stored_cuts(interventions_report, "unweighted")
    guard = guard_report["guard"]
    if (
        sklearn.__version__ != v2_report["scikit_learn_version"]
        or test_hash != multisource_report["test"]["sha256"]
        or v2_report["model_sha256"] != multisource_report["v2_model_sha256"]
        or v2_report["model_sha256"] != specialists_report["model_sha256"]
        or guard_report["reference_sha256"] != specialists_report["artifact_sha256"]
        or guard_report["kaggle_thresholds"] != cuts
        or guard is None
    ):
        parser.error("Le lot ou les réglages ne correspondent pas aux rapports de référence.")
    v2 = load_verified_artifact(v2_dir / f"{VERSION}.joblib", v2_report["model_sha256"])
    specialists = load_verified_artifact(specialists_dir / specialists_report["artifact"], specialists_report["artifact_sha256"])
    corrector = load_verified_artifact(
        figshare_dir / "ai4i-alert-interventions-unweighted.joblib", guard_report["corrector_sha256"]
    )
    if corrector["cuts"] != cuts:
        parser.error("Le correcteur chargé ne contient pas les seuils Kaggle attendus.")

    features, target = select_features(pd.read_csv(test_path))
    actual = target.eq(1).to_numpy()
    v2_score = v2.predict_proba(features)[:, 1]
    v2_alert = v2_score >= v2_report["candidate"]["threshold"]
    annotated, reference_score = intervention_inputs(features, v2_score, specialists)
    specialist_threshold = specialists["combination"]["threshold"]
    specialist_alert = reference_score >= specialist_threshold
    score = corrector["corrector"].predict_proba(annotated)[:, 1]
    rescued = ~specialist_alert & (score >= cuts["rescue_threshold"])
    kept = specialist_alert & (score >= cuts["veto_threshold"])
    allowed = guard_mask(add_ai4i_features(annotated, FULL_FEATURES), guard)
    configurations = {
        "v2": v2_alert,
        "v2_specialists": specialist_alert,
        "unweighted_corrector": kept | rescued,
        "unweighted_corrector_with_wear_filter": kept | (rescued & allowed),
    }
    result = {
        "test_sha256": test_hash,
        "test_generator": multisource_report["test"]["generator_reference"],
        "rows": len(target),
        "fault_rows": int(actual.sum()),
        "healthy_rows": int((~actual).sum()),
        "v2_threshold": v2_report["candidate"]["threshold"],
        "specialists_threshold": specialist_threshold,
        "corrector_thresholds": cuts,
        "wear_filter": guard,
        "compared_against": "v2_specialists for recovered/lost failures",
        "configurations": {name: results(actual, specialist_alert, alarm) for name, alarm in configurations.items()},
        "effect_of_wear_filter": {
            "false_alerts_removed": int((~actual & rescued & ~allowed).sum()),
            "recovered_failures_lost": int((actual & rescued & ~allowed).sum()),
        },
    }
    if result["configurations"]["v2"]["detected"] != multisource_report["test"]["v2"]["faults_detected"]:
        parser.error("La v2 ne reproduit pas le résultat de référence sur le lot réservé.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
