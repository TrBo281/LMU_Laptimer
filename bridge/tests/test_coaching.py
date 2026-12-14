from __future__ import annotations

from lmu_bridge.coaching import (
    coach,
    engineer_advice,
    find_corners,
)
from lmu_bridge.models import LapSamples, LapSummary, LiveSnapshot, WheelLive


def make_trace(*, first_corner_gain: float = 0.0, second_corner_gain: float = 0.0) -> LapSamples:
    """Synthetic lap with two braking zones at 300 m and 800 m."""
    samples = LapSamples(lap_id="ref", sample_hz=50.0)
    distance = 0.0
    time = 0.0
    while distance <= 1200.0:
        closer = min(abs(distance - 300.0), abs(distance - 800.0))
        if abs(distance - 300.0) <= 90.0:
            speed = 90.0 + (320.0 - 90.0) * (abs(distance - 300.0) / 90.0)
            speed += first_corner_gain * (1.0 - abs(distance - 300.0) / 90.0)
        elif abs(distance - 800.0) <= 90.0:
            speed = 90.0 + (320.0 - 90.0) * (abs(distance - 800.0) / 90.0)
            speed += second_corner_gain * (1.0 - abs(distance - 800.0) / 90.0)
        else:
            speed = 320.0
            if closer < 95.0:
                speed = 320.0
        if distance < 20.0:
            speed = 120.0
        samples.distance_m.append(round(distance, 2))
        samples.speed_kmh.append(round(speed, 2))
        samples.time_s.append(round(time, 4))
        brake = 0.0
        if 210.0 <= distance <= 300.0 or 710.0 <= distance <= 800.0:
            brake = 0.8
        samples.brake.append(brake)
        samples.throttle.append(1.0 - brake)
        samples.steer.append(0.0)
        step = 2.0
        time += step / max(speed / 3.6, 0.1)
        distance += step
    return samples


def test_find_corners_detects_two_braking_zones() -> None:
    corners = find_corners(make_trace())
    assert len(corners) == 2
    assert abs(corners[0].apex_m - 300.0) < 8.0
    assert abs(corners[1].apex_m - 800.0) < 8.0
    assert corners[0].min_speed_kmh < 110.0
    assert corners[0].entry_speed_kmh > corners[0].min_speed_kmh
    assert corners[0].exit_speed_kmh > corners[0].min_speed_kmh
    assert corners[0].length_m > 50.0


def test_find_corners_tolerates_empty_trace() -> None:
    assert find_corners(LapSamples(lap_id="empty", sample_hz=0.0)) == []


def test_find_corners_merge_overlapping_spans() -> None:
    samples = make_trace()
    # Two minima 150 m apart inside one braking zone: their entry/exit spans
    # overlap, so they must become one corner instead of two overlapping ones.
    for index, distance in enumerate(samples.distance_m):
        if 220.0 <= distance <= 450.0:
            samples.speed_kmh[index] = 85.0 + 0.1 * abs(distance - 260.0) + 0.1 * abs(distance - 410.0)

    corners = find_corners(samples)

    assert corners
    for left, right in zip(corners, corners[1:]):
        assert right.start_m >= left.end_m


def test_coach_delta_sign_and_tips() -> None:
    reference = make_trace()
    target = make_trace(first_corner_gain=6.0, second_corner_gain=-10.0)

    report = coach(reference, target, lap_id="target", reference_id="reference")

    assert report.lap_id == "target"
    assert report.reference_id == "reference"
    assert report.corner_count == 2
    assert len(report.corners) == 2
    first, second = report.corners
    assert first.time_delta_s < 0.0
    assert first.apex_speed_delta_kmh > 0.0
    assert first.verdict == "schneller"
    assert second.time_delta_s > 0.0
    assert second.apex_speed_delta_kmh < 0.0
    assert second.verdict == "langsamer"
    assert report.total_delta_s > 0.0
    assert report.tips
    assert "Kurve 2" in report.tips[0]


def test_coach_without_telemetry_returns_hint() -> None:
    report = coach(
        LapSamples(lap_id="a", sample_hz=50.0), LapSamples(lap_id="b", sample_hz=50.0)
    )
    assert report.corners == []
    assert report.tips


def test_engineer_fuel_critical() -> None:
    live = LiveSnapshot(
        fuel_l=3.0,
        fuel_per_lap_stint=3.0,
        virtual_energy=0.5,
        ve_per_lap_stint=0.03,
        lap_number=1,
    )
    advice = engineer_advice(live, [])
    fuel = [item for item in advice if item.topic == "fuel"]
    assert len(fuel) == 1
    assert fuel[0].severity == "critical"
    assert "Runden Kraftstoff" in fuel[0].message


def test_engineer_quiet_when_everything_is_fine() -> None:
    live = LiveSnapshot(
        fuel_l=60.0,
        fuel_per_lap_stint=3.0,
        virtual_energy=0.8,
        ve_per_lap_stint=0.03,
        tyres=[
            WheelLive(
                temp_left_c=80.0,
                temp_center_c=82.0,
                temp_right_c=79.0,
                pressure_kpa=200.0,
                wear_raw=0.2,
                brake_temp_c=400.0,
            )
        ],
        lap_number=1,
    )
    assert engineer_advice(live, []) == []


def test_engineer_tyre_and_pit_window() -> None:
    live = LiveSnapshot(
        fuel_l=60.0,
        fuel_per_lap_stint=3.0,
        virtual_energy=1.0,
        ve_per_lap_stint=0.02,
        lap_number=1,
    )
    advice = engineer_advice(live, [], wear_rate_pct=85.0, target_laps=20)
    topics = {item.topic: item for item in advice}
    assert topics["tyres"].severity == "critical"
    assert topics["pit"].severity == "info"


def test_engineer_new_best_lap() -> None:
    laps = [
        LapSummary(
            id="l1",
            session_id="s1",
            lap_number=1,
            lap_time_ms=100_000,
            valid=True,
        )
    ]
    live = LiveSnapshot(
        fuel_l=60.0,
        fuel_per_lap_stint=3.0,
        virtual_energy=0.8,
        ve_per_lap_stint=0.03,
        lap_number=2,
        last_lap_s=100.0,
        speed_kmh=200.0,
    )
    advice = engineer_advice(live, laps)
    assert any(item.topic == "best" for item in advice)
