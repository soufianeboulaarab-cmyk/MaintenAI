import argparse
import csv
import hashlib
import json
import zlib
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import confusion_matrix

CLASSES = ["healthy", "unbalance", "cavitation"]
SAMPLE_RATE = 20000
WINDOW_SECONDS = 2
SEGMENT_SECONDS = 12
SEGMENTS_PER_CAPTURE = 5
BANDS_HZ = [(5, 25), (28, 42), (58, 82), (90, 125), (125, 500),
            (500, 1500), (1500, 3500), (3500, 8000)]
RF_PARAMETERS = {"n_estimators": 300, "min_samples_leaf": 2,
                 "class_weight": "balanced_subsample", "random_state": 42, "n_jobs": 2}


def file_hash(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_channel(path, expected_crc):
    crc = 0
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(2**20), b""):
            crc = zlib.crc32(chunk, crc)
    if f"{crc:08X}" != expected_crc:
        raise ValueError(f"Le fichier ne correspond pas à l’archive v4 : {path.name}")
    return pd.read_csv(path)


def feature_matrix(signals):
    centered = signals - signals.mean(axis=-1, keepdims=True)
    squares = centered**2
    rms = np.sqrt(squares.mean(axis=-1))
    if np.any(rms <= 0):
        raise ValueError("Une fenêtre vibratoire est constante.")
    shape = signals.shape
    frequencies = np.fft.rfftfreq(shape[-1], 1 / SAMPLE_RATE)
    taper = np.hanning(shape[-1])
    power = np.abs(np.fft.rfft(centered * taper, axis=-1))**2
    total_power = power[:, :, frequencies >= 5].sum(axis=-1)
    features = {}
    for index, channel in enumerate(("pump_ch4", "pump_ch5")):
        features[f"{channel}_rms_g"] = rms[:, index]
        features[f"{channel}_crest_factor"] = np.max(np.abs(centered[:, index]), axis=-1) / rms[:, index]
        features[f"{channel}_kurtosis"] = np.mean(squares[:, index]**2, axis=-1) / rms[:, index]**4
        for low, high in BANDS_HZ:
            mask = (frequencies >= low) & (frequencies < high)
            band = power[:, index, mask].sum(axis=-1)
            features[f"{channel}_power_fraction_{low}_{high}_hz"] = band / total_power[:, index]
    features["ch4_ch5_rms_ratio"] = rms[:, 0] / rms[:, 1]
    return pd.DataFrame(features)


def load_condition(root, entry):
    frames = [read_channel(root / entry[f"ch{channel}_path"], entry[f"ch{channel}_crc32"])
              for channel in (4, 5)]
    if (frames[0].shape != frames[1].shape or not frames[0].columns.equals(frames[1].columns)
            or not np.array_equal(frames[0].iloc[:, 0], frames[1].iloc[:, 0])):
        raise ValueError(f"Canaux incompatibles pour {entry['case']}.")
    time = frames[0].iloc[:, 0].to_numpy(dtype=float)
    if len(time) != SEGMENT_SECONDS * SAMPLE_RATE or np.any(np.diff(time) <= 0):
        raise ValueError(f"Durée ou horodatages inattendus pour {entry['case']}.")
    measured_rate = float((len(time) - 1) / (time[-1] - time[0]))
    if not np.isclose(measured_rate, SAMPLE_RATE, rtol=0.01):
        raise ValueError(f"Cadence inattendue pour {entry['case']} : {measured_rate:.1f} Hz.")
    segments = np.stack([frame.iloc[:, 1:].to_numpy(dtype=float).T for frame in frames], axis=1)
    if not np.isfinite(segments).all():
        raise ValueError(f"Valeurs manquantes pour {entry['case']}.")
    if not len(segments):
        raise ValueError(f"Aucun segment dans {entry['case']}.")
    windows_per_segment = SEGMENT_SECONDS // WINDOW_SECONDS
    samples_per_window = WINDOW_SECONDS * SAMPLE_RATE
    features = []
    for begin in range(0, len(segments), SEGMENTS_PER_CAPTURE):
        batch = segments[begin:begin + SEGMENTS_PER_CAPTURE]
        windows = batch.reshape(len(batch), 2, windows_per_segment, samples_per_window)
        windows = windows.transpose(0, 2, 1, 3).reshape(-1, 2, samples_per_window)
        features.append(feature_matrix(windows))
    print(f"{entry['case']} : {len(segments)} segments de {SEGMENT_SECONDS} s.", flush=True)
    return pd.concat(features, ignore_index=True), len(segments)


