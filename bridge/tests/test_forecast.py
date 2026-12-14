from __future__ import annotations

from datetime import datetime, timedelta, timezone

from lmu_bridge.forecast import forecast_for_session, forecast_stint
from lmu_bridge.models import LapSamples, LapSummary, SessionSummary


def make_lap(
    lap_id: str,
    *,
    lap_time_ms: int = 100_000,
    stint: int = 1,
    valid: bool = True,
    out_lap: bool = False,
    fuel: float = 2.0,
    ve: float = 0.02,
) -> LapSummary:
    return LapSummary(
        id=lap_id,
        session_id="s1",
        lap_number=1,
        lap_time_ms=lap_time_ms,
        valid=valid,
        out_lap=out_lap,
        stint_number=stint,
        fuel_used_l=fuel,
        ve_used=ve,
        top_speed_kmh=300.0,
    )


def make_samples(lap_id: str, start: float, end: float) -> LapSamples:
    steps = 5
    values = [
        [start + (end - start) * index / (steps - 1)] * 4 for index in range(steps)
    ]
    return LapSamples(lap_id=lap_id, sample_hz=50.0, tyre_wear_raw=values)


def test_forecast_limits_fuel_and_target() -> None:
    laps = [
        make_lap("l1", fuel=2.0, lap_time_ms=100_000),
        make_lap("l2", fuel=2.0, lap_time_ms=101_000),
        make_lap("l3", fuel=2.0, lap_time_ms=99_000),
        make_lap("l4", fuel=2.0, lap_time_ms=100_500),
    ]
    samples = {
        f"l{index}": make_samples(f"l{index}", 0.10 + 0.02 * (index - 1), 0.12 + 0.02 * (index - 1))
        for index in range(1, 5)
    }

    forecast = forecast_stint(
        laps,
        samples.get,
        fuel_l=10.0,
        fuel_capacity_l=68.0,
        virtual_energy=1.0,
        target_laps=6,
    )

    assert forecast.lap_count == 4
    assert forecast.fuel_per_lap_l == 2.0
    assert forecast.ve_per_lap == 0.02
    assert forecast.laps_to_fuel == 5
    assert forecast.laps_to_ve == 50
    assert forecast.limiting == "fuel"
    assert forecast.can_finish is False
    assert forecast.pit_window_lap == 9
    assert forecast.wear_used_pct["VL"] == 8.0
    assert forecast.wear_per_lap_pct["VL"] == 2.0
    assert forecast.tyre_remaining_pct["VL"] == 82.0
    assert forecast.laps_to_tyres == 31
    assert any("Tank" in note for note in forecast.notes)
    assert any("reicht nicht" in note for note in forecast.notes)


def test_forecast_ignores_outlaps_and_invalid_laps() -> None:
    laps = [
        make_lap("out", out_lap=True, fuel=9.0, lap_time_ms=150_000),
        make_lap("bad", valid=False, fuel=20.0, lap_time_ms=90_000),
        make_lap("good1", fuel=3.0, lap_time_ms=100_000),
        make_lap("good2", fuel=3.0, lap_time_ms=101_000),
    ]

    forecast = forecast_stint(
        laps,
        None,
        fuel_l=9.0,
        fuel_capacity_l=68.0,
        virtual_energy=0.1,
    )

    assert forecast.lap_count == 2
    assert forecast.fuel_per_lap_l == 3.0
    assert forecast.laps_to_fuel == 3
    assert forecast.can_finish is None
    assert forecast.pit_window_lap == 5


def test_forecast_without_laps_returns_notes() -> None:
    forecast = forecast_stint([], None, fuel_l=5.0, fuel_capacity_l=68.0, virtual_energy=0.5)

    assert forecast.lap_count == 0
    assert forecast.fuel_per_lap_l is None
    assert forecast.laps_to_fuel is None
    assert forecast.limiting == ""
    assert forecast.notes


def test_forecast_for_session_uses_last_stint() -> None:
    session = SessionSummary(
        id="s1",
        started_at=datetime.now(timezone.utc) - timedelta(hours=1),
        car="Ferrari 499P",
        track="Sarthe",
    )
    session.laps = [
        make_lap("a", stint=1, fuel=4.0),
        make_lap("b", stint=2, fuel=2.5),
        make_lap("c", stint=2, fuel=2.5),
    ]

    forecast = forecast_for_session(
        session,
        None,
        fuel_l=5.0,
        fuel_capacity_l=68.0,
        virtual_energy=0.2,
    )

    assert forecast.lap_count == 2
    assert forecast.fuel_per_lap_l == 2.5
    assert forecast.laps_to_fuel == 2
