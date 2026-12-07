import argparse
import hashlib
import json
from pathlib import Path

import joblib
import sklearn

from training.compare_ai4i import FOREST_VERSION
from training.train_ai4i import DATASETS, FEATURES, evaluate_scores, load_split


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Évaluer la forêt AI4I au seuil fixé sur la validation.")
    parser.add_argument("--splits-dir", type=Path, default=processed / "ai4i_splits")
    parser.add_argument("--comparison-dir", type=Path, default=processed / "ai4i_comparison")
    args = parser.parse_args()

    comparison_path = args.comparison_dir / "validation_comparison.json"
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    if comparison["selected_model"] != FOREST_VERSION or comparison["features"] != FEATURES:
        parser.error("Le rapport de validation ne correspond pas à la forêt AI4I attendue.")
    if comparison["scikit_learn_version"] != sklearn.__version__:
        parser.error("Utiliser la version de scikit-learn enregistrée lors de la validation.")
    threshold = comparison["models"][FOREST_VERSION]["selected"]["threshold"]
    model_path = args.comparison_dir / f"{FOREST_VERSION}.joblib"
    model = joblib.load(model_path)
    test_x, test_y, test_hash = load_split(args.splits_dir / "test.csv")
    if test_hash in {comparison["train_sha256"], comparison["validation_sha256"]}:
        parser.error("Le fichier de test correspond à un lot déjà utilisé.")

    scores = model.predict_proba(test_x)[:, 1]
    report = {
        "model_version": FOREST_VERSION,
        "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
        "scikit_learn_version": sklearn.__version__,
        "features": FEATURES,
        "temperature_unit": comparison["temperature_unit"],
        "threshold": threshold,
        "threshold_source": "validation_comparison.json",
        "test": {
            "rows": len(test_y),
            "failures": int(test_y.sum()),
            "sha256": test_hash,
            "metrics": evaluate_scores(test_y, scores, threshold),
        },
    }
    output = args.comparison_dir / "test_evaluation.json"
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["test"], indent=2))


if __name__ == "__main__":
    main()
