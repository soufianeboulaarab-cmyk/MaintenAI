import asyncio
from collections import Counter
from itertools import groupby
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


def test_motor4_and_skab_process_the_same_replay(monkeypatch):
    directory = Path(__file__).resolve().parents[2] / "datasets" / "processed" / "nln-emp-motor4"
    if not (directory / "replay.json").is_file():
        pytest.skip("Rejeu local Motor 4 non exporté")
    monkeypatch.setenv("MAINTENAI_PUMP_MODEL_DIR", str(directory))

    async def check_replay():
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                rows = []
                for step in range(126):
                    response = await client.get(f"/simulate/pump/{step}")
                    assert response.status_code == 200, response.text
                    row = response.json()
                    assert row["sequence"] == step
                    assert row["cycle"] == (0 if step < 30 else 1)
                    assert row["elapsedSeconds"] == 2 * step
                    rows.append(row)
                assert (await client.get("/simulate/pump/-1")).status_code == 422
                for step, original in ((126, 30), (141, 45), (170, 74), (225, 33), (96045, 45)):
                    response = await client.get(f"/simulate/pump/{step}")
                    assert response.status_code == 200
                    row = response.json()
                    assert row["sequence"] == step
                    assert row["cycle"] == (step - 30) // 96 + 1
                    assert row["elapsedSeconds"] == 2 * step
                    assert row["phase"] == rows[original]["phase"]
                    expected = rows[original]["prediction"]
                    assert row["prediction"] == {**expected, "score": pytest.approx(expected["score"])}
                    assert row["anomaly"] == rows[original]["anomaly"]

        results = []
        for phase, members in groupby(rows, key=lambda row: row["phase"]):
            group = list(members)
            results.append((
                phase,
                Counter(row["prediction"]["condition"] for row in group),
                sum(row["anomaly"]["flow"] for row in group),
                sum(row["anomaly"]["vibration"] for row in group),
            ))
        assert results == [
            ("reference", {"healthy": 30}, 0, 0),
            ("normal", {"healthy": 10}, 0, 0),
            ("valve", {"healthy": 16}, 11, 0),
            ("recovery", {"healthy": 14}, 5, 0),
            ("unbalance", {"unbalance": 16}, 0, 0),
            ("recovery", {"healthy": 12}, 0, 0),
            ("cavitation", {"cavitation": 16}, 11, 15),
            ("recovery", {"healthy": 12}, 5, 0),
        ]
        assert rows[45]["anomaly"]["types"] == ["LOW_FLOW"]
        assert rows[74]["anomaly"]["types"] == []
        assert rows[99]["anomaly"]["types"] == ["HIGH_VIBRATION"]
        assert rows[103]["anomaly"]["types"] == ["LOW_FLOW", "HIGH_VIBRATION"]

    asyncio.run(check_replay())
