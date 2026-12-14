from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import exp

from fastapi.testclient import TestClient

from lmu_bridge.api import create_app
from lmu_bridge.config import Config
from lmu_bridge.models import LapSamples, LapSummary, SessionSummary


def make_config(tmp_path) -> Config:
    return Config(
        source="demo",
        data_dir=tmp_path,
        require_token=False,
        demo_lap_seconds=40.0,
    )


def make_trace(lap_id: str, lap_ms: int = 120_000) -> LapSamples:
    samples = LapSamples(lap_id=lap_id, sample_hz=10.0)
    distance = 0.0
    elapsed = 0.0
    while distance <= 1000.0:
        # Two braking zones at 400 m and 800 m.
        speed = 300.0
        speed -= 190.0 * exp(-((distance - 400.0) / 110.0) ** 2)
        speed -= 170.0 * exp(-((distance - 800.0) / 110.0) ** 2)
        samples.distance_m.append(round(distance, 2))
        samples.time_s.append(round(elapsed, 4))
        samples.speed_kmh.append(round(speed, 2))
        samples.throttle.append(1.0 if speed > 250 else 0.0)
        samples.brake.append(1.0 if speed < 250 else 0.0)
        samples.steer.append(0.0)
        samples.gear.append(4)
        samples.rpm.append(7000.0)
        samples.fuel_l.append(10.0)
        samples.virtual_energy.append(0.8)
        samples.delta_best_s.append(0.0)
        samples.tyre_temp_c.append([80.0, 85.0, 80.0] * 4)
        samples.tyre_pressure_kpa.append([200.0] * 4)
        samples.tyre_wear_raw.append([0.10, 0.11, 0.12, 0.13])
        samples.pos_x.append(0.0)
        samples.pos_z.append(0.0)
        distance += 5.0
        elapsed += 5.0 / (speed / 3.6)
    # Scale the trace to the real lap time.
    factor = (lap_ms / 1000.0) / max(elapsed, 1e-6)
    samples.time_s = [round(value * factor, 4) for value in samples.time_s]
    return samples


