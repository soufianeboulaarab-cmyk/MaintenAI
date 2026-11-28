from fastapi import APIRouter

from app.schemas.health import ServiceStatus

router = APIRouter()


@router.get("/health", response_model=ServiceStatus)
def health():
    return ServiceStatus(status="ok")


@router.get("/ready", status_code=503, response_model=ServiceStatus)
def readiness():
    return ServiceStatus(status="unavailable")
