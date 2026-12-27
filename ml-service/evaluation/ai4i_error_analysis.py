import pandas as pd

from preprocessing.ai4i_derived_features import FULL_FEATURES, add_ai4i_features


FAILURE_FLAGS = ("TWF", "HDF", "PWF", "OSF", "RNF")
AI4I_RULES_SOURCE = "https://doi.org/10.24432/C5HS5C"


def counts(mask, outcomes):
    return {name: int((mask & outcome).sum()) for name, outcome in outcomes.items()}


def analyze_errors(features, target, scores, flags, threshold):
    if not flags.isin([0, 1]).all().all():
        raise ValueError("Les indicateurs des modes de panne doivent contenir uniquement 0 ou 1.")
    actual = target.eq(1)
    flagged = flags.eq(1)
    any_flag = flagged.any(axis=1)
    predicted = pd.Series(scores >= threshold, index=target.index)
    outcomes = {
        "detected_failures": actual & predicted,
        "missed_failures": actual & ~predicted,
        "false_alerts": ~actual & predicted,
        "correct_healthy": ~actual & ~predicted,
    }
    by_failure = {flag: counts(flagged[flag], outcomes) for flag in FAILURE_FLAGS}
    by_failure["no_failure_flag"] = counts(~any_flag, outcomes)

    values = add_ai4i_features(features, FULL_FEATURES)
    power = values["mechanicalPowerW"]
    wear = values["Tool wear [min]"]
    strain_limit = values["Type"].map({"L": 11000, "M": 12000, "H": 13000})
    rules = {
        "HDF_region": values["temperatureDeltaC"].round(2).lt(8.6) & values["Rotational speed [rpm]"].lt(1380),
        "PWF_low_power_region": power.lt(3500),
        "PWF_high_power_region": power.gt(9000),
        "OSF_region": values["wearTimesTorque"].gt(strain_limit),
        "TWF_wear_band": wear.between(200, 240),
    }
    any_rule = pd.DataFrame({key: mask for key, mask in rules.items() if key != "TWF_wear_band"}).any(axis=1)
    rules["outside_HDF_PWF_OSF_regions"] = ~any_rule
    values["wearTimesTorqueMinusTypeLimit"] = values["wearTimesTorque"] - strain_limit
    values["modelScore"] = scores
    numeric = [
        "modelScore", "temperatureDeltaC", "mechanicalPowerW", "Tool wear [min]",
        "wearTimesTorqueMinusTypeLimit", "Rotational speed [rpm]",
    ]
    by_outcome = {
        outcome: {
            name: values.loc[mask, numeric].quantile(quantile).to_dict()
            for name, quantile in (("p10", 0.1), ("median", 0.5), ("p90", 0.9))
        }
        for outcome, mask in outcomes.items()
        if mask.any()
    }
    return {
        "flag_counts_overlap": True,
        "flag_availability": {
            "labeled_failures_without_flag": int((actual & ~any_flag).sum()),
            "labeled_healthy_with_flag": int((~actual & any_flag).sum()),
            "labeled_failures_with_multiple_flags": int((actual & flagged.sum(axis=1).gt(1)).sum()),
        },
        "by_failure_flag": by_failure,
        "physics_regions_source": AI4I_RULES_SOURCE,
        "physics_regions": {name: counts(mask, outcomes) for name, mask in rules.items()},
        "by_product": {kind: counts(features["Type"].eq(kind), outcomes) for kind in ("L", "M", "H")},
        "feature_quantiles_by_outcome": by_outcome,
        "near_threshold": {
            "score_distance": 0.05,
            "false_alerts": int((outcomes["false_alerts"] & (scores < threshold + 0.05)).sum()),
            "missed_failures": int((outcomes["missed_failures"] & (scores >= threshold - 0.05)).sum()),
        },
    }
