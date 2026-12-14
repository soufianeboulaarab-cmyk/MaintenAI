from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request

router = APIRouter()


@router.get("/simulate/pump/{step}")
def simulate_pump(step: Annotated[int, Path(ge=0)], request: Request):
    replay = getattr(request.app.state, "pump_replay", None)
    if replay is None:
        raise HTTPException(status_code=503, detail="Le modèle et les données de rejeu Motor 4 sont indisponibles.")
    return replay.step(step)
