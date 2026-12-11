"""Race calls: which sentences the announcer produces and when."""

from __future__ import annotations

from lmu_bridge.models import LiveSnapshot
from lmu_bridge.voice import RaceAnnouncer, speak_time


class Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value


def snapshot(**overrides) -> LiveSnapshot:
    data = {
        "connected": True,
        "track": "Circuit de la Sarthe",
        "car": "Ferrari 499P",
        "flag": "green",
        "flag_detail": "Strecke frei",
        "lap_number": 5,
        "best_lap_s": 100.0,
        "fuel_l": 30.0,
        "fuel_per_lap_stint": 3.0,
        "stint_number": 1,
        "session_time_remaining_s": 3600.0,
    }
    data.update(overrides)
    return LiveSnapshot(**data)


def test_speak_time_uses_minutes_and_comma() -> None:
    assert speak_time(99.2) == "1 Minute 39,2 Sekunden"
    assert speak_time(34.56) == "34,6 Sekunden"


def test_flags_are_announced_once_per_change() -> None:
    clock = Clock()
    announcer = RaceAnnouncer(clock=clock, flag_cooldown=0.0)
    assert announcer.poll(snapshot()) == []
    assert announcer.poll(snapshot(flag="yellow", flag_detail="Sektor 2")) == [
        "Gelbe Flagge. Sektor 2."
    ]
    assert announcer.poll(snapshot(flag="yellow", flag_detail="Sektor 2")) == []
    clock.value = 10.0
    assert announcer.poll(snapshot()) == ["Grüne Flagge. Strecke frei."]


def test_safety_car_wording() -> None:
    announcer = RaceAnnouncer(clock=Clock(), flag_cooldown=0.0)
    announcer.poll(snapshot())
    messages = announcer.poll(snapshot(flag="yellow", flag_detail="FCY / Safety Car"))
    assert messages == ["Gelbe Flagge. Safety Car."]


def test_fuel_warnings_from_remaining_laps() -> None:
    announcer = RaceAnnouncer(clock=Clock())
    assert announcer.poll(snapshot(fuel_l=30.0)) == []
    assert announcer.poll(snapshot(fuel_l=8.7)) == ["Kraftstoff reicht noch 2,9 Runden."]
    assert announcer.poll(snapshot(fuel_l=8.7)) == []
    assert announcer.poll(snapshot(fuel_l=4.2)) == [
        "Kraftstoff reicht noch 1,4 Runden. Tanken einplanen."
    ]
    assert announcer.poll(snapshot(fuel_l=2.1)) == ["Kraftstoff fast leer. Box diese Runde."]
    # Refuelling rearms the warnings for the next stint.
    assert announcer.poll(snapshot(fuel_l=60.0)) == []
    assert announcer.poll(snapshot(fuel_l=6.0)) == ["Kraftstoff reicht noch 2,0 Runden."]


def test_fuel_is_silent_in_the_pits() -> None:
    announcer = RaceAnnouncer(clock=Clock())
    assert announcer.poll(snapshot(fuel_l=1.0, in_pits=True)) == []


def test_new_best_lap_is_announced() -> None:
    announcer = RaceAnnouncer(clock=Clock())
    assert announcer.poll(snapshot(best_lap_s=100.0)) == []
    assert announcer.poll(snapshot(best_lap_s=99.2, lap_number=6)) == [
        "Neue Bestzeit: 1 Minute 39,2 Sekunden."
    ]
    assert announcer.poll(snapshot(best_lap_s=99.2, lap_number=6)) == []


def test_session_time_warnings() -> None:
    announcer = RaceAnnouncer(clock=Clock())
    assert announcer.poll(snapshot(session_time_remaining_s=600)) == []
    assert announcer.poll(snapshot(session_time_remaining_s=299)) == ["Noch 5 Minuten."]
    assert announcer.poll(snapshot(session_time_remaining_s=59)) == ["Noch eine Minute."]
    assert announcer.poll(snapshot(session_time_remaining_s=59)) == []


def test_penalties_and_pit_stops_only_on_change() -> None:
    announcer = RaceAnnouncer(clock=Clock())
    assert announcer.poll(snapshot(penalties=1, pit_stops=0)) == []
    assert announcer.poll(snapshot(penalties=2, pit_stops=1, last_pit_s=38.0)) == [
        "Neue Strafe: 2.",
        "Boxenstopp: 38 Sekunden.",
    ]


def test_no_calls_without_telemetry() -> None:
    announcer = RaceAnnouncer(clock=Clock())
    assert announcer.poll(LiveSnapshot(connected=False)) == []
