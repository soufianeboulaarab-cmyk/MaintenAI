from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

AI4I_COLUMNS = {
    "productType": "Type",
    "airTemperatureC": "Air temperature [°C]",
    "processTemperatureC": "Process temperature [°C]",
    "rotationalSpeedRpm": "Rotational speed [rpm]",
    "torqueNm": "Torque [Nm]",
    "toolWearMin": "Tool wear [min]",
}


class FailureInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    productType: Literal["L", "M", "H"]
    airTemperatureC: Annotated[float, Field(gt=-273.15)]
    processTemperatureC: Annotated[float, Field(gt=-273.15)]
    rotationalSpeedRpm: Annotated[float, Field(ge=0)]
    torqueNm: Annotated[float, Field(ge=0)]
    toolWearMin: Annotated[float, Field(ge=0)]


class FailureResult(BaseModel):
    modelVersion: str
    failureScore: float
    failureClass: Literal[0, 1]
    decisionThreshold: float
