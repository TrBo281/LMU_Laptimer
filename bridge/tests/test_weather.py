from __future__ import annotations

import pytest

from lmu_bridge.models import Conditions, LapSummary
from lmu_bridge.weather import crossover_advice, plan_weather


def lap(
    lap_id: str,
    time_ms: int,
    *,
    track: str = "Circuit de la Sarthe",
    car: str = "Ferrari 499P",
    rain: float = 0.0,
    wetness: float = 0.0,
    fuel: float = 3.1,
    valid: bool = True,
    out_lap: bool = False,
) -> LapSummary:
    return LapSummary(
        id=lap_id,
        session_id="s1",
        lap_number=1,
        lap_time_ms=time_ms,
        track=track,
        car=car,
        fuel_used_l=fuel,
        valid=valid,
        out_lap=out_lap,
        conditions=Conditions(rain=rain, wetness=wetness),
    )


def test_weather_states_follow_rain_and_wetness() -> None:
    assert plan_weather([], 0.0, 0.0).state == "trocken"
    assert plan_weather([], 0.0, 0.2).state == "feucht"
    assert plan_weather([], 0.1, 0.0).state == "feucht"
    assert plan_weather([], 0.0, 0.5).state == "nass"
    assert plan_weather([], 0.8, 0.0).state == "nass"


def test_wet_vs_dry_lap_delta_and_tyre() -> None:
    laps = [
        lap("dry", 100_000, fuel=3.0),
        lap("wet", 110_000, rain=0.7, wetness=0.7, fuel=3.3),
    ]
    plan = plan_weather(laps, rain=0.8, wetness=0.8, track="Sarthe", car="Ferrari")

    assert plan.state == "nass"
    assert plan.tyre == "Regenreifen"
    assert plan.dry_best_ms == 100_000
    assert plan.wet_best_ms == 110_000
    assert plan.expected_delta_s == pytest.approx(10.0)
    assert plan.confidence == "hoch"
    assert plan.fuel_delta_l == pytest.approx(0.158, abs=0.001)
    assert any("Starkregen" in note for note in plan.notes)


def test_weather_filters_track_and_car() -> None:
    laps = [
        lap("a", 90_000, track="Monza", car="Ferrari 499P"),
        lap("b", 100_000, track="Spa", car="Porsche 963"),
    ]
    plan = plan_weather(laps, 0.0, 0.0, track="monza", car="ferrari")
    assert plan.dry_best_ms == 90_000


def test_weather_without_wet_reference_keeps_delta_empty() -> None:
    plan = plan_weather([lap("dry", 100_000)], 0.2, 0.2)
    assert plan.dry_best_ms == 100_000
    assert plan.wet_best_ms is None
    assert plan.expected_delta_s is None
    assert plan.confidence == "mittel"
    assert any("nasse Referenzrunde" in note for note in plan.notes)
    assert "0,35" in plan.recommendation


def test_crossover_advice_mentions_threshold() -> None:
    assert "0,35" in crossover_advice(plan_weather([], 0.0, 0.0))
    assert "0,35" in crossover_advice(plan_weather([], 0.0, 0.5))
