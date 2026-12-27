import asyncio
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import numpy as np

from app.main import app
from app.services.ai4i_wear import GUARDED_VERSION, DelayedWearModel


def test_wear_endpoint_preserves_v2_decisions_confirmed_by_the_physical_guard(monkeypatch):
    detector = object.__new__(DelayedWearModel)
    monkeypatch.setattr(detector, "score_steps", lambda *_: (np.array([False]), np.array([True])))
    monkeypatch.setattr(app.state, "delayed_wear", detector, raising=False)
    monkeypatch.setattr(app.state, "failure_model", SimpleNamespace(threshold=0.21), raising=False)
    sample = {"productType": "M", "airTemperatureC": 24, "processTemperatureC": 34,
              "rotationalSpeedRpm": 1550, "torqueNm": 40, "toolWearMin": 80}
    cases = [
        ({"torqueNm": 20}, 0.21, True),
        ({"torqueNm": 57}, 0.21, True),
        ({"torqueNm": 53.25, "toolWearMin": 226}, 0.21, True),
        ({"torqueNm": 53.25, "toolWearMin": 226, "productType": "H"}, 0.21, False),
        ({"torqueNm": 20}, 0.209, False),
        ({}, 0.8, False),
    ]

    async def check():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for change, v2_score, rescued in cases:
                response = await client.post("/predict/ai4i-wear", json={
                    "observation": {**sample, **change}, "v2Score": v2_score,
                })
                assert response.status_code == 200
                assert response.json() == {"modelVersion": GUARDED_VERSION, "immediate": rescued,
                                           "eligibleAtReset": True, "rescuedByPhysicalRule": rescued}

    asyncio.run(check())
