from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from lmu_bridge.api import create_app
from lmu_bridge.config import Config
from lmu_bridge.models import LapSamples, LapSummary, SessionSummary
from lmu_bridge.setups import (
    Setup,
    SetupFilters,
    SetupInput,
    SetupLink,
    SetupStore,
    auto_link,
    compare_setups,
    parse_values,
)


def test_parse_values_accepts_equals_colon_and_comma_decimals() -> None:
    text = """
    Heckflügel = 3
    Sturz VR: -1,8
    # Kommentar
    Reifendruck=200
    """
    values = parse_values(text)
    assert values["Heckflügel"] == "3"
    assert values["Sturz VR"] == "-1,8"
    assert values["Reifendruck"] == "200"
    assert len(values) == 3


def test_store_roundtrip_links_and_delete(tmp_path) -> None:
    store = SetupStore(tmp_path)
    left = store.save(SetupInput(name="Low Drag", car="Ferrari", payload="Flügel=3\nDruck=200"))
    right = store.save(SetupInput(name="High Downforce", car="Ferrari", values={"Flügel": "5"}))
    assert left is not None and right is not None
    assert store.link(left.id, "session-1", 1) is True
    assert store.link_for("session-1", 1) == left.id

    reloaded = SetupStore(tmp_path)
    assert {setup.name for setup in reloaded.list_setups()} == {"Low Drag", "High Downforce"}
    assert reloaded.links() == [
        SetupLink(session_id="session-1", stint_number=1, setup_id=left.id)
    ]

    updated = reloaded.save(SetupInput(name="Low Drag v2", payload="Flügel=4"), left.id)
    assert updated is not None and updated.name == "Low Drag v2"
    assert updated.created_at == left.created_at

    assert reloaded.delete(left.id) is True
    assert reloaded.links() == []
    assert reloaded.get_setup(left.id) is None


