from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from lmu_bridge.models import Conditions, LapSamples, LapSummary, SessionSummary
from lmu_bridge.report import build_report, compare_stints, render_markdown
from lmu_bridge.setups import Setup, SetupLink


def make_lap(
    lap_id: str,
    *,
    lap_time_ms: int,
    stint: int,
    lap_number: int,
    valid: bool = True,
    out_lap: bool = False,
    sector: int | None = None,
    start: datetime | None = None,
) -> LapSummary:
    s1 = sector or lap_time_ms // 3
    return LapSummary(
        id=lap_id,
        session_id="s1",
        lap_number=lap_number,
        lap_time_ms=lap_time_ms,
        sector1_ms=s1,
        sector2_ms=s1,
        sector3_ms=lap_time_ms - 2 * s1,
        valid=valid,
        out_lap=out_lap,
        stint_number=stint,
        started_at=start or datetime.now(timezone.utc),
        car="Ferrari 499P",
        track="Circuit de la Sarthe",
        session_type="practice",
        fuel_used_l=3.1,
        ve_used=0.031,
        top_speed_kmh=320.0,
        tyre_compound_front="medium",
        conditions=Conditions(air_temp_c=22.0, track_temp_c=30.0, rain=0.0, wetness=0.0),
    )


def make_session() -> SessionSummary:
    base = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
    session = SessionSummary(
        id="s1",
        started_at=base,
        car="Ferrari 499P",
        car_class="Hypercar",
        track="Circuit de la Sarthe",
        session_type="practice",
    )
    session.laps = [
        make_lap("out", lap_time_ms=150_000, stint=1, lap_number=0, out_lap=True, start=base),
        make_lap("a", lap_time_ms=101_000, stint=1, lap_number=1, start=base + timedelta(seconds=150)),
        make_lap("b", lap_time_ms=100_000, stint=1, lap_number=2, start=base + timedelta(seconds=251)),
        make_lap("c", lap_time_ms=102_000, stint=1, lap_number=3, start=base + timedelta(seconds=351)),
        make_lap("d", lap_time_ms=99_000, stint=2, lap_number=4, start=base + timedelta(seconds=453)),
        make_lap("e", lap_time_ms=98_000, stint=2, lap_number=5, start=base + timedelta(seconds=552)),
        make_lap("bad", lap_time_ms=80_000, stint=2, lap_number=6, valid=False, start=base + timedelta(seconds=650)),
    ]
    return session


def test_report_summarizes_session_and_setup() -> None:
    session = make_session()
    setup = Setup(id="setup-1", name="Low Drag", car="Ferrari 499P")
    links = [SetupLink(session_id="s1", stint_number=2, setup_id="setup-1")]

    report = build_report(session, [setup], links)

    assert report.session_id == "s1"
    assert report.lap_count == 6
    assert report.valid_laps == 5
    assert report.best_lap_ms == 98_000
    assert report.top_speed_kmh == 320.0
    assert report.conditions.startswith("trocken")
    assert len(report.stints) == 2
    assert report.stints[0].best_lap_ms == 100_000
    assert report.stints[0].setup_name == ""
    assert report.stints[1].setup_name == "Low Drag"
    assert report.stints[1].lap_count == 3
    assert report.stints[1].best_lap_ms == 98_000
    assert any("Outlap" in note for note in report.notes)
    assert any("Stint 1" in note for note in report.notes)

    assert report.markdown
    assert "Circuit de la Sarthe" in report.markdown
    assert "1:38.000" in report.markdown
    assert "Low Drag" in report.markdown
    assert "Stint" in report.markdown
    assert render_markdown(report).startswith("# Session-Bericht")


