"""Fit on development sessions and export held-out CNC decisions for the dashboard."""

import argparse
from collections import Counter
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import numpy as np
import pandas as pd
from scipy.io import wavfile
from scipy.signal import welch
from sklearn.linear_model import HuberRegressor, LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

CHATTER_TEST = {"Exp0-1", "Exp0-2", "Exp0-3", "Exp1-5", "Exp4-3", "Exp4-3-2"}
MSM_TRAIN = {10, 11, 12}
MSM_CALIBRATION = {13, 14, 15}
MSM_TEST = {1, 2, 16, 17, 18, 19}
SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def chatter_labels(file):
    with ZipFile(file) as archive:
        read = lambda name: ElementTree.fromstring(archive.read("xl/" + name))
        strings = ["".join(item.itertext()) for item in read("sharedStrings.xml")]
        paths = {r.get("Id"): r.get("Target") for r in read("_rels/workbook.xml.rels")}
        for sheet in read("workbook.xml").findall(f".//{{{SHEET}}}sheet"):
            name = sheet.get("name")
            if not name.startswith("Exp"):
                continue
            rows = read(paths[sheet.get(f"{{{REL}}}id")]).findall(f".//{{{SHEET}}}row")
            cuts = []
            for row in rows[1:]:
                values = {}
                for cell in row.findall(f"{{{SHEET}}}c"):
                    value = cell.findtext(f"{{{SHEET}}}v")
                    if value is not None:
                        column = cell.get("r").rstrip("0123456789")
                        values[column] = strings[int(value)] if cell.get("t") == "s" else value
                if all(column in values for column in ("L", "M", "N", "O")):
                    labels = values["N"], values["O"]
                    state = int(labels[0]) if labels[0] == labels[1] and labels[0] in {"0", "1", "2"} else -1
                    cuts.append((float(values["L"]), float(values["M"]), state))
            yield name, cuts


def acoustic_features(signal, rate):
    signal = signal - signal.mean()
    freq, power = welch(signal, fs=rate, nperseg=4096)
    edges = [150, 300, 600, 1000, 1500, 2200, 3200, 4800, 7000, 11000]
    total = power[(freq >= edges[0]) & (freq < edges[-1])].sum() + 1e-20
    bands = [np.log10(power[(freq >= lo) & (freq < hi)].sum() / total + 1e-10)
             for lo, hi in zip(edges, edges[1:])]
    return np.array([*bands, np.log10(np.mean(signal ** 2) + 1e-20), np.log10(power.max() / total + 1e-10)])


def metrics(rows):
    classes = {}
    for label in sorted({row["reference"] for row in rows}):
        group = [row for row in rows if row["reference"] == label]
        classes[str(label)] = {
            "cuts": len(group),
            "alerts": sum(row["alert"] for row in group),
            "seconds": round(sum(row["endSeconds"] - row["seconds"] for row in group), 2),
        }
    return classes


def chatter(root, labels):
    examples = []
    for name, cuts in chatter_labels(labels):
        rate, pcm = wavfile.read(root / f"{name}.wav", mmap=True)
        if rate != 48000 or pcm.ndim != 1 or pcm.dtype != np.int16:
            raise ValueError(f"Format acoustique inattendu pour {name}.")
        for start, end, state in cuts:
            left, right = round(start * rate), round(end * rate)
            if not (0 <= left < right <= len(pcm)) or right - left < 4096:
                raise ValueError(f"Coupe hors limites dans {name} à {start} s.")
            feature = acoustic_features(pcm[left:right].astype(float) / 32768, rate)
            examples.append((name, start, end, state, feature))
    sessions = {row[0] for row in examples}
    if len(sessions) != 18 or not CHATTER_TEST <= sessions:
        raise ValueError("Le corpus Purdue doit contenir les 18 essais annotés.")
    train = [row for row in examples if row[0] not in CHATTER_TEST and row[3] in (0, 2)]
    test = [row for row in examples if row[0] in CHATTER_TEST]
    model = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=1000))
    model.fit([row[4] for row in train], [row[3] == 2 for row in train])
    scores = model.predict_proba([row[4] for row in test])[:, 1]
    result = [{"session": name, "seconds": round(start, 3), "endSeconds": round(end, 3), "reference": state,
               "score": round(float(score), 6), "alert": bool(score >= 0.5)}
              for (name, start, end, state, _), score in zip(test, scores)]
    return result, {"train_sessions": sorted(sessions - CHATTER_TEST), "test_sessions": sorted(CHATTER_TEST),
                    "threshold": 0.5, "by_reference": metrics(result)}


