import argparse
import hashlib
import json
from io import BytesIO
from pathlib import Path

import pandas as pd

from select_ai4i_features import CELSIUS_COLUMNS, DATASETS, SOURCE_FEATURES, TARGET


def main():
    parser = argparse.ArgumentParser(description="Découper AI4I dans l’ordre du CSV source.")
    parser.add_argument("--input", type=Path, default=DATASETS / "processed" / "ai4i_selected.csv")
    parser.add_argument("--output-dir", type=Path, default=DATASETS / "processed" / "ai4i_splits")
    args = parser.parse_args()

    try:
        source = args.input.read_bytes()
        data = pd.read_csv(BytesIO(source))
        expected = [*(CELSIUS_COLUMNS.get(column, column) for column in SOURCE_FEATURES), TARGET]
        if list(data.columns) != expected or not data[TARGET].isin([0, 1]).all():
            raise ValueError("Utiliser le CSV AI4I sélectionné, avec ses températures en °C et sa cible binaire.")

        train_end = len(data) * 60 // 100
        validation_end = len(data) * 80 // 100
        ranges = {
            "train": (0, train_end),
            "validation": (train_end, validation_end),
            "test": (validation_end, len(data)),
        }
        manifest = {
            "strategy": "source_order_60_20_20",
            "input_sha256": hashlib.sha256(source).hexdigest(),
            "splits": {},
        }
        for name, (start, end) in ranges.items():
            counts = data.iloc[start:end][TARGET].value_counts()
            if set(counts.index) != {0, 1}:
                raise ValueError(f"Le lot {name} doit contenir les deux classes.")
            if (args.output_dir / f"{name}.csv").resolve() == args.input.resolve():
                raise ValueError("Les fichiers de sortie doivent être distincts du CSV source.")
            manifest["splits"][name] = {
                "start_inclusive": start,
                "end_exclusive": end,
                "rows": end - start,
                "no_failure": int(counts[0]),
                "failure": int(counts[1]),
            }

        args.output_dir.mkdir(parents=True, exist_ok=True)
        for name, (start, end) in ranges.items():
            data.iloc[start:end].to_csv(args.output_dir / f"{name}.csv", index=False)
        (args.output_dir / "split_manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
    except (OSError, ValueError) as error:
        parser.exit(2, f"Découpage impossible : {error}\n")

    for name, stats in manifest["splits"].items():
        print(f"{name}: {stats['rows']} lignes, {stats['failure']} pannes")


if __name__ == "__main__":
    main()
