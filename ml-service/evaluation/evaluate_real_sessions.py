import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from evaluation.compare_specialized_anomalies import CURRENT_VERSION, DATASETS, REFERENCE_POINTS, SCENARIOS, VERSION
from evaluation.evaluate_frozen_anomalies import evaluate_windows, sha256, write_json
from preprocessing.generate_anomaly_data import CADENCE_SECONDS, CHANNELS
from training.train_anomaly import WINDOW, load_windows

MEASUREMENT_COLUMNS = ["sessionId", "machineId", "measuredAt", *CHANNELS]
ANNOTATION_COLUMNS = ["sessionId", "startAt", "endAt", "condition", "evidence"]
MINIMUM_NORMAL_POINTS = REFERENCE_POINTS + 2 * WINDOW + 1


def read_csv(path, columns):
    rows = pd.read_csv(path, dtype="string")
    if not set(columns).issubset(rows.columns):
        raise ValueError(f"Colonnes manquantes dans {path.name} : {', '.join(sorted(set(columns) - set(rows.columns)))}.")
    rows = rows[columns].apply(lambda column: column.str.strip())
    if rows.empty or rows.isna().any().any() or rows.eq("").any().any():
        raise ValueError(f"Les champs de {path.name} doivent être renseignés.")
    return rows


def parse_time(values):
    if not values.str.contains(r"(?:Z|[+-][0-9]{2}:[0-9]{2})$", regex=True).all():
        raise ValueError("Chaque horodatage doit porter son fuseau, par exemple 2026-12-12T09:00:00Z.")
    return pd.to_datetime(values, utc=True, format="ISO8601")


def annotate(measurements_path, annotations_path):
    measurements = read_csv(measurements_path, MEASUREMENT_COLUMNS)
    annotations = read_csv(annotations_path, ANNOTATION_COLUMNS)
    measurements["measuredAt"] = parse_time(measurements["measuredAt"])
    annotations["startAt"] = parse_time(annotations["startAt"])
    annotations["endAt"] = parse_time(annotations["endAt"])
    measurements[CHANNELS] = measurements[CHANNELS].apply(pd.to_numeric)
    if not np.isfinite(measurements[CHANNELS].to_numpy(dtype=float)).all():
        raise ValueError("Les quatre signaux doivent contenir uniquement des valeurs mesurées finies.")
    if measurements["temperatureC"].lt(-273.15).any() or measurements[CHANNELS[1:]].lt(0).any().any():
        raise ValueError("Température, vibration RMS, courant RMS ou vitesse hors du domaine physique attendu.")
    if not annotations["condition"].isin(["normal", *SCENARIOS]).all():
        raise ValueError("Conditions acceptées : normal, current, vibration, overheating.")
    if set(measurements["sessionId"]) != set(annotations["sessionId"]):
        raise ValueError("Chaque session mesurée doit avoir ses annotations et inversement.")

    annotated = []
    cadence = pd.Timedelta(seconds=CADENCE_SECONDS)
    for session_id, session in measurements.groupby("sessionId", sort=False):
        timestamps = session["measuredAt"]
        intervals = annotations[annotations["sessionId"].eq(session_id)].sort_values("startAt")
        if session["machineId"].nunique() != 1 or len(session) <= MINIMUM_NORMAL_POINTS:
            raise ValueError(f"{session_id} : une seule machine et plus de {MINIMUM_NORMAL_POINTS} mesures.")
        if not timestamps.diff().iloc[1:].eq(cadence).all():
            raise ValueError(f"{session_id} : mesures non continues dans l’ordre à la cadence de 5 secondes.")
        if (intervals["startAt"] >= intervals["endAt"]).any() or (
            intervals["startAt"].iloc[0] != timestamps.iloc[0]
            or intervals["endAt"].iloc[-1] != timestamps.iloc[-1] + cadence
            or not intervals["startAt"].iloc[1:].reset_index(drop=True).equals(
                intervals["endAt"].iloc[:-1].reset_index(drop=True)
            )
        ):
            raise ValueError(f"{session_id} : les intervalles doivent couvrir la session, sans trou ni chevauchement.")
        labels = pd.Series(pd.NA, index=session.index, dtype="string")
        for interval in intervals.itertuples(index=False):
            mask = timestamps.ge(interval.startAt) & timestamps.lt(interval.endAt)
            if not mask.any():
                raise ValueError(f"{session_id} : une annotation ne contient aucune mesure.")
            labels.loc[mask] = interval.condition
        if not labels.iloc[:MINIMUM_NORMAL_POINTS].eq("normal").all():
            raise ValueError(f"{session_id} : les {MINIMUM_NORMAL_POINTS} premières mesures doivent être normales.")
        anomaly_intervals = intervals["condition"].ne("normal")
        if (anomaly_intervals & anomaly_intervals.shift(fill_value=False)).any():
            raise ValueError(f"{session_id} : séparer les événements par une période normale annotée.")
        annotated.append(session.assign(scenario=labels, isAnomaly=labels.ne("normal").astype(int)))
    return pd.concat(annotated, ignore_index=True)


def main():
    processed = DATASETS / "processed"
    parser = argparse.ArgumentParser(description="Annoter les mesures réelles et évaluer les détecteurs figés.")
    parser.add_argument("--measurements", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=processed / VERSION / "real_sessions")
    args = parser.parse_args()

    specialized_dir = processed / VERSION
    configuration = specialized_dir / "holdout" / "frozen_configuration.json"
    try:
        data = annotate(args.measurements, args.annotations)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        annotated_path = args.output_dir / "annotated.csv"
        if annotated_path.resolve() in {args.measurements.resolve(), args.annotations.resolve()}:
            raise ValueError("La sortie annotée doit être distincte des fichiers sources.")
        data.to_csv(annotated_path, index=False)
        windows, digest = load_windows(annotated_path, REFERENCE_POINTS)
        frozen = json.loads(configuration.read_text(encoding="utf-8"))
        report = {
            "measurements_sha256": sha256(args.measurements),
            "annotations_sha256": sha256(args.annotations),
            "annotated_sha256": digest,
            "configuration_sha256": sha256(configuration),
            "machines": int(data["machineId"].nunique()),
            "measurements": len(data),
            **evaluate_windows(windows, frozen, specialized_dir, processed / CURRENT_VERSION),
        }
        write_json(args.output_dir / "real_metrics.json", report)
        print(json.dumps(report, indent=2, ensure_ascii=False))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"Évaluation impossible : {error}\n")


if __name__ == "__main__":
    main()
