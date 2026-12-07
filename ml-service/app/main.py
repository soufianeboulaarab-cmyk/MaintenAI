from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path

from fastapi import FastAPI

from app.api import failure, health

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    directory = os.getenv("MAINTENAI_AI4I_MODEL_DIR")
    app.state.failure_model = None
    if directory:
        from app.services.failure import FailureModel

        try:
            app.state.failure_model = FailureModel(Path(directory))
        except (OSError, ValueError, KeyError, TypeError):
            logger.exception("Impossible de charger le modèle AI4I.")
    try:
        yield
    finally:
        app.state.failure_model = None

app = FastAPI(title="MaintenAI ML", version="0.1.0", lifespan=lifespan)
app.include_router(health.router)
app.include_router(failure.router)
