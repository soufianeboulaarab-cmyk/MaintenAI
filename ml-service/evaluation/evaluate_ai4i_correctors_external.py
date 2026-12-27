import argparse
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn

from evaluation.ai4i_alert_interventions import (
    choose_interventions, fit_corrector, intervention_inputs, intervention_results,
)
from evaluation.compare_ai4i_specialists import specialist_development_splits
from evaluation.evaluate_ai4i_external import external_split
from evaluation.evaluate_frozen_anomalies import sha256, write_json
from evaluation.figshare_added_alerts import analyze_added_alerts
from preprocessing.select_ai4i_features import select_features
from training.improve_ai4i_forest import VERSION
from training.train_ai4i import DATASETS, load_split


FIGSHARE_SOURCE = "https://doi.org/10.6084/m9.figshare.32946731.v1"
FIGSHARE_COLUMNS = {
    "Product_Quality_Type": "Type",
    "Air_Temp_K": "Air temperature [K]",
    "Process_Temp_K": "Process temperature [K]",
    "Rotational_Speed_rpm": "Rotational speed [rpm]",
    "Torque_Nm": "Torque [Nm]",
    "Tool_Wear_min": "Tool wear [min]",
    "Machine_Failure": "Machine failure",
}


def load_verified_artifact(path, expected_digest):
    if sha256(path) != expected_digest:
        raise ValueError(f"Empreinte inattendue pour {path.name}.")
    return joblib.load(path)


def matching_inputs(features, known):
    return pd.MultiIndex.from_frame(features).isin(pd.MultiIndex.from_frame(known.drop_duplicates()))


