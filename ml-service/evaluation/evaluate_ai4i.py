import argparse
import hashlib
import json
from pathlib import Path

import joblib
import sklearn

from training.compare_ai4i import FOREST_VERSION
from training.improve_ai4i_forest import VERSION as FOREST_V2_VERSION
from training.train_ai4i import DATASETS, FEATURES, evaluate_scores, load_split


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Évaluer la forêt AI4I au seuil fixé sur la validation.")
    parser.add_argument("--splits-dir", type=Path, default=processed / "ai4i_splits")
    parser.add_argument("--version", choices=("v1", "v2"), default="v1")
    parser.add_argument("--comparison-dir", type=Path)
    args = parser.parse_args()

    version = FOREST_V2_VERSION if args.version == "v2" else FOREST_VERSION
    model_dir = args.comparison_dir or processed / (version if args.version == "v2" else "ai4i_comparison")
    comparison_path = model_dir / ("comparison.json" if args.version == "v2" else "validation_comparison.json")
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    recorded_version = comparison["model_version"] if args.version == "v2" else comparison["selected_model"]
    if recorded_version != version or comparison["features"] != FEATURES:
        parser.error("Le rapport de validation ne correspond pas à la forêt AI4I attendue.")
    if comparison["scikit_learn_version"] != sklearn.__version__:
        parser.error("Utiliser la version de scikit-learn enregistrée lors de la validation.")
    threshold = (
        comparison["candidate"]["threshold"] if args.version == "v2"
        else comparison["models"][FOREST_VERSION]["selected"]["threshold"]
    )
    test_x, test_y, test_hash = load_split(args.splits_dir / "test.csv")
    if test_hash in {comparison["train_sha256"], comparison["validation_sha256"]}:
        parser.error("Le fichier de test correspond à un lot déjà utilisé.")

    model_path = model_dir / f"{version}.joblib"
    with model_path.open("rb") as stream:
        model_hash = hashlib.file_digest(stream, "sha256").hexdigest()
        if args.version == "v2" and (
            comparison["model_sha256"] != model_hash or comparison["test"]["sha256"] != test_hash
        ):
            parser.error("Le modèle ou son lot de test ne correspondent pas au rapport v2.")
        stream.seek(0)
        model = joblib.load(stream)
    scores = model.predict_proba(test_x)[:, 1]
    report = {
        "model_version": version,
        "model_sha256": model_hash,
        "scikit_learn_version": sklearn.__version__,
        "features": FEATURES,
        "temperature_unit": comparison["temperature_unit"],
        "threshold": threshold,
        "threshold_source": comparison_path.name,
        "test": {
            "rows": len(test_y),
            "failures": int(test_y.sum()),
            "sha256": test_hash,
            "metrics": evaluate_scores(test_y, scores, threshold),
        },
    }
    output = model_dir / "test_evaluation.json"
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["test"], indent=2))


if __name__ == "__main__":
    main()
