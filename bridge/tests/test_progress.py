from __future__ import annotations

from datetime import datetime, timedelta, timezone

from lmu_bridge.models import Conditions, LapSummary, SessionSummary
from lmu_bridge.progress import progress_history


def make_session(
    session_id: str,
    day: int,
    times: list[int],
    *,
    track: str = "Circuit de la Sarthe",
    car: str = "Ferrari 499P",
    rain: float = 0.0,
    wetness: float = 0.0,
    invalid_faster: bool = False,
    out_lap_faster: bool = False,
) -> SessionSummary:
    session = SessionSummary(
        id=session_id,
        started_at=datetime(2026, 1, day, 12, 0, tzinfo=timezone.utc),
        track=track,
        car=car,
        session_type="practice",
    )
    for index, time_ms in enumerate(times):
        session.laps.append(
            LapSummary(
                id=f"{session_id}-{index}",
                session_id=session_id,
                lap_number=index + 1,
                lap_time_ms=time_ms,
                valid=True,
                track=track,
                car=car,
                started_at=session.started_at + timedelta(seconds=index * 120),
                conditions=Conditions(rain=rain, wetness=wetness),
            )
        )
    if invalid_faster:
        session.laps.append(
            LapSummary(
                id=f"{session_id}-invalid",
                session_id=session_id,
                lap_number=99,
                lap_time_ms=1_000,
                valid=False,
                track=track,
                car=car,
            )
        )
    if out_lap_faster:
        session.laps.append(
            LapSummary(
                id=f"{session_id}-out",
                session_id=session_id,
                lap_number=100,
                lap_time_ms=2_000,
                out_lap=True,
                track=track,
                car=car,
            )
        )
    return session


def test_progress_improvement_and_trend() -> None:
    sessions = [
        make_session("s1", 1, [100_000, 101_000], invalid_faster=True, out_lap_faster=True),
        make_session("s2", 2, [99_000, 98_500]),
        make_session("s3", 3, [97_000, 97_500]),
    ]
    history = progress_history(sessions)

    assert history.session_count == 3
    assert [point.best_lap_ms for point in history.points] == [100_000, 98_500, 97_000]
    assert history.first_ms == 100_000
    assert history.last_ms == 97_000
    assert history.best_ms == 97_000
    assert history.improvement_ms == 3_000
    assert history.trend == "schneller"


def test_progress_trend_langsamer_and_gleich() -> None:
    slower = progress_history(
        [
            make_session("s1", 1, [95_000]),
            make_session("s2", 2, [96_000]),
            make_session("s3", 3, [97_000]),
        ]
    )
    assert slower.trend == "langsamer"
    assert slower.improvement_ms == -2_000

    same = progress_history(
        [
            make_session("s1", 1, [95_000]),
            make_session("s2", 2, [95_020]),
            make_session("s3", 3, [95_010]),
        ]
    )
    assert same.trend == "gleich"


def test_progress_filters_track_car_and_weather() -> None:
    sessions = [
        make_session("s1", 1, [100_000], track="Spa", car="Porsche 963"),
        make_session("s2", 2, [95_000], track="Monza", car="Ferrari 499P"),
        make_session("s3", 3, [105_000], track="Monza", car="Ferrari 499P", rain=0.8, wetness=0.8),
    ]

    spa = progress_history(sessions, track="spa")
    assert [point.session_id for point in spa.points] == ["s1"]

    monza = progress_history(sessions, track="MONZA", car="ferrari")
    assert [point.session_id for point in monza.points] == ["s2", "s3"]

    dry = progress_history(sessions, track="Monza", car="Ferrari", wet=False)
    assert [point.session_id for point in dry.points] == ["s2"]

    wet = progress_history(sessions, wet=True)
    assert [point.session_id for point in wet.points] == ["s3"]


def test_progress_empty_and_single_session() -> None:
    empty = progress_history([])
    assert empty.points == []
    assert empty.trend == "zu wenig Daten"
    assert empty.improvement_ms is None
    assert empty.best_ms is None

    one = progress_history([make_session("s1", 1, [100_000])])
    assert one.session_count == 1
    assert one.improvement_ms is None
    assert one.trend == "zu wenig Daten"