def spindle(root):
    samples = []
    for session in sorted(MSM_TRAIN | MSM_CALIBRATION | MSM_TEST):
        prefix = f"dataset{session}"
        cuts = pd.read_csv(root / f"{prefix}-label.csv")
        sensors = pd.read_csv(root / f"{prefix}-mtc.csv",
                              usecols=["time", "smarms", "smvrms", "Spindle_Speed"]).apply(pd.to_numeric, errors="coerce").dropna()
        for cut in cuts.itertuples(index=False):
            measured = sensors.loc[sensors.time.ge(cut.start) & sensors.time.lt(cut.end)]
            usable = measured[(measured.smarms > 0) & (measured.smvrms > 0) & (measured.Spindle_Speed > 0)]
            if usable.empty:
                samples.append((session, cut.start, cut.end, int(cut.label), None))
                continue
            samples.append((session, cut.start, cut.end, int(cut.label), usable.iloc[:, 1:].median().to_dict()))
    development = pd.DataFrame([row[4] for row in samples if row[0] in MSM_TRAIN and row[3] == 0 and row[4]])
    channels = ["smarms", "smvrms"]
    x = np.log(development[["Spindle_Speed"]].to_numpy())
    y = np.log(development[channels].to_numpy())
    models = [HuberRegressor().fit(x, channel) for channel in y.T]
    residual = y - np.column_stack([model.predict(x) for model in models])
    scale = np.maximum(np.median(np.abs(residual), axis=0) * 1.4826, 0.05)

    def score(sample):
        speed = np.log(sample["Spindle_Speed"])
        expected = [model.intercept_ + model.coef_[0] * speed for model in models]
        values = np.log([sample[channel] for channel in channels])
        return float(np.max((values - expected) / scale))

    calibration = [score(row[4]) for row in samples if row[0] in MSM_CALIBRATION and row[3] == 0 and row[4]]
    threshold = float(np.quantile(calibration, 0.95, method="higher"))
    result = []
    unscored = Counter()
    for session, start, end, reference, measured in samples:
        if session not in MSM_TEST:
            continue
        if measured is None:
            unscored[reference] += 1
            continue
        value = score(measured)
        result.append({"session": f"dataset{session}", "seconds": round(start, 3), "endSeconds": round(end, 3),
                       "reference": reference, "score": round(value, 6), "alert": value > threshold,
                       "velocityMmS": round(measured["smvrms"], 5), "accelerationMmS2": round(measured["smarms"], 3)})
    return result, {"train_sessions": sorted(MSM_TRAIN), "calibration_sessions": sorted(MSM_CALIBRATION),
                    "test_sessions": sorted(MSM_TEST), "threshold": threshold,
                    "unscored_by_reference": dict(unscored), "by_reference": metrics(result)}


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", type=Path, default=Path("../datasets/raw/imi-chatter"))
    parser.add_argument("--msm", type=Path, default=Path("../datasets/raw/msm-spindle"))
    parser.add_argument("--report", type=Path, default=Path("../datasets/processed/cnc-vibration-evaluation.json"))
    parser.add_argument("--replay", type=Path, default=Path("../frontend/public/cnc-vibration-replay.json"))
    args = parser.parse_args()
    acoustic, acoustic_report = chatter(args.audio, args.msm / "imi-chatter-labels.xlsx")
    mechanical, mechanical_report = spindle(args.msm)
    write_json(args.report, {"chatter": acoustic_report, "spindle": mechanical_report,
                             "chatter_cuts": acoustic, "spindle_cuts": mechanical})
    # Keep the source order within each test session. The dashboard varies the session order.
    write_json(args.replay, {"chatter": acoustic, "spindle": mechanical})
