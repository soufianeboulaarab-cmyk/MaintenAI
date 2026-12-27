import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.schemas.failure import AI4I_COLUMNS, FailureInput, FailureResult

router = APIRouter()


class WearInput(BaseModel):
    observation: FailureInput
    v2Score: float = Field(ge=0, le=1)


@router.post("/predict/ai4i-wear")
def predict_wear(payload: WearInput, request: Request):
    model = getattr(request.app.state, "delayed_wear", None)
    if model is None:
        raise HTTPException(status_code=503, detail="Le détecteur d’usure différé est indisponible.")
    raw = payload.observation.model_dump()
    frame = pd.DataFrame([{column: raw[field] for field, column in AI4I_COLUMNS.items()}])
    return model.observe(frame, payload.v2Score, request.app.state.failure_model.threshold)


@router.post("/predict/failure", response_model=FailureResult, responses={503: {"description": "Modèle indisponible"}})
def predict_failure(payload: FailureInput, request: Request):
    model = getattr(request.app.state, "failure_model", None)
    if model is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "MODEL_UNAVAILABLE", "message": "Le modèle AI4I est indisponible."},
        )
    return model.predict(payload)


@router.post("/predict/ai4i-thermal-anomaly")
def predict_thermal_anomaly(payload: FailureInput, request: Request):
    model = getattr(request.app.state, "machine_tool_anomaly", None)
    if model is None:
        raise HTTPException(status_code=503, detail="Le détecteur thermique AI4I est indisponible.")
    return model.predict(payload)
