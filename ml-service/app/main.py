from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path

from fastapi import FastAPI

from app.api import failure, health, pump

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    directory = os.getenv("MAINTENAI_AI4I_MODEL_DIR")
    app.state.failure_model = None
    if directory:
        from app.services.failure import FailureModel

        try:
            app.state.failure_model = FailureModel(Path(directory))
        except (OSError, ValueError, KeyError, TypeError, ImportError):
            logger.exception("Impossible de charger le modèle AI4I.")
    app.state.delayed_wear = None
    wear_directory = os.getenv("MAINTENAI_AI4I_WEAR_DIR")
    if wear_directory and app.state.failure_model is not None:
        from app.services.ai4i_wear import DelayedWearModel

        try:
            app.state.delayed_wear = DelayedWearModel(Path(wear_directory), app.state.failure_model.sha256)
        except (OSError, ValueError, KeyError, TypeError, ImportError):
            logger.exception("Impossible de charger le détecteur d’usure différé.")
    app.state.pump_replay = None
    pump_directory = os.getenv("MAINTENAI_PUMP_MODEL_DIR")
    if pump_directory:
        from app.services.pump import PumpReplay

        try:
            app.state.pump_replay = PumpReplay(Path(pump_directory))
        except (OSError, ValueError, KeyError, TypeError, ImportError):
            logger.exception("Impossible de charger le modèle ou le rejeu Motor 4.")
    app.state.machine_tool_anomaly = None
    anomaly_path = os.getenv("MAINTENAI_MACHINE_TOOL_ANOMALY")
    if anomaly_path:
        from app.services.machine_tool import MachineToolAnomaly

        try:
            app.state.machine_tool_anomaly = MachineToolAnomaly(Path(anomaly_path))
        except (OSError, ValueError, KeyError, TypeError):
            logger.exception("Impossible de charger le détecteur thermique AI4I.")
    try:
        yield
    finally:
        app.state.failure_model = None
        app.state.delayed_wear = None
        app.state.pump_replay = None
        app.state.machine_tool_anomaly = None

app = FastAPI(title="MaintenAI ML", version="0.1.0", lifespan=lifespan)
app.include_router(health.router)
app.include_router(failure.router)
app.include_router(pump.router)