def add_session(
    app,
    session_id: str,
    times: list[int],
    *,
    start: datetime | None = None,
    stints: list[int] | None = None,
) -> SessionSummary:
    session = SessionSummary(
        id=session_id,
        started_at=start or datetime.now(timezone.utc),
        car="Ferrari 499P",
        car_class="Hypercar",
        track="Circuit de la Sarthe",
        session_type="practice",
    )
    app.state.store.create_session(session)
    for index, lap_ms in enumerate(times):
        lap_id = f"{session_id}-lap-{index}"
        lap = LapSummary(
            id=lap_id,
            session_id=session_id,
            lap_number=index + 1,
            lap_time_ms=lap_ms,
            sector1_ms=lap_ms // 3,
            sector2_ms=lap_ms // 3,
            sector3_ms=lap_ms - 2 * (lap_ms // 3),
            valid=True,
            stint_number=(stints[index] if stints else 1),
            started_at=session.started_at + timedelta(seconds=index * 130),
            car=session.car,
            track=session.track,
            fuel_used_l=2.0,
            fuel_end_l=10.0,
            ve_end=0.8,
            top_speed_kmh=310.0,
        )
        app.state.store.add_lap(session, lap, make_trace(lap_id, lap_ms))
    return session


def test_setup_sync_import_export_and_auto_link(tmp_path) -> None:
    app = create_app(make_config(tmp_path))
    with TestClient(app) as client:
        sync = client.post(
            "/api/setups/sync",
            json={
                "setups": [
                    {
                        "external_id": "phone-1",
                        "name": "Spa Low Drag",
                        "car": "Ferrari 499P",
                        "track": "Circuit de la Sarthe",
                        "payload": "Heckflügel=3\nDruck=200",
                        "origin": "android",
                    }
                ]
            },
        )
        assert sync.status_code == 200
        assert sync.json()["created"] == 1
        setup_id = sync.json()["setups"][0]["id"]

        again = client.post(
            "/api/setups/sync",
            json={
                "setups": [
                    {
                        "external_id": "phone-1",
                        "name": "Spa Low Drag v2",
                        "car": "Ferrari 499P",
                        "track": "Circuit de la Sarthe",
                        "payload": "Heckflügel=4",
                        "origin": "android",
                    }
                ]
            },
        )
        assert again.json()["created"] == 0
        assert again.json()["updated"] == 1
        assert again.json()["total"] == 1
        changed_at = again.json()["setups"][0]["updated_at"]

        unchanged = client.post(
            "/api/setups/sync",
            json={
                "setups": [
                    {
                        "external_id": "phone-1",
                        "name": "Spa Low Drag v2",
                        "car": "Ferrari 499P",
                        "track": "Circuit de la Sarthe",
                        "payload": "Heckflügel=4",
                        "origin": "android",
                    }
                ]
            },
        )
        assert unchanged.json()["created"] == 0
        assert unchanged.json()["updated"] == 0
        assert unchanged.json()["unchanged"] == 1
        assert unchanged.json()["setups"][0]["updated_at"] == changed_at
        assert unchanged.json()["setups"][0]["origin"] == "android"

        exported = client.get(f"/api/setups/{setup_id}/export")
        assert exported.status_code == 200
        assert "Heckflügel=4" in exported.text

        # A setup created on the PC is pulled by the app under its bridge id and
        # pushed back later; that must update it, not duplicate it.
        bridge_setup = client.post(
            "/api/setups", json={"name": "PC Setup", "payload": "Druck=200"}
        ).json()
        assert bridge_setup["external_id"] == bridge_setup["id"]
        roundtrip = client.post(
            "/api/setups/sync",
            json={
                "setups": [
                    {
                        "external_id": bridge_setup["id"],
                        "name": "PC Setup from phone",
                        "payload": "Druck=210",
                        "origin": "android",
                    }
                ]
            },
        )
        assert roundtrip.json()["updated"] == 1
        assert roundtrip.json()["total"] == 2

        imported = client.post(
            "/api/setups/import",
            json={
                "text": '{"VehicleSettings": {"Aero": {"RearWing": 5, "FrontWing": 2}}}',
                "name": "Import",
                "filename": "car.svm",
            },
        )
        assert imported.status_code == 200
        assert "5" in imported.json()["values"]["VehicleSettings/Aero/RearWing"]

        start = datetime.now(timezone.utc) + timedelta(minutes=5)
        add_session(app, "auto-1", [100_000, 101_000], start=start)
        linked = client.post("/api/setups/auto-link")
        assert linked.status_code == 200
        payload = linked.json()
        assert any(item["session_id"] == "auto-1" for item in payload["linked"])

        compare = client.get(
            f"/api/setups/compare?left={setup_id}&right={setup_id}&mode=lap"
        )
        assert compare.status_code == 400


def test_comparison_filters_and_fairness(tmp_path) -> None:
    app = create_app(make_config(tmp_path))
    with TestClient(app) as client:
        left = client.post(
            "/api/setups",
            json={
                "name": "A",
                "car": "Ferrari 499P",
                "track": "Circuit de la Sarthe",
                "payload": "Flügel=3",
            },
        ).json()
        right = client.post(
            "/api/setups",
            json={
                "name": "B",
                "car": "Ferrari 499P",
                "track": "Circuit de la Sarthe",
                "payload": "Flügel=5",
            },
        ).json()
        add_session(app, "fair-1", [100_000, 101_000, 102_000], stints=[1, 1, 1])
        add_session(app, "fair-2", [99_000, 100_000, 101_000], stints=[2, 2, 2])
        client.post(f"/api/setups/{left['id']}/link", json={"session_id": "fair-1", "stint_number": 1})
        client.post(f"/api/setups/{right['id']}/link", json={"session_id": "fair-2", "stint_number": 2})

        response = client.get(
            f"/api/setups/compare?left={left['id']}&right={right['id']}&mode=stint"
            "&car=Ferrari&track=Sarthe&min_laps=2&conditions=dry"
        )
        assert response.status_code == 200
        fairness = response.json()["fairness"]
        assert fairness["comparable"] is True
        assert fairness["same_car"] is True
        assert fairness["same_track"] is True

        mismatched = client.get(
            f"/api/setups/compare?left={left['id']}&right={right['id']}&mode=stint"
            "&track=Monza"
        )
        assert mismatched.status_code == 200
        assert mismatched.json()["fairness"]["comparable"] is False


def test_report_forecast_weather_progress_and_coaching(tmp_path) -> None:
    app = create_app(make_config(tmp_path))
    with TestClient(app) as client:
        session = add_session(app, "analysis-1", [100_000, 101_000, 99_000])

        report = client.get("/api/sessions/analysis-1/report")
        assert report.status_code == 200
        payload = report.json()
        assert payload["best_lap_ms"] == 99_000
        assert "analysis-1" not in payload["markdown"] or "Bericht" in payload["markdown"]

        markdown = client.get("/api/sessions/analysis-1/report.md")
        assert markdown.status_code == 200
        assert "99" in markdown.text

        saved = client.post("/api/sessions/analysis-1/report")
        assert saved.status_code == 200
        assert saved.json()["path"].endswith(".md")

        forecast = client.get(
            "/api/sessions/analysis-1/forecast?target_laps=20&fuel_l=10&fuel_capacity_l=68&virtual_energy=0.8"
        )
        assert forecast.status_code == 200
        data = forecast.json()
        assert data["fuel_per_lap_l"] == 2.0
        assert data["laps_to_fuel"] == 5
        assert data["limiting"] == "fuel"
        assert data["can_finish"] is False

        weather = client.get("/api/weather/plan?session_id=analysis-1&rain=0.1&wetness=0.1")
        assert weather.status_code == 200
        assert weather.json()["state"] == "feucht"

        progress = client.get("/api/progress?track=Sarthe&car=Ferrari")
        assert progress.status_code == 200
        assert progress.json()["session_count"] >= 1
        assert progress.json()["best_ms"] == 99_000

        target = session.laps[0]
        reference = session.laps[2]
        coaching = client.get(f"/api/laps/{target.id}/coaching?reference={reference.id}")
        assert coaching.status_code == 200
        assert coaching.json()["corner_count"] >= 1

        advice = client.get("/api/engineer/advice")
        assert advice.status_code == 200
        assert isinstance(advice.json(), list)

