import argparse
import csv
import json
from pathlib import Path
import shutil

from evaluation.evaluate_nln_emp_motor4 import file_hash, load_condition, write_json

# Each section has one observation every two simulated seconds.
SECTIONS = (
    ("reference", "healthy", 32, 30),
    ("normal", "healthy", 32, 10),
    ("valve", "healthy", 28, 16),
    ("recovery", "healthy", 32, 14),
    ("unbalance", "unbalance", 32, 16),
    ("recovery", "healthy", 32, 12),
    ("cavitation", "cavitation", 26, 16),
    ("recovery", "healthy", 32, 12),
)


def main():
    parser = argparse.ArgumentParser(description="Préparer un rejeu Motor 4 à partir des essais réservés.")
    for name in ("raw", "manifest", "trained", "output"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    args = parser.parse_args()
    model = args.trained / "random-forest.joblib"
    report = args.trained / "training.json"
    training = json.loads(report.read_text(encoding="utf-8"))
    if training["manifest_sha256"] != file_hash(args.manifest) or training["model_sha256"] != file_hash(model):
        raise ValueError("Le modèle ou le manifeste a changé.")

    with args.manifest.open(encoding="utf-8-sig", newline="") as source:
        heldout = {row["label"]: row for row in csv.DictReader(source) if row["partition"] == "test"}
    features = {}
    for state, row in heldout.items():
        frame, _ = load_condition(args.raw, row)
        if list(frame.columns) != training["features"]:
            raise ValueError(f"Variables incompatibles pour {row['case']}.")
        features[state] = iter(frame.to_numpy().tolist())

    observations = [
        {
            "phase": phase,
            "referenceCondition": state,
            "sourceCase": heldout[state]["case"],
            "flowLMin": flow,
            "features": next(features[state]),
        }
        for phase, state, flow, count in SECTIONS
        for _ in range(count)
    ]
    args.output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(model, args.output / model.name)
    shutil.copyfile(report, args.output / report.name)
    write_json(args.output / "replay.json", {
        "model_sha256": training["model_sha256"],
        "sample_period_seconds": training["window_seconds"],
        "observations": observations,
    })


if __name__ == "__main__":
    main()
