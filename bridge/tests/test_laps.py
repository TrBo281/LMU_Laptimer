from __future__ import annotations

from datetime import datetime, timezone

from lmu_bridge.laps import (
    build_lap,
    consistency,
    delta_trace,
    lap_is_valid,
    lap_median_s,
    lap_quality,
    theoretical_best,
    trace_teleported,
)
from lmu_bridge.models import Frame, LapSamples, LapSummary, TyreFrame


def frame(et: float, lap: int, dist: float, *, fuel: float = 60.0, ve: float = 0.9,
          invalid: bool = False, speed: float = 210.0, in_pits: bool = False,
          remaining: float = 0.0) -> Frame:
    return Frame(
        et=et,
        lap_number=lap,
        lap_dist=dist,
        speed_kmh=speed,
        gear=4,
        rpm=7000.0,
        throttle=1.0,
        brake=0.0,
        steer=0.0,
        fuel_l=fuel,
        fuel_capacity_l=68.0,
        virtual_energy=ve,
        delta_best=0.0,
        sector=0,
        invalid=invalid,
        in_pits=in_pits,
        position=3,
        num_vehicles=24,
        track="Circuit de la Sarthe",
        car="Ferrari 499P",
        car_class="Hypercar",
        session_type="practice",
        last_lap_time=0.0,
        best_lap_time=0.0,
        sector1=0.0,
        sector2=0.0,
        air_temp_c=21.0,
        track_temp_c=28.0,
        rain=0.0,
        wetness=0.0,
        grip=3,
        session_time_remaining_s=remaining,
        tyres=[
            TyreFrame(
                temp_left_c=85.0,
                temp_center_c=90.0,
                temp_right_c=87.0,
                pressure_kpa=172.0,
                wear_raw=0.1,
                brake_temp_c=400.0,
                compound="medium",
            )
            for _ in range(4)
        ],
    )


def test_build_lap_splits_cumulative_sectors() -> None:
    frames = [frame(float(i), 0, i * 233.0, fuel=60.0 - i * 0.02, ve=0.9 - i * 0.0002) for i in range(130)]

    summary, samples = build_lap(
        frames,
        session_id="s1",
        lap_time_s=90.0,
        sector1_s=30.0,
        sector2_s=60.0,  # cumulative S1+S2
        started_at=datetime.now(timezone.utc),
    )

    assert summary.sector1_ms == 30_000
    assert summary.sector2_ms == 30_000
    assert summary.sector3_ms == 30_000
    assert summary.lap_time_ms == 90_000
    assert summary.valid is True
    assert summary.fuel_used_l > 0
    assert summary.ve_used > 0
    assert summary.sample_count == 130
    assert len(samples.speed_kmh) == 130
    assert len(samples.tyre_temp_c[0]) == 12  # 4 corners x 3 zones
    assert samples.sample_hz > 0


def test_build_lap_marks_invalid_frames() -> None:
    # A single invalid frame anywhere in the lap invalidates the whole lap.
    frames = [frame(float(i), 1, i * 200.0, invalid=(i == 12)) for i in range(130)]
    summary, _ = build_lap(
        frames,
        session_id="s1",
        lap_time_s=90.0,
        sector1_s=30.0,
        sector2_s=60.0,
        started_at=datetime.now(timezone.utc),
    )
    assert summary.valid is False
    assert summary.invalid_reasons == ["invalidated"]


def test_theoretical_best_and_consistency() -> None:
    def lap(s1: int, s2: int, s3: int) -> LapSummary:
        return LapSummary(
            id=f"{s1}-{s2}-{s3}",
            session_id="s1",
            lap_number=1,
            lap_time_ms=s1 + s2 + s3,
            sector1_ms=s1,
            sector2_ms=s2,
            sector3_ms=s3,
            valid=True,
        )

    laps = [lap(30_000, 31_000, 30_000), lap(29_000, 32_000, 31_000)]
    best = theoretical_best(laps)
    assert best["time_ms"] == 29_000 + 31_000 + 30_000
    stats = consistency(laps)
    assert stats["count"] == 2
    assert stats["best_ms"] == 91_000


def test_analysis_ignores_outlaps() -> None:
    outlap = LapSummary(
        id="out",
        session_id="s1",
        lap_number=0,
        lap_time_ms=95_000,
        sector1_ms=31_000,
        sector2_ms=32_000,
        sector3_ms=32_000,
        valid=True,
        out_lap=True,
    )
    flying = LapSummary(
        id="fly",
        session_id="s1",
        lap_number=1,
        lap_time_ms=90_000,
        sector1_ms=30_000,
        sector2_ms=30_000,
        sector3_ms=30_000,
        valid=True,
    )

    assert consistency([outlap, flying])["count"] == 1
    assert consistency([outlap, flying])["best_ms"] == 90_000
    assert theoretical_best([outlap, flying])["time_ms"] == 90_000