def test_report_without_valid_laps() -> None:
    session = SessionSummary(
        id="empty",
        started_at=datetime.now(timezone.utc),
        track="Monza",
        car="BMW M4",
        session_type="race",
    )
    session.laps = [make_lap("bad", lap_time_ms=0, stint=1, lap_number=1, valid=False)]

    report = build_report(session)

    assert report.lap_count == 0
    assert report.valid_laps == 0
    assert report.best_lap_ms is None
    assert report.stints == []
    assert any("Keine gültige Runde" in note for note in report.notes)
    assert "Keine Runden gespeichert" in report.markdown


def make_wear_samples(lap_id: str, start: float, end: float) -> LapSamples:
    samples = LapSamples(lap_id=lap_id, sample_hz=1.0)
    samples.tyre_wear_raw = [[start] * 4, [end] * 4]
    return samples


def test_stint_comparison_puts_pace_fuel_ve_and_tyres_side_by_side() -> None:
    session = make_session()
    samples = {
        "a": make_wear_samples("a", 0.10, 0.11),
        "b": make_wear_samples("b", 0.11, 0.12),
        "c": make_wear_samples("c", 0.12, 0.13),
        "d": make_wear_samples("d", 0.20, 0.21),
        "e": make_wear_samples("e", 0.21, 0.22),
        "bad": make_wear_samples("bad", 0.22, 0.23),
    }

    comparison = compare_stints(session, 1, 2, samples.get)

    assert comparison.left.lap_count == 3
    assert comparison.left.valid_laps == 3
    assert comparison.left.avg_lap_ms == 101_000.0
    assert comparison.left.stddev_ms == 816.5
    assert comparison.left.fuel_per_lap_l == 3.1
    assert comparison.left.ve_per_lap == 0.031
    assert comparison.left.wear_used_pct["VL"] == 3.0

    # The invalid lap still burns fuel and wears tyres, but stays out of pace.
    assert comparison.right.lap_count == 3
    assert comparison.right.valid_laps == 2
    assert comparison.right.avg_lap_ms == 98_500.0
    assert comparison.right.stddev_ms == 500.0
    assert comparison.right.wear_used_pct["HR"] == 3.0
    assert comparison.delta.avg_lap_ms == -2_500.0
    assert comparison.delta.stddev_ms == -316.5
    assert comparison.delta.fuel_per_lap_l == 0.0
    assert comparison.delta.ve_per_lap == 0.0
    assert comparison.delta.wear_used_pct["VL"] == 0.0
    assert comparison.notes == []


def test_stint_comparison_without_samples_reports_missing_tyres() -> None:
    comparison = compare_stints(make_session(), 1, 2)

    assert comparison.left.wear_used_pct == {}
    assert comparison.delta.wear_used_pct == {}
    assert comparison.delta.avg_lap_ms == -2_500.0
    assert any("50-Hz" in note for note in comparison.notes)


def make_second_session() -> SessionSummary:
    base = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)
    session = SessionSummary(
        id="s2",
        started_at=base,
        car="Ferrari 499P",
        car_class="Hypercar",
        track="Circuit de la Sarthe",
        session_type="qualifying",
    )
    session.laps = [
        make_lap("f", lap_time_ms=97_000, stint=1, lap_number=1, start=base),
        make_lap(
            "g",
            lap_time_ms=96_000,
            stint=1,
            lap_number=2,
            start=base + timedelta(seconds=98),
        ),
    ]
    return session


def test_stint_comparison_can_take_b_from_another_session() -> None:
    comparison = compare_stints(
        make_session(), 1, 1, right_session=make_second_session()
    )

    assert comparison.left.avg_lap_ms == 101_000.0
    assert comparison.right.avg_lap_ms == 96_500.0
    assert comparison.delta.avg_lap_ms == -4_500.0
    assert comparison.left.wear_used_pct == {}
    assert comparison.right.wear_used_pct == {}
    assert any(note.startswith("A:") for note in comparison.notes)
    assert any(note.startswith("B:") for note in comparison.notes)


def test_stint_comparison_needs_same_track_and_car() -> None:
    other = make_second_session()
    other.track = "Monza"

    with pytest.raises(ValueError):
        compare_stints(make_session(), 1, 1, right_session=other)
