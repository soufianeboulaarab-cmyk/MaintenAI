import argparse
import hashlib
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

SOURCE = "https://archive.ics.uci.edu/static/public/601/ai4i+2020+predictive+maintenance+dataset.zip"
MEMBER = "ai4i2020.csv"
DEFAULT_DESTINATION = Path(__file__).resolve().parents[2] / "datasets" / "raw" / MEMBER


def main():
    parser = argparse.ArgumentParser(description="Télécharger le CSV AI4I depuis UCI.")
    parser.add_argument("--output", type=Path, default=DEFAULT_DESTINATION)
    args = parser.parse_args()

    if not args.output.exists():
        with urlopen(SOURCE, timeout=30) as response:
            archive = response.read()
        with ZipFile(BytesIO(archive)) as source:
            contents = source.read(MEMBER)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("xb") as destination:
            destination.write(contents)

    print(f"Fichier : {args.output}")
    print(f"SHA-256 : {hashlib.sha256(args.output.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
