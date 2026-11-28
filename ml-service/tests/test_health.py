import asyncio

from httpx import ASGITransport, AsyncClient

from app.main import app


def test_service_alive_and_no_models_loaded():
    async def check_endpoints():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            health = await client.get("/health")
            assert health.status_code == 200
            assert health.json() == {"service": "ml-service", "status": "ok"}

            readiness = await client.get("/ready")
            assert readiness.status_code == 503
            assert readiness.json()["status"] == "unavailable"

    asyncio.run(check_endpoints())
