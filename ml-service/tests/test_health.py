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

            invalid = await client.post("/predict/failure", json={"temperatureC": 25})
            assert invalid.status_code == 422

            unavailable = await client.post("/predict/failure", json={
                "productType": "M",
                "airTemperatureC": 24.95,
                "processTemperatureC": 35.45,
                "rotationalSpeedRpm": 1551,
                "torqueNm": 42.8,
                "toolWearMin": 0,
            })
            assert unavailable.status_code == 503
            assert unavailable.json()["detail"]["code"] == "MODEL_UNAVAILABLE"

    asyncio.run(check_endpoints())