def stored_cuts(report, name):
    return {key: report["analyses"][name][key] for key in ("rescue_threshold", "veto_threshold")}


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Tester les deux correcteurs figés sur le CSV public Figshare.")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--previous-kaggle", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--recalibrate-unweighted", action="store_true")
    mode.add_argument("--analyze-added-alerts", action="store_true")
    args = parser.parse_args()

    v2_dir = processed / VERSION
    specialists_dir = processed / "ai4i-random-forest-specialists"
    correctors_dir = processed / "ai4i-alert-interventions"
    training = json.loads((v2_dir / "comparison.json").read_text(encoding="utf-8"))
    specialists_report = json.loads((specialists_dir / "comparison.json").read_text(encoding="utf-8"))
    frozen = json.loads((correctors_dir / "comparison.json").read_text(encoding="utf-8"))
    previous_digest = sha256(args.previous_kaggle)
    if (
        previous_digest != frozen["input_sha256"]
        or sklearn.__version__ != frozen["scikit_learn_version"]
        or training["model_sha256"] != frozen["model_sha256"]
        or specialists_report["artifact_sha256"] != frozen["reference_artifact_sha256"]
    ):
        parser.error("Les sources historiques ou les modèles ne correspondent pas au rapport figé.")
    v2 = load_verified_artifact(v2_dir / f"{VERSION}.joblib", training["model_sha256"])
    specialists = load_verified_artifact(specialists_dir / specialists_report["artifact"], specialists_report["artifact_sha256"])
    known_splits = []
    for split, expected in (
        ("train", training["train_sha256"]),
        ("validation", training["validation_sha256"]),
        ("test", training["test"]["sha256"]),
    ):
        features, _, digest = load_split(processed / "ai4i_splits" / f"{split}.csv")
        if digest != expected:
            parser.error(f"Le lot AI4I {split} a changé.")
        known_splits.append(features)
    known_ai4i = pd.concat(known_splits)
    kaggle, kaggle_y = select_features(pd.read_csv(args.previous_kaggle))
    unweighted_cuts = stored_cuts(frozen, "unweighted")
    reference_threshold = specialists["combination"]["threshold"]

    raw = pd.read_csv(args.input, sep=";").rename(columns=FIGSHARE_COLUMNS)
    raw["Type"] = raw["Type"].map({0: "L", 1: "M", 2: "H"})
    features, target = select_features(raw)
    ai4i_overlap = matching_inputs(features, known_ai4i)
    kaggle_overlap = matching_inputs(features, kaggle)
    new_rows = ~(ai4i_overlap | kaggle_overlap)
    features, target = features.loc[new_rows], target.loc[new_rows]
    if set(target.unique()) != {0, 1}:
        parser.error("Le lot inédit doit inclure les deux classes.")

    annotated, reference_score = intervention_inputs(features, v2.predict_proba(features)[:, 1], specialists)
    baseline = reference_score >= reference_threshold
    actual = target.eq(1).to_numpy()
    if args.recalibrate_unweighted or args.analyze_added_alerts:
        previous_path = args.output_dir / "figshare_correctors_comparison.json"
        previous = json.loads(previous_path.read_text(encoding="utf-8"))
        if (
            previous["input_sha256"] != sha256(args.input)
            or previous["model_sha256"] != training["model_sha256"]
            or previous["reference_sha256"] != specialists_report["artifact_sha256"]
            or previous["test_rows"] != len(target)
        ):
            parser.error("Le lot Figshare ou les modèles ne correspondent pas au test précédent.")
        bundle = load_verified_artifact(
            args.output_dir / "ai4i-alert-interventions-unweighted.joblib", previous["reproduced_unweighted_sha256"]
        )
        if bundle["cuts"] != unweighted_cuts:
            parser.error("Les seuils historiques du correcteur non pondéré ont changé.")
        score = bundle["corrector"].predict_proba(annotated)[:, 1]
        calibration, test, _ = external_split(features, target)
        if args.analyze_added_alerts:
            analysis = {
                "source": FIGSHARE_SOURCE,
                "input_sha256": previous["input_sha256"],
                "corrector_sha256": previous["reproduced_unweighted_sha256"],
                "reference_sha256": previous["reference_sha256"],
                "kaggle_thresholds": unweighted_cuts,
                "test_row_index_sha256": hashlib.sha256(
                    np.asarray(features.index[test], dtype="<i8").tobytes()
                ).hexdigest(),
                **analyze_added_alerts(annotated, actual, baseline, score, unweighted_cuts, calibration, test),
            }
            write_json(args.output_dir / "figshare_added_alerts_analysis.json", analysis)
            print(json.dumps({"guard": analysis["guard"], "test": analysis["test"]}, ensure_ascii=False, indent=2))
            return
        cuts = choose_interventions(actual[calibration], baseline[calibration], score[calibration])
        print(f"Seuils Figshare figés avant le test : {cuts}", flush=True)
        result = {
            "source": FIGSHARE_SOURCE,
            "input_sha256": previous["input_sha256"],
            "corrector_sha256": previous["reproduced_unweighted_sha256"],
            "reference_sha256": previous["reference_sha256"],
            "rows_excluded": int((~new_rows).sum()),
            "reference_threshold": reference_threshold,
            "kaggle_thresholds": unweighted_cuts,
            "figshare_thresholds": cuts,
            "calibration": {
                "rows": len(calibration),
                "fault_rows": int(actual[calibration].sum()),
                **intervention_results(actual[calibration], baseline[calibration], score[calibration], cuts),
            },
            "test": {
                "rows": len(test),
                "fault_rows": int(actual[test].sum()),
                "row_index_sha256": hashlib.sha256(
                    np.asarray(features.index[test], dtype="<i8").tobytes()
                ).hexdigest(),
                **intervention_results(actual[test], baseline[test], score[test], cuts),
                "historical_kaggle_thresholds": intervention_results(
                    actual[test], baseline[test], score[test], unweighted_cuts
                )["combined"],
            },
        }
        write_json(args.output_dir / "figshare_unweighted_threshold_calibration.json", result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    weighted = load_verified_artifact(correctors_dir / frozen["artifact"], frozen["artifact_sha256"])
    weighted_cuts = stored_cuts(frozen, "hard_negative_weighting")
    if weighted["cuts"] != weighted_cuts:
        parser.error("Les seuils du correcteur pondéré diffèrent du rapport figé.")
    previous_overlap = matching_inputs(kaggle, known_ai4i)
    old_x, old_y = kaggle.loc[~previous_overlap], kaggle_y.loc[~previous_overlap]
    old_annotated, old_reference_score = intervention_inputs(old_x, v2.predict_proba(old_x)[:, 1], specialists)
    old_actual = old_y.eq(1).to_numpy()
    development, reserved, _ = external_split(old_x, old_y)
    if hashlib.sha256(np.asarray(old_x.index[reserved], dtype="<i8").tobytes()).hexdigest() != frozen["test_row_index_sha256"]:
        parser.error("La reconstruction a produit un découpage Kaggle différent.")
    _, train, validation = specialist_development_splits(old_x, old_actual, development)
    unweighted = fit_corrector(old_annotated, old_actual, train, np.ones(len(train)))
    for split, indices in (("validation", validation), ("test", reserved)):
        reconstructed = intervention_results(
            old_actual[indices], old_reference_score[indices] >= reference_threshold,
            unweighted.predict_proba(old_annotated.iloc[indices])[:, 1], unweighted_cuts,
        )
        if reconstructed != frozen["analyses"]["unweighted"][split]:
            parser.error(f"Les prédictions du correcteur non pondéré sur {split} diffèrent du rapport précédent.")
    print("Correcteur non pondéré reproduit sur Kaggle; seuils historiques vérifiés.", flush=True)

    analyses = {}
    for name, model, cuts in (
        ("unweighted", unweighted, unweighted_cuts),
        ("hard_negative_weighting", weighted["corrector"], weighted_cuts),
    ):
        analyses[name] = {
            "cuts": cuts,
            **intervention_results(actual, baseline, model.predict_proba(annotated)[:, 1], cuts),
        }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    unweighted_path = args.output_dir / "ai4i-alert-interventions-unweighted.joblib"
    joblib.dump({"corrector": unweighted, "cuts": unweighted_cuts}, unweighted_path)
    result = {
        "source": FIGSHARE_SOURCE,
        "input_sha256": sha256(args.input),
        "model_sha256": training["model_sha256"],
        "reference_sha256": specialists_report["artifact_sha256"],
        "weighted_sha256": frozen["artifact_sha256"],
        "reproduced_unweighted_sha256": sha256(unweighted_path),
        "source_rows": len(raw),
        "rows_matching_ai4i": int(ai4i_overlap.sum()),
        "rows_matching_kaggle": int(kaggle_overlap.sum()),
        "rows_excluded": int((~new_rows).sum()),
        "test_rows": len(target),
        "fault_rows": int(actual.sum()),
        "healthy_rows": int((~actual).sum()),
        "reference_threshold": reference_threshold,
        "threshold_calibration_source": "historical Kaggle comparison",
        "analyses": analyses,
    }
    write_json(args.output_dir / "figshare_correctors_comparison.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