def train(manifest, train_rows, raw, output):
    model_path = output / "random-forest.joblib"
    if model_path.exists():
        raise FileExistsError("Le modèle est déjà figé.")
    train_frames, targets = [], []
    for entry in train_rows:
        frame, _ = load_condition(raw, entry)
        train_frames.append(frame)
        targets.extend([entry["label"]] * len(frame))
    features = pd.concat(train_frames, ignore_index=True)
    model = RandomForestClassifier(**RF_PARAMETERS).fit(features, targets)
    joblib.dump(model, model_path)
    write_json(output / "training.json", {
        "manifest_sha256": file_hash(manifest), "model_sha256": file_hash(model_path),
        "version": "nln-emp-motor4-random-forest-v1", "sklearn_version": sklearn.__version__,
        "training_conditions": [row["case"] for row in train_rows],
        "training_windows": len(features), "features": list(features.columns),
        "sample_rate_hz": SAMPLE_RATE, "window_seconds": WINDOW_SECONDS,
        "random_forest_parameters": RF_PARAMETERS,
    })


def test(manifest, test_rows, raw, output):
    model_path = output / "random-forest.joblib"
    trained = json.loads((output / "training.json").read_text(encoding="utf-8"))
    if trained["model_sha256"] != file_hash(model_path) or trained["manifest_sha256"] != file_hash(manifest):
        raise ValueError("Le modèle ou la répartition a changé.")
    model = joblib.load(model_path)
    conditions = []
    captures = []
    for entry in test_rows:
        data, segment_count = load_condition(raw, entry)
        number, remainder = divmod(segment_count, SEGMENTS_PER_CAPTURE)
        if remainder:
            raise ValueError(f"Une acquisition de test est incomplète dans {entry['case']}.")
        windows = model.predict_proba(data)
        condition_prediction = str(model.classes_[windows.mean(axis=0).argmax()])
        conditions.append({"case": entry["case"], "label": entry["label"], "prediction": condition_prediction})
        for index, window_probs in enumerate(np.split(windows, number), 1):
            predicted = model.classes_[window_probs.argmax(axis=1)]
            alert = predicted != "healthy"
            false_episodes = np.count_nonzero(alert & ~np.r_[False, alert[:-1]]) if entry["label"] == "healthy" else 0
            captures.append({
                "case": entry["case"], "acquisition": index,
                "label": entry["label"],
                "prediction": str(model.classes_[window_probs.mean(axis=0).argmax()]),
                "observed_seconds": len(predicted) * WINDOW_SECONDS,
                "false_alert_episodes": int(false_episodes),
                "windows_predicted_by_label": {label: int((predicted == label).sum()) for label in CLASSES},
            })
    matrix = confusion_matrix([row["label"] for row in captures],
                              [row["prediction"] for row in captures], labels=CLASSES)
    healthy = [row for row in captures if row["label"] == "healthy"]
    episodes = sum(row["false_alert_episodes"] for row in healthy)
    duration = sum(row["observed_seconds"] for row in healthy)
    result = {
        "labels": CLASSES, "acquisition_confusion_matrix": matrix.tolist(), "conditions": conditions,
        "acquisitions": captures, "healthy_observed_seconds": duration,
        "healthy_acquisitions_flagged": sum(row["prediction"] != "healthy" for row in healthy),
        "healthy_acquisitions_with_any_alert_episode": sum(row["false_alert_episodes"] > 0 for row in healthy),
        "false_alert_episodes": episodes, "false_alert_episodes_per_hour": episodes * 3600 / duration,
        "model_sha256": trained["model_sha256"], "manifest_sha256": trained["manifest_sha256"],
    }
    write_json(output / "test_evaluation.json", result)
    print(json.dumps({k: v for k, v in result.items() if k != "acquisitions"}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Random Forest sur les vibrations pompe de NLN-EMP Motor 4.")
    parser.add_argument("stage", choices=("train", "test"))
    parser.add_argument("--raw", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with args.manifest.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    if len(rows) != len({row["case"] for row in rows}) or len(rows) != 9:
        raise ValueError("Le manifeste doit contenir neuf essais distincts.")
    subsets = {partition: [row for row in rows if row["partition"] == partition]
               for partition in ("train", "test")}
    for partition, quantity in (("train", 2), ("test", 1)):
        if any(sum(row["label"] == label for row in subsets[partition]) != quantity for label in CLASSES):
            raise ValueError(f"Répartition inattendue des classes dans {partition}.")
    (train if args.stage == "train" else test)(args.manifest, subsets[args.stage], args.raw, args.output)


if __name__ == "__main__":
    main()
