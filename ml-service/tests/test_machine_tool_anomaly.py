import asyncio
import json

from httpx import ASGITransport, AsyncClient

from app.main import app
from app.services.machine_tool import MODEL_VERSION


def test_thermal_endpoint_accounts_for_regime(monkeypatch, tmp_path):
    artifact = tmp_path / "thermal-model.json"
    artifact.write_text(json.dumps({
        "version": MODEL_VERSION, "intercept": 10, "coefficients": [1, 2, 0],
        "thresholdC": 2,
    }), encoding="utf-8")
    monkeypatch.setenv("MAINTENAI_MACHINE_TOOL_ANOMALY", str(artifact))
    sample = {
        "productType": "M", "airTemperatureC": 24, "processTemperatureC": 37,
        "rotationalSpeedRpm": 2000, "torqueNm": 60, "toolWearMin": 0,
    }
    route = "/predict/ai4i-thermal-anomaly"

    async def check():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post(route, json=sample)).status_code == 503
            async with app.router.lifespan_context(app):
                response = await client.post(route, json=sample)
                assert response.status_code == 200
                assert response.json() == {
                    "modelVersion": MODEL_VERSION, "expectedGapC": 13, "residualC": 0,
                    "thresholdC": 2, "exceedsThreshold": False,
                }
                lower_load = await client.post(route, json={**sample, "rotationalSpeedRpm": 1500, "torqueNm": 40})
                assert lower_load.json()["exceedsThreshold"] is True
                lower_temperature = await client.post(route, json={**sample, "processTemperatureC": 34})
                assert lower_temperature.json()["residualC"] == -3
                assert lower_temperature.json()["exceedsThreshold"] is True
                assert (await client.post(route, json={})).status_code == 422

    asyncio.run(check())
