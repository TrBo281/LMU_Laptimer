"""Corner coaching and live race-engineer hints.

The coaching side works on the recorded 50 Hz traces: it finds the corners of a
reference lap, compares them with a target lap on the same track and turns the
differences into short German tips. The engineer side is rule based and only
uses data that is already in ``LiveSnapshot`` and the session laps, so it works
without any extra hardware or cloud service.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from typing import Iterable

from pydantic import BaseModel, Field

from .models import LapSamples, LapSummary, LiveSnapshot

# Search box around an apex. Four hundred metres covers the braking zone and
# the exit of every corner on the LMU tracks without swallowing the next one.
_MAX_CORNER_RANGE_M = 400.0
# Share of the speed range that still belongs to the corner. Near the top speed
# the car is on the straight, so this keeps entry and exit tight enough.
_ENTRY_EXIT_SHARE = 0.9


class Corner(BaseModel):
    index: int
    start_m: float
    apex_m: float
    end_m: float
    entry_speed_kmh: float
    min_speed_kmh: float
    exit_speed_kmh: float
    length_m: float


class CornerDelta(BaseModel):
    corner: Corner
    time_delta_s: float
    apex_speed_delta_kmh: float
    brake_point_delta_m: float
    exit_speed_delta_kmh: float
    verdict: str = "gleich"
    advice: str = ""


class CoachingReport(BaseModel):
    lap_id: str = ""
    reference_id: str = ""
    total_delta_s: float = 0.0
    corners: list[CornerDelta] = Field(default_factory=list)
    tips: list[str] = Field(default_factory=list)
    corner_count: int = 0


class Advice(BaseModel):
    topic: str
    severity: str = "info"  # info | warn | critical
    message: str


# --------------------------------------------------------------------------- #
# Trace helpers
# --------------------------------------------------------------------------- #


def _smooth(values: list[float], window: int) -> list[float]:
    if window <= 1 or not values:
        return list(values)
    half = window // 2
    smoothed: list[float] = []
    for index in range(len(values)):
        low = max(0, index - half)
        high = min(len(values), index + half + 1)
        smoothed.append(sum(values[low:high]) / (high - low))
    return smoothed


def _window(samples: LapSamples) -> int:
    hz = samples.sample_hz if samples.sample_hz > 0 else 50.0
    # Half a second removes the sample noise without rounding off real corners.
    return max(3, int(round(hz * 0.5)) | 1)


def _value_at(distances: list[float], values: list[float], distance: float) -> float | None:
    if not distances or not values or len(distances) != len(values):
        return None
    if distance <= distances[0]:
        return values[0]
    if distance >= distances[-1]:
        return values[-1]
    index = bisect_left(distances, distance)
    if index <= 0:
        return values[0]
    d0, d1 = distances[index - 1], distances[index]
    v0, v1 = values[index - 1], values[index]
    if d1 == d0:
        return v1
    ratio = (distance - d0) / (d1 - d0)
    return v0 + (v1 - v0) * ratio


def _time_at(samples: LapSamples, distance: float) -> float | None:
    return _value_at(samples.distance_m, samples.time_s, distance)


def _speed_at(samples: LapSamples, distance: float) -> float | None:
    return _value_at(samples.distance_m, samples.speed_kmh, distance)


def _brake_point(samples: LapSamples, start_m: float, apex_m: float) -> float | None:
    """First point of the braking zone in front of the apex."""
    if not samples.brake or not samples.distance_m:
        return None
    for distance, brake in zip(samples.distance_m, samples.brake):
        if distance < start_m:
            continue
        if distance > apex_m:
            break
        if brake > 0.2:
            return distance
    return None


def _local_extent(
    smoothed: list[float],
    distances: list[float],
    apex: int,
    direction: int,
    apex_speed: float,
    peak: float,
) -> int:
    """Walk away from the apex until the car is back near top speed."""
    threshold = apex_speed + (peak - apex_speed) * _ENTRY_EXIT_SHARE
    index = apex
    limit = _MAX_CORNER_RANGE_M
    while 0 <= index + direction < len(smoothed):
        candidate = index + direction
        if abs(distances[candidate] - distances[apex]) > limit:
            break
        if smoothed[candidate] < threshold:
            index = candidate
            continue
        if smoothed[candidate] >= threshold:
            break
    # Step back one sample so the boundary sits on the rising/falling slope.
    return max(0, min(len(smoothed) - 1, index))


def find_corners(
    samples: LapSamples,
    min_drop_kmh: float = 20.0,
    min_gap_m: float = 120.0,
) -> list[Corner]:
    """Find braking zones on a lap.

    A corner starts where the car leaves top speed before the apex and ends
    where it is back near top speed. Two apexes closer than ``min_gap_m`` are
    one corner (chicanes and combined sections).
    """
    distances = samples.distance_m
    speeds = samples.speed_kmh
    if len(distances) < 5 or len(speeds) != len(distances):
        return []
    smoothed = _smooth(speeds, _window(samples))

    # Apex candidates: local minima over roughly three seconds of driving.
    radius = max(2, int(round((samples.sample_hz or 50.0) * 3.0)))
    candidates: list[int] = []
    for index in range(1, len(smoothed) - 1):
        low = max(0, index - radius)
        high = min(len(smoothed), index + radius + 1)
        if smoothed[index] != min(smoothed[low:high]):
            continue
        # Do not report the same valley twice (plateaus).
        if candidates and index - candidates[-1] < radius:
            if smoothed[index] < smoothed[candidates[-1]]:
                candidates[-1] = index
            continue
        candidates.append(index)

    corners: list[Corner] = []
    for apex in candidates:
        apex_speed = smoothed[apex]
        left = max(0, apex - radius * 4)
        right = min(len(smoothed), apex + radius * 4 + 1)
        peak = max(
            max(smoothed[left:apex + 1], default=apex_speed),
            max(smoothed[apex:right], default=apex_speed),
        )
        if peak - apex_speed < min_drop_kmh:
            continue

        start = _local_extent(smoothed, distances, apex, -1, apex_speed, peak)
        end = _local_extent(smoothed, distances, apex, 1, apex_speed, peak)
        if end - start < 2:
            continue
        corner = Corner(
            index=len(corners) + 1,
            start_m=round(distances[start], 1),
            apex_m=round(distances[apex], 1),
            end_m=round(distances[end], 1),
            entry_speed_kmh=round(speeds[start], 1),
            min_speed_kmh=round(speeds[apex], 1),
            exit_speed_kmh=round(speeds[end], 1),
            length_m=round(max(distances[end] - distances[start], 0.0), 1),
        )
        corners.append(corner)

    # Merge corners that are too close: keep the slower apex and the wider span.
    merged: list[Corner] = []
    for corner in corners:
        if merged and (
            corner.apex_m - merged[-1].apex_m < min_gap_m
            or corner.start_m <= merged[-1].end_m
        ):
            previous = merged[-1]
            if corner.min_speed_kmh < previous.min_speed_kmh:
                apex_m = corner.apex_m
                min_speed = corner.min_speed_kmh
            else:
                apex_m = previous.apex_m
                min_speed = previous.min_speed_kmh
            merged[-1] = Corner(
                index=previous.index,
                start_m=min(previous.start_m, corner.start_m),
                apex_m=apex_m,
                end_m=max(previous.end_m, corner.end_m),
                entry_speed_kmh=previous.entry_speed_kmh,
                min_speed_kmh=min_speed,
                exit_speed_kmh=corner.exit_speed_kmh,
                length_m=round(max(previous.end_m, corner.end_m) - min(previous.start_m, corner.start_m), 1),
            )
            continue
        merged.append(corner)
    for index, corner in enumerate(merged, start=1):
        corner.index = index
    return merged


# --------------------------------------------------------------------------- #
# Coaching
# --------------------------------------------------------------------------- #


def _seconds(value: float) -> str:
    text = f"{value:.3f}".replace(".", ",")
    return f"{text} s"


def _kmh(value: float) -> str:
    return f"{value:.0f} km/h".replace(".", ",")


def _advice_for(
    delta_s: float,
    apex_delta: float,
    brake_delta: float,
    exit_delta: float,
) -> tuple[str, str]:
    if delta_s <= -0.05:
        return "schneller", "Zeit gutgemacht – Linie und Bremspunkt passen."
    if delta_s < 0.05:
        return "gleich", "Gleich schnell – sauber reproduziert."
    if brake_delta < -5.0 and apex_delta < -2.0:
        return "langsamer", "Später gebremst, aber am Apex verloren – zu weit getragen."
    if apex_delta < -3.0:
        return "langsamer", f"Apex {_kmh(abs(apex_delta))} zu langsam – früher einlenken."
    if exit_delta < -3.0:
        return "langsamer", f"Ausgang {_kmh(abs(exit_delta))} zu langsam – früher ans Gas."
    if brake_delta > 6.0:
        return "langsamer", "Früher gebremst – Bremspunkt nach hinten legen."
    return "langsamer", f"{_seconds(delta_s)} verloren – Linie prüfen."


def coach(
    reference: LapSamples,
    target: LapSamples,
    lap_id: str = "",
    reference_id: str = "",
) -> CoachingReport:
    """Compare the corners of a target lap with a reference lap."""
    report = CoachingReport(
        lap_id=lap_id or target.lap_id,
        reference_id=reference_id or reference.lap_id,
    )
    if not reference.distance_m or not target.distance_m:
        report.tips.append("Keine Telemetrie für den Kurvenvergleich vorhanden.")
        return report

    corners = find_corners(reference)
    report.corner_count = len(corners)
    if not corners:
        report.tips.append("Keine Bremszonen in der Referenzrunde gefunden.")
        return report

    total_reference = reference.time_s[-1] - reference.time_s[0] if reference.time_s else 0.0
    total_target = target.time_s[-1] - target.time_s[0] if target.time_s else 0.0
    if total_reference > 0 and total_target > 0:
        report.total_delta_s = round(total_target - total_reference, 3)

    for corner in corners:
        reference_time = _time_at(reference, corner.end_m)
        target_time = _time_at(target, corner.end_m)
        if reference_time is None or target_time is None:
            continue
        delta = target_time - reference_time
        reference_apex_speed = _speed_at(reference, corner.apex_m) or corner.min_speed_kmh
        target_apex_speed = _speed_at(target, corner.apex_m)
        reference_exit_speed = _speed_at(reference, corner.end_m) or corner.exit_speed_kmh
        target_exit_speed = _speed_at(target, corner.end_m)
        if target_apex_speed is None or target_exit_speed is None:
            continue

        reference_brake = _brake_point(reference, corner.start_m, corner.apex_m)
        target_brake = _brake_point(target, corner.start_m, corner.apex_m)
        brake_delta = 0.0
        if reference_brake is not None and target_brake is not None:
            brake_delta = target_brake - reference_brake

        apex_delta = target_apex_speed - reference_apex_speed
        exit_delta = target_exit_speed - reference_exit_speed
        verdict, advice = _advice_for(delta, apex_delta, brake_delta, exit_delta)
        report.corners.append(
            CornerDelta(
                corner=corner,
                time_delta_s=round(delta, 3),
                apex_speed_delta_kmh=round(apex_delta, 1),
                brake_point_delta_m=round(brake_delta, 1),
                exit_speed_delta_kmh=round(exit_delta, 1),
                verdict=verdict,
                advice=advice,
            )
        )

    losses = sorted(
        (item for item in report.corners if item.time_delta_s > 0.02),
        key=lambda item: item.time_delta_s,
        reverse=True,
    )
    if losses:
        for item in losses[:3]:
            report.tips.append(f"Kurve {item.corner.index}: {item.advice}")
    elif report.corners:
        report.tips.append("Keine Zeit in den Kurven liegen gelassen.")
    else:
        report.tips.append("Kurven liegen nicht auf der gemeinsamen Strecke.")
    return report


# --------------------------------------------------------------------------- #
# Race engineer
# --------------------------------------------------------------------------- #


def _rounds(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


def _lap_pace(laps: Iterable[LapSummary]) -> int | None:
    times = [
        lap.lap_time_ms
        for lap in laps
        if lap.valid and not lap.out_lap and lap.lap_time_ms > 0
    ]
    return min(times) if times else None


def engineer_advice(
    live: LiveSnapshot,
    laps: list[LapSummary],
    fuel_per_lap: float | None = None,
    wear_rate_pct: float | None = None,
    target_laps: int | None = None,
) -> list[Advice]:
    """Short radio-style hints for the current lap.

    Every topic produces at most one message. Fuel and VE use the stint
    average when the caller does not pass a value, so the hints stay stable
    during a stint.
    """
    advice: list[Advice] = []

    # -- fuel --------------------------------------------------------------
    rate = fuel_per_lap if fuel_per_lap and fuel_per_lap > 0 else live.fuel_per_lap_stint
    fuel_laps: float | None = None
    if rate and rate > 0 and live.fuel_l > 0:
        fuel_laps = live.fuel_l / rate
        if fuel_laps < 2.0:
            advice.append(
                Advice(
                    topic="fuel",
                    severity="critical",
                    message=f"Nur {_rounds(fuel_laps)} Runden Kraftstoff – jetzt tanken.",
                )
            )
        elif fuel_laps < 3.0:
            advice.append(
                Advice(
                    topic="fuel",
                    severity="warn",
                    message=f"{_rounds(fuel_laps)} Runden Kraftstoff – Stopp planen.",
                )
            )

    # -- virtual energy ----------------------------------------------------
    ve_rate = live.ve_per_lap_stint
    energy = live.virtual_energy
    if ve_rate and ve_rate > 0 and energy > 0:
        energy_pct = energy * 100 if energy <= 1.5 else energy
        rate_pct = ve_rate * 100 if ve_rate <= 1.5 else ve_rate
        if rate_pct > 0:
            ve_laps = energy_pct / rate_pct
            if ve_laps < 2.0:
                advice.append(
                    Advice(
                        topic="ve",
                        severity="critical",
                        message=f"Nur {_rounds(ve_laps)} Runden VE – Energie reicht nicht.",
                    )
                )
            elif ve_laps < 3.0:
                advice.append(
                    Advice(
                        topic="ve",
                        severity="warn",
                        message=f"{_rounds(ve_laps)} Runden VE – Verbrauch beobachten.",
                    )
                )

    # -- tyres -------------------------------------------------------------
    wear = wear_rate_pct
    if wear is None and live.tyres:
        readings = [tyre.wear_raw * 100 for tyre in live.tyres if tyre.wear_raw > 0]
        if readings:
            wear = max(readings)
    if wear is not None:
        if wear >= 80.0:
            advice.append(
                Advice(
                    topic="tyres",
                    severity="critical",
                    message=f"Reifen bei {_rounds(wear)} Prozent – Wechsel fällig.",
                )
            )
        elif wear >= 60.0:
            advice.append(
                Advice(
                    topic="tyres",
                    severity="warn",
                    message=f"Reifen bei {_rounds(wear)} Prozent – Seitenwechsel prüfen.",
                )
            )

    # -- flags -------------------------------------------------------------
    if live.under_yellow or live.flag == "yellow":
        advice.append(
            Advice(
                topic="flag",
                severity="warn",
                message="Gelb auf der Strecke – Tempo raus, Gefahr beachten.",
            )
        )
    elif live.flag == "red":
        advice.append(
            Advice(topic="flag", severity="warn", message="Rot – Session wird unterbrochen.")
        )

    # -- pit window --------------------------------------------------------
    if target_laps and fuel_laps is not None:
        if target_laps - 0.5 <= fuel_laps <= target_laps + 1.0 and fuel_laps >= 3.0:
            advice.append(
                Advice(
                    topic="pit",
                    severity="info",
                    message=f"Boxenfenster: {_rounds(fuel_laps)} Runden im Tank, geplant {target_laps}.",
                )
            )

    # -- lap pace ----------------------------------------------------------
    if live.delta_best_s > 0.5 and not live.in_pits and live.speed_kmh > 20.0:
        advice.append(
            Advice(
                topic="delta",
                severity="info",
                message=f"{_seconds(live.delta_best_s)} über Bestzeit – Rhythmus halten.",
            )
        )
    best_ms = _lap_pace(laps)
    if (
        best_ms is not None
        and live.last_lap_s > 0
        and live.lap_number > 1
        and abs(live.last_lap_s - best_ms / 1000.0) < 0.002
    ):
        advice.append(
            Advice(
                topic="best",
                severity="info",
                message=f"Neue Bestzeit: {_seconds(live.last_lap_s)}.",
            )
        )

    order = {"critical": 0, "warn": 1, "info": 2}
    advice.sort(key=lambda item: order.get(item.severity, 3))
    return advice


def format_delta(value_ms: int | float | None) -> str:
    """Format a lap delta for the UI (kept here so callers share one format)."""
    if value_ms is None:
        return "–"
    seconds = float(value_ms) / 1000.0
    if math.isclose(seconds, 0.0, abs_tol=0.0005):
        return "±0,000 s"
    sign = "+" if seconds > 0 else "−"
    return f"{sign}{abs(seconds):.3f} s".replace(".", ",")
