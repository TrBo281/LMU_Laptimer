from __future__ import annotations

import json

from lmu_bridge.models import Conditions, LapSamples, LapSummary, SessionSummary
from lmu_bridge.repair import backfill_laps, merge_reasons, trace_reasons
from lmu_bridge.store import Store


def samples(distances: list[float], hz: float = 50.0) -> LapSamples:
    return LapSamples(
        lap_id="lap-1",
        sample_hz=hz,
        distance_m=distances,
        time_s=[index / hz for index in range(len(distances))],
    )


def clean_trace(count: int = 40) -> list[float]:
    return [index * 200.0 for index in range(count)]


def test_clean_trace_gives_no_reason() -> None:
    assert trace_reasons(samples(clean_trace())) == []


def test_distance_drop_is_a_teleport() -> None:
    trace = clean_trace()
    trace[20] = 100.0
    assert trace_reasons(samples(trace)) == ["teleport"]


def test_distance_jump_forward_is_a_teleport() -> None:
    trace = clean_trace()
    trace[10] = 4000.0
    assert trace_reasons(samples(trace)) == ["teleport"]


def test_line_crossing_at_the_end_is_no_teleport() -> None:
    trace = clean_trace() + [0.0]
    assert trace_reasons(samples(trace)) == []


def test_short_or_sparse_trace_is_incomplete() -> None:
    assert trace_reasons(samples([0.0, 100.0, 200.0])) == ["incomplete"]
    assert trace_reasons(samples(clean_trace(), hz=2.0)) == ["incomplete"]
    assert trace_reasons(None) == []


def test_merge_keeps_existing_and_only_adds_safe_reasons() -> None:
    assert merge_reasons([], ["teleport"]) == ["teleport"]
    assert merge_reasons(["teleport"], ["teleport"]) == ["teleport"]
    assert merge_reasons(["yellow"], ["incomplete"]) == ["yellow", "incomplete"]
    # Reasons that need more than a trace are never invented here.
    assert merge_reasons([], ["short", "invalidated"]) == []


def make_store(tmp_path, distances: list[float]) -> tuple[Store, LapSummary]:
    store = Store(tmp_path)
    session = SessionSummary(
        id="s1",
        started_at="2026-11-20T14:49:56Z",
        track="Circuit de la Sarthe",
        car="Ferrari 499P",
        session_type="practice",
        conditions=Conditions(),
    )
    store.create_session(session)
    lap = LapSummary(
        id="lap-1",
        session_id="s1",
        lap_number=3,
        lap_time_ms=240_000,
        sector1_ms=80_000,
        sector2_ms=80_000,
        sector3_ms=80_000,
    )
    store.add_lap(
        session,
        lap,
        LapSamples(
            lap_id=lap.id,
            sample_hz=50.0,
            distance_m=distances,
            time_s=[index / 50.0 for index in range(len(distances))],
        ),
    )
    return store, lap


def test_dry_run_changes_no_file(tmp_path) -> None:
    trace = clean_trace()
    trace[20] = 100.0
    store, lap = make_store(tmp_path, trace)
    path = store.sessions_dir / "s1" / "laps" / f"{lap.id}.json"
    before = path.read_text(encoding="utf-8")

    summary = backfill_laps(store, dry_run=True)

    assert summary["dry_run"] is True
    assert summary["changed"] == 1
    assert summary["teleport"] == 1
    assert path.read_text(encoding="utf-8") == before


def test_apply_writes_only_the_reasons(tmp_path) -> None:
    trace = clean_trace()
    trace[20] = 100.0
    store, lap = make_store(tmp_path, trace)
    path = store.sessions_dir / "s1" / "laps" / f"{lap.id}.json"
    before = json.loads(path.read_text(encoding="utf-8"))

    summary = backfill_laps(store, dry_run=False)

    assert summary["changed"] == 1
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after["invalid_reasons"] == ["teleport"]
    for key, value in before.items():
        if key == "invalid_reasons":
            continue
        assert after[key] == value, f"{key} must not change"
    assert after["lap_time_ms"] == 240_000
    assert after["sector1_ms"] == 80_000
    assert after["valid"] is True


def test_second_run_finds_nothing_to_do(tmp_path) -> None:
    trace = clean_trace()
    trace[20] = 100.0
    store, _ = make_store(tmp_path, trace)

    assert backfill_laps(store, dry_run=False)["changed"] == 1

    reloaded = Store(tmp_path)
    assert backfill_laps(reloaded, dry_run=False)["changed"] == 0


def test_lap_with_reasons_is_left_alone(tmp_path) -> None:
    store, lap = make_store(tmp_path, clean_trace())
    lap.invalid_reasons = ["yellow"]
    store.add_lap(store.get_session("s1"), lap, None)

    assert backfill_laps(store, dry_run=False)["changed"] == 0
