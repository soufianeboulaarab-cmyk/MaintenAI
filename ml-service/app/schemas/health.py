from typing import Literal

from pydantic import BaseModel


class ServiceStatus(BaseModel):
    service: Literal["ml-service"] = "ml-service"
    status: Literal["ok", "unavailable"]
