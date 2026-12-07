from fastapi import APIRouter, Request, Response

from app.schemas.health import ServiceStatus

router = APIRouter()


@router.get("/health", response_model=ServiceStatus)
def health():
    return ServiceStatus(status="ok")


@router.get("/ready", response_model=ServiceStatus, responses={503: {"model": ServiceStatus}})
def readiness(request: Request, response: Response):
    if getattr(request.app.state, "failure_model", None) is None:
        response.status_code = 503
        return ServiceStatus(status="unavailable")
    return ServiceStatus(status="ok")
