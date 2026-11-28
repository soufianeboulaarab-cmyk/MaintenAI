from fastapi import FastAPI

from app.api.health import router

app = FastAPI(title="MaintenAI ML", version="0.1.0")
app.include_router(router)
