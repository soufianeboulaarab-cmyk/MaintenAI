import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import numpy as np
import pandas as pd

from app.schemas.failure import FailureInput
from app.services.machine_tool import MachineToolAnomaly

SOURCE = "https://zenodo.org/records/15735480"
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
CAUSE_BY_EVENT = {
    2: "Dimensions d’outil erronées",
    4: "Point zéro perdu",
    8: "Mauvais programme",
    9: "Défaut d’air de barrage",
    10: "Défaut d’air de barrage",
    20: "Dimensions de pièce erronées",
    24: "Défaut d’air de barrage",
    29: "Défaut d’air de barrage",
    30: "Vérification du bridage",
    31: "Défaut d’air de barrage",
    32: "Défaut d’air de barrage",
}


def read_incidents(path):
    with ZipFile(path) as archive:
        shared = [
            "".join(item.itertext())
            for item in ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
        ]
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    rows = []
    for row in sheet.findall(".//s:row", NS)[1:]:
        values = {}
        for cell in row.findall("s:c", NS):
            value = cell.findtext("s:v", "", NS)
            column = cell.get("r").rstrip("0123456789")
            values[column] = shared[int(value)] if value and cell.get("t") == "s" else value
        if not all(values.get(column) for column in "AEGH"):
            continue
        start, end = pd.to_datetime([float(values["G"]), float(values["H"])],
                                    unit="D", origin="1899-12-30").round("s")
        rows.append((int(values["A"]), values["E"], start, end))
    actual_ids = {i for i, kind, _, _ in rows if kind == "Unplanned interruption"}
    if actual_ids != CAUSE_BY_EVENT.keys():
        raise ValueError("Le journal Spinner ne correspond pas à la version évaluée.")
    return rows


def evaluate(csv_path, journal_path, model_path, ai4i_path):
    columns = ["time", "Label_06", "Label_08", "Spindle_speed", "Spindle_smoothed_torque",
               "Spindle_motor_temperature", "General_temperature"]
    source = pd.read_csv(csv_path, usecols=columns, parse_dates=["time"])
    if (len(source) != 52026 or source.isna().any().any()
            or not source.time.is_monotonic_increasing or source.time.duplicated().any()):
        raise ValueError("Horodatage ou valeurs inattendues dans le CSV Spinner.")
    changeover = source.Label_08.mod(2).eq(1)
    source["session"] = (changeover & source.Label_08.ne(source.Label_08.shift())).cumsum()
    sessions = source.groupby("session")
    if len(sessions) != 30 or any(g.Label_08.nunique() != 2 for _, g in sessions):
        raise ValueError("Impossible de retrouver les 30 séquences changement de série et production.")
    # Preserve session boundaries and reset confirmation after gaps in the recording.
    source["segment"] = (source.time.diff().dt.total_seconds().ne(1) | source.session.ne(source.session.shift())).cumsum()
    observations = source.loc[source.groupby("segment").cumcount().mod(2).eq(0)].copy()
    model = MachineToolAnomaly(model_path)
    residuals = []
    outliers = []
    for row in observations.itertuples(index=False):
        measured = FailureInput(
            productType="M", toolWearMin=0, rotationalSpeedRpm=row.Spindle_speed,
            torqueNm=abs(row.Spindle_smoothed_torque), airTemperatureC=row.General_temperature,
            processTemperatureC=row.Spindle_motor_temperature,
        )
        result = model.predict(measured)
        residuals.append(result["residualC"])
        outliers.append(result["exceedsThreshold"])
    observations["residual"] = residuals
    observations["exceeds"] = outliers
    same_segment = observations.segment.eq(observations.segment.shift())
    observations["alert"] = observations.exceeds & observations.exceeds.shift(fill_value=False) & same_segment
    observations["onset"] = observations.alert & ~(observations.alert.shift(fill_value=False) & same_segment)

    incidents = read_incidents(journal_path)
    logged = np.zeros(len(observations), dtype=bool)
    events = []
    for number, kind, start, end in incidents:
        window = observations.time.between(start, end)
        if kind != "Note for Phase":
            logged |= window.to_numpy()
        if number in CAUSE_BY_EVENT:
            events.append({
                "journal_id": number, "type": CAUSE_BY_EVENT[number], "start": start.isoformat(),
                "end": end.isoformat(), "observed_rows": int(window.sum()),
                "new_alert": bool((window & observations.onset).any()),
                "alert_active": bool((window & observations.alert).any()),
            })

    healthy = observations.Label_06.eq(20) & ~logged
    nominal_rolling = healthy & observations.Spindle_speed.gt(0)
    training = pd.read_csv(ai4i_path)
    training = training[training.UDI.le(6000)
                        & ~training[["Machine failure", "TWF", "HDF", "PWF", "OSF", "RNF"]].astype(bool).any(axis=1)]
    speed = training["Rotational speed [rpm]"]
    torque = training["Torque [Nm]"]
    within_range = (
        observations.Spindle_speed.between(speed.min(), speed.max())
        & observations.Spindle_smoothed_torque.abs().between(torque.min(), torque.max())
    )

    def snapshot(mask):
        hours = float(mask.sum()) * 2 / 3600
        return {
            "rows": int(mask.sum()), "hours_approx": hours,
            "alert_rows": int((mask & observations.alert).sum()),
            "new_alerts": int((mask & observations.onset).sum()),
            "sessions_with_alert": int(observations.loc[mask & observations.alert, "session"].nunique()),
        }

    summaries = defaultdict(lambda: {"annotated": 0, "observed": 0, "active": 0, "new": 0})
    for event in events:
        summary = summaries[event["type"]]
        summary["annotated"] += 1
        summary["observed"] += int(event["observed_rows"] > 0)
        summary["active"] += int(event["alert_active"])
        summary["new"] += int(event["new_alert"])
    model_digest = hashlib.sha256(model_path.read_bytes()).hexdigest()
    with csv_path.open("rb") as stream:
        csv_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "source": SOURCE,
        "csv_sha256": csv_digest,
        "model_sha256": model_digest,
        "threshold_c": model.threshold,
        "session_count": len(sessions), "raw_observations": len(source), "scored_observations": len(observations),
        "sensor_proxy": "Spindle_motor_temperature minus General_temperature, neither denotes a cutting-zone/air pair",
        "nominal_production": snapshot(healthy),
        "nominal_production_spindle_running": snapshot(nominal_rolling),
        "nominal_production_in_ai4i_speed_torque_ranges": snapshot(nominal_rolling & within_range),
        "by_incident_type": dict(summaries), "incidents": events,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", type=Path, default=Path("../datasets/raw/spinner-u5-620-v1-0-1.csv"))
    parser.add_argument("--journal", type=Path, default=Path("../datasets/raw/spinner-irregularities.xlsx"))
    parser.add_argument("--model", type=Path, default=Path("../datasets/processed/ai4i-thermal-anomaly-v1/thermal-model.json"))
    parser.add_argument("--ai4i", type=Path, default=Path("../datasets/raw/ai4i2020.csv"))
    parser.add_argument("--output", type=Path, default=Path("../datasets/processed/spinner-thermal-transfer.json"))
    args = parser.parse_args()
    report = evaluate(args.csv, args.journal, args.model, args.ai4i)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
