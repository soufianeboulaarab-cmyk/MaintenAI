import argparse
from pathlib import Path

import pandas as pd


def main():
    parser = argparse.ArgumentParser(description="Résumer la structure d’un CSV de télémétrie.")
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()

    try:
        data = pd.read_csv(args.csv)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Lecture impossible : {error}\n")

    print(f"Observations : {len(data)}")
    print(f"Variables : {len(data.columns)}")
    print(f"Lignes dupliquées : {int(data.duplicated().sum())}")
    print("\nProfil des colonnes")
    print(pd.DataFrame({"type": data.dtypes, "manquantes": data.isna().sum()}).to_string())
    numeric = data.select_dtypes(include="number")
    if not numeric.empty:
        print("\nRésumé numérique")
        print(numeric.describe().round(3).to_string())


if __name__ == "__main__":
    main()
