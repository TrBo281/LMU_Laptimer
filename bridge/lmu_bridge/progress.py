"""Personal-best progression across the local session archive."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from .models import SessionSummary

TREND_THRESHOLD_MS = 50


class ProgressPoint(BaseModel):
    session_id: str
    at: datetime
    track: str = ""
    car: str = ""
    best_lap_ms: int
    lap_count: int = 0
    wet: bool = False


class ProgressHistory(BaseModel):
    track: str = ""
    car: str = ""
    points: list[ProgressPoint] = Field(default_factory=list)
    first_ms: int | None = None
    last_ms: int | None = None
    best_ms: int | None = None
    improvement_ms: int | None = None
    trend: str = "zu wenig Daten"
    session_count: int = 0


def _wet_lap(conditions) -> bool:
    return conditions.rain > 0.05 or conditions.wetness > 0.05


def _matches(value: str, needle: str) -> bool:
    return not needle or needle.casefold() in value.casefold()


def progress_history(
    sessions: list[SessionSummary],
    track: str = "",
    car: str = "",
    wet: bool | None = None,
) -> ProgressHistory:
    """One point per session: its fastest valid lap, oldest first.

    ``improvement_ms`` is positive when the latest session is faster than the
    first one. The trend uses the last three points.
    """
    points: list[ProgressPoint] = []
    for session in sessions:
        if not _matches(session.track, track) or not _matches(session.car, car):
            continue
        counted = [lap for lap in session.laps if not lap.out_lap and lap.lap_time_ms > 0]
        valid = [lap for lap in counted if lap.valid]
        if not valid:
            continue
        session_wet = any(_wet_lap(lap.conditions) for lap in counted)
        if wet is not None and session_wet != wet:
            continue
        best = min(valid, key=lambda lap: lap.lap_time_ms)
        points.append(
            ProgressPoint(
                session_id=session.id,
                at=session.started_at,
                track=session.track or best.track,
                car=session.car or best.car,
                best_lap_ms=best.lap_time_ms,
                lap_count=len(valid),
                wet=session_wet,
            )
        )

    points.sort(key=lambda point: point.at)
    history = ProgressHistory(track=track, car=car, points=points, session_count=len(points))
    if not points:
        return history

    history.first_ms = points[0].best_lap_ms
    history.last_ms = points[-1].best_lap_ms
    history.best_ms = min(point.best_lap_ms for point in points)
    if len(points) >= 2:
        history.improvement_ms = history.first_ms - history.last_ms

    window = points[-3:]
    if len(window) >= 2:
        diff = window[-1].best_lap_ms - window[0].best_lap_ms
        if diff < -TREND_THRESHOLD_MS:
            history.trend = "schneller"
        elif diff > TREND_THRESHOLD_MS:
            history.trend = "langsamer"
        else:
            history.trend = "gleich"
    return history
