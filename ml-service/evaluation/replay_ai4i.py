import argparse
import csv
from itertools import islice
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.schemas.failure import AI4I_COLUMNS, FailureInput, FailureResult

DEFAULT_CSV = Path(__file__).resolve().parents[2] / "datasets/processed/ai4i_splits/validation.csv"


def read_observation(path: Path, row_number: int) -> tuple[FailureInput, int]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source)
        required = {*AI4I_COLUMNS.values(), "Machine failure"}
        if not required.issubset(rows.fieldnames or []):
            raise ValueError("Utiliser un CSV AI4I préparé avec les deux températures en °C.")
        row = next(islice(rows, row_number - 1, row_number), None)
    if row is None:
        raise ValueError(f"L’observation {row_number} n’existe pas.")
    payload = FailureInput.model_validate({
        field: row[column] if field == "productType" else float(row[column])
        for field, column in AI4I_COLUMNS.items()
    })
    expected = int(row["Machine failure"])
    if expected not in (0, 1):
        raise ValueError("La classe observée doit être 0 ou 1.")
    return payload, expected


def main():
    parser = argparse.ArgumentParser(description="Rejouer une observation préparée d’AI4I dans FastAPI.")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--row", type=int, default=1, help="Numéro de l’observation, à partir de 1.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    if args.row < 1:
        parser.error("--row doit être supérieur ou égal à 1.")

    try:
        payload, expected = read_observation(args.csv, args.row)
        request = Request(
            args.base_url.rstrip("/") + "/predict/failure",
            data=payload.model_dump_json().encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=10) as response:
            prediction = FailureResult.model_validate_json(response.read())
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        parser.exit(1, f"FastAPI a répondu HTTP {error.code} : {details}\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Rejeu impossible : {error}\n")

    print(json.dumps({
        "observation": args.row,
        "input": payload.model_dump(),
        "observedClass": expected,
        "prediction": prediction.model_dump(),
    }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
