import numpy as np


PROCESS_FEATURES = ("temperatureDeltaC", "mechanicalPowerW")
FULL_FEATURES = (*PROCESS_FEATURES, "wearTimesTorque")
THERMAL_FEATURES = (*FULL_FEATURES, "temperatureDeltaTimesSpeed")
PRODUCT_STRESS_FEATURES = (
    *THERMAL_FEATURES, "wearTimesTorqueTypeL", "wearTimesTorqueTypeM", "wearTimesTorqueTypeH",
)


def add_ai4i_features(data, columns):
    torque = data["Torque [Nm]"]
    derived = data.assign(
        temperatureDeltaC=data["Process temperature [°C]"] - data["Air temperature [°C]"],
        mechanicalPowerW=torque * data["Rotational speed [rpm]"] * (2 * np.pi / 60),
        wearTimesTorque=data["Tool wear [min]"] * torque,
    )
    if "temperatureDeltaTimesSpeed" in columns:
        derived["temperatureDeltaTimesSpeed"] = derived["temperatureDeltaC"] * data["Rotational speed [rpm]"]
    for product_type in ("L", "M", "H"):
        name = f"wearTimesTorqueType{product_type}"
        if name in columns:
            derived[name] = derived["wearTimesTorque"].where(data["Type"].eq(product_type), 0)
    return derived.loc[:, [*data.columns, *columns]]