def _base_lap_frames(count: int = 40) -> list[Frame]:
    return [frame(float(i), 0, i * 200.0) for i in range(count)]


def test_lap_quality_is_empty_for_a_clean_lap() -> None:
    assert lap_quality(_base_lap_frames(), lap_time_s=40.0) == []


def test_lap_quality_marks_outlap_and_inlap() -> None:
    frames = _base_lap_frames()
    assert lap_quality(frames, lap_time_s=40.0, out_lap=True) == ["out_lap"]
    assert lap_quality(frames, lap_time_s=40.0, in_lap=True) == ["in_lap"]


def test_trace_teleported_ignores_the_closing_point() -> None:
    # The last point of a lap sits past the line, where the distance is 0 again.
    assert trace_teleported([0.0, 200.0, 400.0, 0.0]) is False
    assert trace_teleported([0.0, 200.0, 50.0, 0.0]) is True
    assert trace_teleported([0.0]) is False
    assert trace_teleported([0.0, 200.0]) is False


def test_lap_quality_catches_a_teleport() -> None:
    frames = _base_lap_frames()
    frames[20].lap_dist = 100.0  # jumped back ~3900 m
    reasons = lap_quality(frames, lap_time_s=40.0)
    assert "teleport" in reasons
    assert lap_is_valid(reasons) is False


def test_lap_quality_ignores_the_line_crossing_frame() -> None:
    frames = _base_lap_frames()
    # The closing frame already sits past the line: distance starts again at 0.
    crossing = frame(41.0, 1, 12.0)
    frames.append(crossing)
    assert lap_quality(frames, lap_time_s=40.0) == []


def test_lap_quality_marks_pit_lane_and_yellow_without_invalidating() -> None:
    frames = _base_lap_frames()
    frames[10].in_pits = True
    frames[30].under_yellow = True
    reasons = lap_quality(frames, lap_time_s=40.0)
    assert "pit_lane" in reasons
    assert "yellow" in reasons
    assert lap_is_valid(reasons) is True


def test_lap_quality_compares_against_the_session_median() -> None:
    frames = _base_lap_frames()
    short = lap_quality(frames, lap_time_s=20.0, median_lap_s=40.0)
    slow = lap_quality(frames, lap_time_s=80.0, median_lap_s=40.0)
    assert "short" in short
    assert lap_is_valid(short) is False
    assert "slow" in slow
    assert lap_is_valid(slow) is True


def test_lap_median_needs_three_usable_laps() -> None:
    def lap(time_ms: int, valid: bool = True, out_lap: bool = False) -> LapSummary:
        return LapSummary(
            id=f"{time_ms}-{valid}-{out_lap}",
            session_id="s1",
            lap_number=1,
            lap_time_ms=time_ms,
            valid=valid,
            out_lap=out_lap,
        )

    assert lap_median_s([lap(90_000), lap(91_000)]) is None
    assert lap_median_s([lap(90_000), lap(91_000), lap(92_000)]) == 91.0
    assert lap_median_s([lap(90_000), lap(91_000), lap(30_000, valid=False)]) is None
    assert lap_median_s([lap(90_000), lap(91_000), lap(20_000, out_lap=True)]) is None


def test_build_lap_reports_why_a_lap_is_invalid() -> None:
    frames = _base_lap_frames()
    frames[15].invalid = True
    summary, _ = build_lap(
        frames,
        session_id="s1",
        lap_time_s=40.0,
        sector1_s=13.0,
        sector2_s=26.0,
        started_at=datetime.now(timezone.utc),
    )
    assert summary.valid is False
    assert summary.invalid_reasons == ["invalidated"]


def test_delta_trace_is_distance_based() -> None:
    reference = LapSamples(
        lap_id="ref",
        sample_hz=20,
        distance_m=[0.0, 100.0, 200.0],
        time_s=[0.0, 5.0, 10.0],
    )
    target = LapSamples(
        lap_id="target",
        sample_hz=20,
        distance_m=[0.0, 100.0, 200.0],
        time_s=[0.0, 6.0, 11.0],
    )
    points = delta_trace(reference, target, step_m=100.0)
    assert [p["distance_m"] for p in points] == [0.0, 100.0, 200.0]
    assert points[1]["delta_s"] == 1.0
    assert points[2]["delta_s"] == 1.0
