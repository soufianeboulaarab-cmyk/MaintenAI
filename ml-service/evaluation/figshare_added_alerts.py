import numpy as np

from evaluation.ai4i_alert_interventions import results
from preprocessing.ai4i_derived_features import FULL_FEATURES, add_ai4i_features


GUARD_FEATURES = (
    "score_v2", "score_surcharge", "score_usure", "Rotational speed [rpm]", "Torque [Nm]",
    "Tool wear [min]", *FULL_FEATURES,
)


def guard_mask(values, guard):
    if guard is None:
        return np.ones(len(values), dtype=bool)
    column = values[guard["feature"]].to_numpy()
    return column >= guard["cutoff"] if guard["operator"] == ">=" else column <= guard["cutoff"]


def select_guard(values, recovered, added_false_alerts):
    if not recovered.any():
        raise ValueError("Aucune panne récupérée sur la calibration pour choisir un filtre.")
    trials = []
    for feature in GUARD_FEATURES:
        true_values = values.loc[recovered, feature]
        for operator, cutoff in ((">=", true_values.min()), ("<=", true_values.max())):
            guard = {"feature": feature, "operator": operator, "cutoff": float(cutoff)}
            eliminated = int((added_false_alerts & ~guard_mask(values, guard)).sum())
            trials.append({**guard, "calibration_false_alerts_removed": eliminated})
    best = max(trials, key=lambda trial: trial["calibration_false_alerts_removed"])
    return (best if best["calibration_false_alerts_removed"] > 0 else None), trials


def analyze_added_alerts(annotated, actual, baseline, score, cuts, calibration, test):
    values = add_ai4i_features(annotated, FULL_FEATURES).assign(interventionScore=score)
    rescued = ~baseline & (score >= cuts["rescue_threshold"])
    kept = baseline & (score >= cuts["veto_threshold"])
    recovered = rescued & actual
    added_false = rescued & ~actual
    guard, trials = select_guard(values.iloc[calibration], recovered[calibration], added_false[calibration])
    allowed = guard_mask(values, guard)
    original = kept | rescued
    filtered = kept | (rescued & allowed)

    subsets = {}
    for name, indices in (("calibration", calibration), ("test", test), ("all_rows", slice(None))):
        products = values["Type"].iloc[indices]
        summaries = {}
        for kind, mask in (("recovered_failures", recovered[indices]), ("added_false_alerts", added_false[indices])):
            group = values.iloc[indices].loc[mask]
            summaries[kind] = {
                "rows": len(group),
                "by_product": {label: int((mask & products.eq(label).to_numpy()).sum()) for label in "LMH"},
                "median": group[[*GUARD_FEATURES, "interventionScore"]].median().to_dict() if len(group) else {},
            }
        subsets[name] = {
            "rows": len(actual[indices]),
            "fault_rows": int(actual[indices].sum()),
            "baseline": results(actual[indices], baseline[indices], baseline[indices]),
            "kaggle_thresholds": results(actual[indices], baseline[indices], original[indices]),
            "kaggle_thresholds_with_guard": results(actual[indices], baseline[indices], filtered[indices]),
            "rescued_alert_profile": summaries,
            "false_alerts_removed_by_original_veto": int((baseline[indices] & ~kept[indices] & ~actual[indices]).sum()),
            "added_false_alerts_removed_by_guard": int((added_false[indices] & ~allowed[indices]).sum()),
            "recovered_failures_lost_by_guard": int((recovered[indices] & ~allowed[indices]).sum()),
        }
    return {
        "selection_rule": "choose one guard on rescue alerts only, remove the most calibration false alerts without losing recovered calibration failures",
        "guard": guard,
        "trials": trials,
        **subsets,
    }
