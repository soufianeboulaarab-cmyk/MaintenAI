from fastapi import APIRouter, HTTPException, Request

from app.schemas.failure import FailureInput, FailureResult

router = APIRouter()


@router.post("/predict/failure", response_model=FailureResult, responses={503: {"description": "Modèle indisponible"}})
def predict_failure(payload: FailureInput, request: Request):
    model = getattr(request.app.state, "failure_model", None)
    if model is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "MODEL_UNAVAILABLE", "message": "Le modèle AI4I est indisponible."},
        )
    return model.predict(payload)
