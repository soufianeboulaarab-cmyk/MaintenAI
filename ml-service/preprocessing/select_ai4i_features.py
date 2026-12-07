import argparse
from pathlib import Path

import pandas as pd


SOURCE_FEATURES = [
    "Type",
    "Air temperature [K]",
    "Process temperature [K]",
    "Rotational speed [rpm]",
    "Torque [Nm]",
    "Tool wear [min]",
]
CELSIUS_COLUMNS = {
    "Air temperature [K]": "Air temperature [°C]",
    "Process temperature [K]": "Process temperature [°C]",
}
TARGET = "Machine failure"
DATASETS = Path(__file__).resolve().parents[2] / "datasets"


def select_features(data: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    required = [*SOURCE_FEATURES, TARGET]
    missing = [column for column in required if column not in data.columns]
    if missing:
        raise ValueError(f"Colonnes AI4I manquantes : {', '.join(missing)}")

    selected = data.loc[:, required]
    if selected.empty or selected.isna().any().any():
        raise ValueError("Les colonnes sélectionnées doivent être complètes et non vides.")
    if not selected[TARGET].isin([0, 1]).all():
        raise ValueError("La cible Machine failure doit contenir uniquement 0 ou 1.")

    features = selected.loc[:, SOURCE_FEATURES].rename(columns=CELSIUS_COLUMNS)
    for column in CELSIUS_COLUMNS.values():
        features[column] = (pd.to_numeric(features[column]) - 273.15).round(2)

    return features, selected[TARGET]


def main():
    parser = argparse.ArgumentParser(description="Sélectionner les entrées et la cible d’AI4I.")
    parser.add_argument("--input", type=Path, default=DATASETS / "raw" / "ai4i2020.csv")
    parser.add_argument(
        "--output", type=Path, default=DATASETS / "processed" / "ai4i_selected.csv"
    )
    args = parser.parse_args()

    try:
        if args.input.resolve() == args.output.resolve():
            raise ValueError("La sortie doit être distincte du CSV source.")
        features, target = select_features(pd.read_csv(args.input))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        features.assign(**{TARGET: target}).to_csv(args.output, index=False)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Sélection impossible : {error}\n")

    print(f"{len(features)} observations, {len(features.columns)} entrées")
    print(f"Sans panne : {(target == 0).sum()} | Panne : {(target == 1).sum()}")
    print(f"CSV sélectionné : {args.output}")


if __name__ == "__main__":
    main()