def make_session(
    session_id: str,
    stints: dict[int, list[int]],
    *,
    start: datetime | None = None,
) -> SessionSummary:
    session = SessionSummary(
        id=session_id,
        started_at=start or datetime.now(timezone.utc),
        car="Ferrari 499P",
        car_class="Hypercar",
        track="Circuit de la Sarthe",
        session_type="practice",
    )
    lap_number = 1
    for stint, times in stints.items():
        for index, time_ms in enumerate(times):
            session.laps.append(
                LapSummary(
                    id=f"{session_id}-{stint}-{index}",
                    session_id=session_id,
                    lap_number=lap_number,
                    lap_time_ms=time_ms,
                    sector1_ms=time_ms // 3,
                    sector2_ms=time_ms // 3,
                    sector3_ms=time_ms - 2 * (time_ms // 3),
                    valid=True,
                    stint_number=stint,
                    started_at=session.started_at + timedelta(seconds=lap_number * 100),
                    car="Ferrari 499P",
                    track="Circuit de la Sarthe",
                    fuel_used_l=3.1,
                    ve_used=0.031,
                    top_speed_kmh=330.0 + index,
                    avg_speed_kmh=205.0,
                )
            )
            lap_number += 1
    return session


def test_compare_best_lap_and_parameter_diff() -> None:
    session = make_session("s1", {1: [100_000, 101_000, 99_000], 2: [95_000, 96_000]})
    left = Setup(id="a", name="A", values={"Heckflügel": "3", "Druck": "200"})
    right = Setup(id="b", name="B", values={"Heckflügel": "5", "Druck": "200"})
    links = [
        SetupLink(session_id="s1", stint_number=1, setup_id="a"),
        SetupLink(session_id="s1", stint_number=2, setup_id="b"),
    ]

    comparison = compare_setups(left, right, [session], links, mode="lap")

    assert comparison.left.best_lap_ms == 99_000
    assert comparison.right.best_lap_ms == 95_000
    assert comparison.delta["best_lap_ms"] == -4_000
    assert comparison.left.lap is not None
    assert comparison.left.lap.lap_time_ms == 99_000
    assert comparison.left.lap_count == 1

    changed = comparison.parameters.changed
    assert len(changed) == 1
    assert changed[0].key == "Heckflügel"
    assert changed[0].delta == 2.0
    assert comparison.parameters.same_count == 1
    assert comparison.parameters.total_keys == 2


def test_compare_stint_average_and_wear() -> None:
    session = make_session("s1", {1: [100_000, 101_000, 99_000], 2: [95_000, 97_000]})
    left = Setup(id="a", name="A")
    right = Setup(id="b", name="B")
    links = [
        SetupLink(session_id="s1", stint_number=1, setup_id="a"),
        SetupLink(session_id="s1", stint_number=2, setup_id="b"),
    ]
    samples = {
        "s1-1-0": LapSamples(
            lap_id="s1-1-0",
            sample_hz=50.0,
            tyre_wear_raw=[[0.10, 0.11, 0.12, 0.13]],
        ),
        "s1-1-2": LapSamples(
            lap_id="s1-1-2",
            sample_hz=50.0,
            tyre_wear_raw=[[0.16, 0.17, 0.18, 0.19]],
        ),
    }

    comparison = compare_setups(
        left,
        right,
        [session],
        links,
        mode="stint",
        sample_loader=samples.get,
    )

    assert comparison.left.lap_count == 3
    assert comparison.left.avg_lap_ms == 100_000
    assert comparison.left.best_lap_ms == 99_000
    assert comparison.right.lap_count == 2
    assert comparison.right.avg_lap_ms == 96_000
    assert comparison.left.fuel_per_lap_l == 3.1
    assert comparison.left.tyre_wear["VL"].start_pct == 10.0
    assert comparison.left.tyre_wear["VL"].end_pct == 16.0
    assert comparison.left.tyre_wear["VL"].used_pct == 6.0
    assert comparison.delta["wear_VL"] is None


def test_compare_skips_invalid_and_reports_missing_stints() -> None:
    session = make_session("s1", {1: [100_000]})
    session.laps.append(
        LapSummary(
            id="bad",
            session_id="s1",
            lap_number=2,
            lap_time_ms=90_000,
            valid=False,
            stint_number=1,
        )
    )
    left = Setup(id="a", name="A")
    right = Setup(id="b", name="B")
    links = [
        SetupLink(session_id="s1", stint_number=1, setup_id="a"),
        SetupLink(session_id="gone", stint_number=3, setup_id="b"),
    ]

    comparison = compare_setups(left, right, [session], links, mode="stint")

    assert comparison.left.lap_count == 1
    assert comparison.right.lap_count == 0
    assert comparison.right.warnings


def test_external_upsert_is_idempotent(tmp_path) -> None:
    store = SetupStore(tmp_path)
    first = store.upsert_external(
        SetupInput(name="App A", external_id="app-1", origin="app", values={"Flügel": "3"})
    )
    second = store.upsert_external(
        SetupInput(name="App A v2", external_id="app-1", origin="app", values={"Flügel": "4"})
    )

    assert first.id == second.id
    assert len(store.list_setups()) == 1
    assert second.name == "App A v2"
    assert second.origin == "app"
    assert store.external("app-1") is not None
    assert store.external("missing") is None


def test_unchanged_upsert_keeps_timestamp_and_origin(tmp_path) -> None:
    store = SetupStore(tmp_path)
    first = store.upsert_external(
        SetupInput(
            name="App A",
            external_id="app-1",
            origin="android",
            car="Ferrari 499P",
            track="Circuit de la Sarthe",
            values={"Flügel": "3"},
        )
    )
    stamp = first.updated_at
    again = store.upsert_external(
        SetupInput(
            name="App A",
            external_id="app-1",
            origin="android",
            car="Ferrari 499P",
            track="Circuit de la Sarthe",
            values={"Flügel": "3"},
        )
    )
    assert again.updated_at == stamp
    assert again.origin == "android"

    # A bridge setup pushed back unchanged keeps its timestamp and origin.
    bridge = store.save(
        SetupInput(
            name="PC Setup",
            car="Ferrari 499P",
            track="Circuit de la Sarthe",
            values={"Druck": "200"},
        )
    )
    assert bridge is not None
    bridge_stamp = bridge.updated_at
    echo = store.upsert_external(
        SetupInput(
            name="PC Setup",
            external_id=bridge.id,
            origin="android",
            car="Ferrari 499P",
            track="Circuit de la Sarthe",
            values={"Druck": "200"},
        )
    )
    assert echo.updated_at == bridge_stamp
    assert echo.origin == "bridge"

    edited = store.upsert_external(
        SetupInput(
            name="PC Setup",
            external_id=bridge.id,
            origin="android",
            car="Ferrari 499P",
            track="Circuit de la Sarthe",
            values={"Druck": "210"},
        )
    )
    assert edited is not bridge
    assert edited.origin == "android"
    assert edited.values["Druck"] == "210"

    # An old archive without an external id gets one backfilled, but the setup
    # is still unchanged: same timestamp and origin.
    legacy = store.save(
        SetupInput(
            name="Legacy",
            car="Ferrari 499P",
            track="Circuit de la Sarthe",
            values={"Druck": "200"},
        )
    )
    assert legacy is not None
    legacy.external_id = ""
    legacy_stamp = legacy.updated_at
    backfilled = store.upsert_external(
        SetupInput(
            name="Legacy",
            external_id=legacy.id,
            origin="android",
            car="Ferrari 499P",
            track="Circuit de la Sarthe",
            values={"Druck": "200"},
        )
    )
    assert backfilled is legacy
    assert backfilled.external_id == legacy.id
    assert backfilled.updated_at == legacy_stamp
    assert backfilled.origin == "bridge"


def test_auto_link_matches_old_session_after_unchanged_resync(tmp_path) -> None:
    store = SetupStore(tmp_path)
    setup = store.upsert_external(
        SetupInput(
            name="Old App Setup",
            external_id="old-1",
            origin="android",
            car="Ferrari 499P",
            track="Circuit de la Sarthe",
        )
    )
    old = datetime.now(timezone.utc) - timedelta(days=2)
    setup.created_at = old
    setup.updated_at = old

    again = store.upsert_external(
        SetupInput(
            name="Old App Setup",
            external_id="old-1",
            origin="android",
            car="Ferrari 499P",
            track="Circuit de la Sarthe",
        )
    )
    assert again.updated_at == old
    assert again.origin == "android"

    session = make_session("s-old-match", {1: [100_000, 101_000]}, start=old + timedelta(hours=1))
    result = auto_link(store, [session])

    assert len(result.linked) == 1
    assert result.linked[0].setup_id == setup.id
    assert store.link_for("s-old-match", 1) == setup.id


def test_compare_filters_and_fairness() -> None:
    session = make_session("s1", {1: [100_000, 101_000, 102_000], 2: [99_000, 100_000, 101_000]})
    left = Setup(
        id="a",
        name="A",
        car="Ferrari 499P",
        track="Circuit de la Sarthe",
        values={"Bremsdruck": "50", "Heckflügel": "3"},
    )
    right = Setup(
        id="b",
        name="B",
        car="Ferrari 499P",
        track="Circuit de la Sarthe",
        values={"Bremsdruck": "52", "Heckflügel": "3"},
    )
    links = [
        SetupLink(session_id="s1", stint_number=1, setup_id="a"),
        SetupLink(session_id="s1", stint_number=2, setup_id="b"),
    ]

    comparison = compare_setups(left, right, [session], links, mode="stint")

    assert comparison.fairness.comparable is True
    assert comparison.fairness.same_car is True
    assert comparison.fairness.same_track is True
    assert comparison.fairness.same_conditions is True
    assert comparison.fairness.left_laps == 3
    assert comparison.fairness.right_laps == 3
    assert comparison.fairness.confidence in {"mittel", "hoch"}
    assert any("Sicherheitsrelevant" in warning for warning in comparison.fairness.warnings)

    filtered = compare_setups(
        left,
        right,
        [session],
        links,
        mode="stint",
        filters=SetupFilters(track="Monza"),
    )
    assert filtered.fairness.comparable is False
    assert filtered.fairness.left_laps == 0
    assert filtered.fairness.right_laps == 0

    too_long = compare_setups(
        left,
        right,
        [session],
        links,
        mode="stint",
        filters=SetupFilters(min_laps=5),
    )
    assert too_long.fairness.comparable is False
    assert too_long.left.warnings


def test_auto_link_dry_run_and_match(tmp_path) -> None:
    store = SetupStore(tmp_path)
    matching = store.save(
        SetupInput(name="Match", car="Ferrari 499P", track="Circuit de la Sarthe")
    )
    store.save(SetupInput(name="Wrong track", car="Ferrari 499P", track="Monza"))
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    session = make_session("s-auto", {1: [100_000, 101_000]}, start=future)

    preview = auto_link(store, [session], dry_run=True)
    assert preview.dry_run is True
    assert len(preview.linked) == 1
    assert preview.linked[0].setup_id == matching.id
    assert store.links() == []

    applied = auto_link(store, [session])
    assert len(applied.linked) == 1
    assert store.link_for("s-auto", 1) == matching.id
    assert applied.skipped == []

    again = auto_link(store, [session])
    assert again.linked == []


def test_auto_link_skips_stint_before_setup(tmp_path) -> None:
    store = SetupStore(tmp_path)
    store.save(SetupInput(name="Fresh", car="Ferrari 499P", track="Circuit de la Sarthe"))
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    session = make_session("s-old", {1: [100_000]}, start=past)

    result = auto_link(store, [session])

    assert result.linked == []
    assert any("kein Setup" in message for message in result.skipped)
    assert store.links() == []


def make_config(tmp_path) -> Config:
    return Config(
        source="demo",
        data_dir=tmp_path,
        require_token=False,
        demo_lap_seconds=40.0,
    )


def test_setup_api_roundtrip_and_compare(tmp_path) -> None:
    app = create_app(make_config(tmp_path))
    with TestClient(app) as client:
        left = client.post(
            "/api/setups",
            json={
                "name": "Low Drag",
                "car": "Ferrari 499P",
                "track": "Sarthe",
                "payload": "Heckflügel=3\nDruck=200",
            },
        )
        assert left.status_code == 200
        left_id = left.json()["id"]
        right = client.post(
            "/api/setups",
            json={"name": "High Downforce", "values": {"Heckflügel": "5", "Druck": "200"}},
        )
        assert right.status_code == 200
        right_id = right.json()["id"]

        session = make_session("s-api", {1: [100_000, 102_000], 2: [98_000, 99_000]})
        laps = list(session.laps)
        session.laps = []
        app.state.store.create_session(session)
        for lap in laps:
            app.state.store.add_lap(session, lap, None)

        assert client.post(
            f"/api/setups/{left_id}/link",
            json={"session_id": "s-api", "stint_number": 1},
        ).status_code == 200
        assert client.post(
            f"/api/setups/{right_id}/link",
            json={"session_id": "s-api", "stint_number": 2},
        ).status_code == 200

        archive = client.get("/api/setups").json()
        assert len(archive["setups"]) == 2
        assert len(archive["links"]) == 2

        lap_compare = client.get(
            f"/api/setups/compare?left={left_id}&right={right_id}&mode=lap"
        )
        assert lap_compare.status_code == 200
        payload = lap_compare.json()
        assert payload["left"]["best_lap_ms"] == 100_000
        assert payload["right"]["best_lap_ms"] == 98_000
        assert payload["delta"]["best_lap_ms"] == -2_000
        assert payload["parameters"]["changed"][0]["key"] == "Heckflügel"

        stint_compare = client.get(
            f"/api/setups/compare?left={left_id}&right={right_id}&mode=stint"
        )
        assert stint_compare.status_code == 200
        assert stint_compare.json()["left"]["lap_count"] == 2

        updated = client.put(
            f"/api/setups/{left_id}",
            json={"name": "Low Drag v2", "values": {"Heckflügel": "4"}},
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "Low Drag v2"

        assert client.get(f"/api/setups/compare?left={left_id}&right={left_id}").status_code == 400
        assert client.get(
            f"/api/setups/compare?left={left_id}&right={right_id}&mode=fast"
        ).status_code == 400
        assert client.get("/api/setups/compare?left=nope&right=also").status_code == 404
        assert client.post(
            f"/api/setups/{left_id}/link",
            json={"session_id": "nope", "stint_number": 1},
        ).status_code == 404

        assert client.delete(f"/api/setups/link?session_id=s-api&stint_number=1").status_code == 200
        assert client.delete(f"/api/setups/{left_id}").status_code == 200
        assert client.delete(f"/api/setups/{left_id}").status_code == 404
