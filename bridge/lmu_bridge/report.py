"""Session report: one page with pace, stints, setups and conditions.

The report is plain data plus a German Markdown rendering. The bridge saves it
next to the spool, so a driver can keep or print the session without the phone.
"""

from __future__ import annotations

import math
from datetime import datetime

from pydantic import BaseModel, Field

from .forecast import WHEELS, SampleLoader, tyre_wear_for_stint
from .laps import theoretical_best
from .models import SessionSummary
from .setups import Setup, SetupLink


class StintReport(BaseModel):
    stint_number: int
    lap_count: int = 0
    best_lap_ms: int | None = None
    avg_lap_ms: float | None = None
    setup_name: str = ""
    fuel_per_lap_l: float | None = None
    tyre_compound: str = ""


class StintMetrics(BaseModel):
    """One stint as a column in the side-by-side comparison."""

    stint_number: int
    lap_count: int = 0
    valid_laps: int = 0
    avg_lap_ms: float | None = None
    stddev_ms: float | None = None
    fuel_per_lap_l: float | None = None
    ve_per_lap: float | None = None
    wear_used_pct: dict[str, float] = Field(default_factory=dict)


class StintDelta(BaseModel):
    """B minus A for every compared value; positive means B is higher."""

    avg_lap_ms: float | None = None
    stddev_ms: float | None = None
    fuel_per_lap_l: float | None = None
    ve_per_lap: float | None = None
    wear_used_pct: dict[str, float] = Field(default_factory=dict)


class StintComparison(BaseModel):
    left: StintMetrics
    right: StintMetrics
    delta: StintDelta = Field(default_factory=StintDelta)
    notes: list[str] = Field(default_factory=list)


class SessionReport(BaseModel):
    session_id: str
    track: str = ""
    car: str = ""
    session_type: str = ""
    started_at: datetime
    lap_count: int = 0
    valid_laps: int = 0
    best_lap_ms: int | None = None
    avg_lap_ms: float | None = None
    stddev_ms: float | None = None
    theoretical_best_ms: int | None = None
    stints: list[StintReport] = Field(default_factory=list)
    top_speed_kmh: float | None = None
    conditions: str = ""
    notes: list[str] = Field(default_factory=list)
    markdown: str = ""


def _format_time(ms: int | None) -> str:
    if ms is None or ms <= 0:
        return "–"
    minutes = ms // 60_000
    seconds = (ms % 60_000) / 1000.0
    if minutes:
        return f"{minutes}:{seconds:06.3f}"
    return f"{seconds:.3f}"


def _de(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def _conditions_text(session: SessionSummary) -> str:
    laps = [lap for lap in session.laps if not lap.out_lap]
    conditions = laps[-1].conditions if laps else session.conditions
    wet = conditions.rain > 0.05 or conditions.wetness > 0.05
    state = "nass" if wet else "trocken"
    if conditions.track_temp_c:
        return (
            f"{state} · Luft {_de(conditions.air_temp_c, 1)} °C · "
            f"Strecke {_de(conditions.track_temp_c, 1)} °C"
        )
    return state


def _setup_map(
    setups: list[Setup] | None,
    links: list[SetupLink] | None,
    session_id: str,
) -> dict[int, str]:
    if not setups or not links:
        return {}
    names = {setup.id: setup.name for setup in setups}
    mapping: dict[int, str] = {}
    for link in links:
        if link.session_id != session_id:
            continue
        name = names.get(link.setup_id, "")
        if name:
            mapping[link.stint_number] = name
    return mapping


def _stint_reports(
    session: SessionSummary,
    setup_names: dict[int, str],
) -> list[StintReport]:
    grouped: dict[int, list] = {}
    for lap in session.laps:
        if lap.out_lap or lap.lap_time_ms <= 0:
            continue
        grouped.setdefault(lap.stint_number, []).append(lap)

    stints: list[StintReport] = []
    for number in sorted(grouped):
        laps = grouped[number]
        valid = [lap for lap in laps if lap.valid and lap.lap_time_ms > 0]
        times = [lap.lap_time_ms for lap in valid]
        fuel = [lap.fuel_used_l for lap in valid if lap.fuel_used_l > 0]
        stints.append(
            StintReport(
                stint_number=number,
                lap_count=len(laps),
                best_lap_ms=min(times) if times else None,
                avg_lap_ms=round(sum(times) / len(times), 1) if times else None,
                setup_name=setup_names.get(number, ""),
                fuel_per_lap_l=round(sum(fuel) / len(fuel), 3) if fuel else None,
                tyre_compound=valid[0].tyre_compound_front if valid else "",
            )
        )
    return stints


def _mean_or_none(values: list[float]) -> float | None:
    clean = [value for value in values if value > 0]
    return sum(clean) / len(clean) if clean else None


def _stint_metrics(
    session: SessionSummary,
    number: int,
    sample_loader: SampleLoader | None,
) -> StintMetrics:
    laps = sorted(
        (
            lap
            for lap in session.laps
            if lap.stint_number == number
            and not lap.out_lap
            and lap.lap_time_ms > 0
        ),
        key=lambda lap: lap.started_at,
    )
    valid = [lap for lap in laps if lap.valid]
    times = [lap.lap_time_ms for lap in valid]
    fuel_mean = _mean_or_none([lap.fuel_used_l for lap in laps])
    ve_mean = _mean_or_none([lap.ve_used for lap in laps])
    wear, _, _ = tyre_wear_for_stint(laps, sample_loader)

    mean = sum(times) / len(times) if times else None
    stddev = None
    if mean is not None and len(times) > 1:
        stddev = round(
            math.sqrt(sum((time - mean) ** 2 for time in times) / len(times)), 1
        )
    return StintMetrics(
        stint_number=number,
        lap_count=len(laps),
        valid_laps=len(valid),
        avg_lap_ms=round(mean, 1) if mean is not None else None,
        stddev_ms=stddev,
        fuel_per_lap_l=round(fuel_mean, 3) if fuel_mean is not None else None,
        ve_per_lap=round(ve_mean, 4) if ve_mean is not None else None,
        wear_used_pct=wear,
    )


def _difference(a: float | None, b: float | None, digits: int) -> float | None:
    """B minus A, ``None`` when one side has no reading."""
    if a is None or b is None:
        return None
    return round(b - a, digits)


def _stint_delta(left: StintMetrics, right: StintMetrics) -> StintDelta:
    wear = {
        wheel: round(
            right.wear_used_pct[wheel] - left.wear_used_pct[wheel], 2
        )
        for wheel in WHEELS
        if wheel in left.wear_used_pct and wheel in right.wear_used_pct
    }
    return StintDelta(
        avg_lap_ms=_difference(left.avg_lap_ms, right.avg_lap_ms, 1),
        stddev_ms=_difference(left.stddev_ms, right.stddev_ms, 1),
        fuel_per_lap_l=_difference(left.fuel_per_lap_l, right.fuel_per_lap_l, 3),
        ve_per_lap=_difference(left.ve_per_lap, right.ve_per_lap, 4),
        wear_used_pct=wear,
    )


def same_track_and_car(left: SessionSummary, right: SessionSummary) -> bool:
    """Two sessions fit together when track and car match."""
    return (
        left.track.strip().casefold() == right.track.strip().casefold()
        and left.car.strip().casefold() == right.car.strip().casefold()
    )


def compare_stints(
    session: SessionSummary,
    left: int,
    right: int,
    sample_loader: SampleLoader | None = None,
    *,
    right_session: SessionSummary | None = None,
) -> StintComparison:
    """Put two stints side by side: pace, spread, fuel, VE and tyre wear.

    Stint B may come from another session, as long as track and car match.
    Outlaps are excluded from both stints. Fuel, VE and tyre wear also count
    invalid laps, because those laps still burn fuel and wear the tyres; pace
    uses valid laps only.
    """
    other = right_session or session
    if not same_track_and_car(session, other):
        raise ValueError("Strecke oder Fahrzeug unterscheiden sich.")
    left_metrics = _stint_metrics(session, left, sample_loader)
    right_metrics = _stint_metrics(other, right, sample_loader)
    comparison = StintComparison(
        left=left_metrics,
        right=right_metrics,
        delta=_stint_delta(left_metrics, right_metrics),
    )
    cross_session = other.id != session.id
    for side, marker in ((comparison.left, "A"), (comparison.right, "B")):
        name = marker if cross_session else f"Stint {side.stint_number}"
        if side.lap_count == 0:
            comparison.notes.append(f"{name}: keine Runden gespeichert.")
        elif not side.wear_used_pct:
            comparison.notes.append(
                f"{name}: keine 50-Hz-Spuren – Reifenverschleiß fehlt."
            )
    return comparison


def build_report(
    session: SessionSummary,
    setups: list[Setup] | None = None,
    links: list[SetupLink] | None = None,
) -> SessionReport:
    """Summarize one stored session. Outlaps stay out of every average."""
    counted = [lap for lap in session.laps if not lap.out_lap and lap.lap_time_ms > 0]
    valid = [lap for lap in counted if lap.valid]
    times = [lap.lap_time_ms for lap in valid]
    best = min(times) if times else None
    avg = round(sum(times) / len(times), 1) if times else None
    stddev = None
    if len(times) > 1:
        mean = sum(times) / len(times)
        stddev = round(math.sqrt(sum((time - mean) ** 2 for time in times) / len(times)), 1)

    report = SessionReport(
        session_id=session.id,
        track=session.track,
        car=session.car,
        session_type=session.session_type,
        started_at=session.started_at,
        lap_count=len(counted),
        valid_laps=len(valid),
        best_lap_ms=best,
        avg_lap_ms=avg,
        stddev_ms=stddev,
        theoretical_best_ms=theoretical_best(session.laps).get("time_ms"),
        stints=_stint_reports(session, _setup_map(setups, links, session.id)),
        top_speed_kmh=(
            round(max(lap.top_speed_kmh for lap in valid), 1) if valid else None
        ),
        conditions=_conditions_text(session),
    )

    outlaps = sum(1 for lap in session.laps if lap.out_lap)
    invalid = len(counted) - len(valid)
    if outlaps:
        report.notes.append(
            f"{outlaps} Outlap(s) sind nicht in den Kennzahlen enthalten."
        )
    if invalid:
        report.notes.append(
            f"{invalid} ungültige Runde(n) zählen nicht zur Bestzeit."
        )
    if not valid:
        report.notes.append("Keine gültige Runde – keine Pace-Auswertung möglich.")
    missing = [
        stint.stint_number
        for stint in report.stints
        if not stint.setup_name and stint.lap_count > 0
    ]
    if missing:
        report.notes.append(
            "Kein Setup verknüpft für Stint "
            + ", ".join(str(number) for number in missing)
            + "."
        )
    if stddev is not None and valid:
        report.notes.append(
            f"Streuung der gültigen Runden: {_de(stddev, 0)} ms "
            f"(Schnitt {_format_time(int(avg or 0))})."
        )

    report.markdown = render_markdown(report)
    return report


def render_markdown(report: SessionReport) -> str:
    """German Markdown page for one session."""
    if report.markdown and not report.markdown.startswith("#"):
        return report.markdown
    started = report.started_at
    if started.tzinfo is not None:
        started = started.astimezone()
    when = started.strftime("%d.%m.%Y %H:%M")
    lines = [
        f"# Session-Bericht: {report.track or 'Unbekannte Strecke'}",
        "",
        f"**Fahrzeug:** {report.car or 'unbekannt'} · "
        f"**Typ:** {report.session_type or 'unbekannt'} · **Start:** {when}",
        "",
        "## Kennzahlen",
        "",
        "| Wert | Ergebnis |",
        "| --- | --- |",
        f"| Runden (ohne Outlap) | {report.lap_count} |",
        f"| Gültige Runden | {report.valid_laps} |",
        f"| Beste Runde | {_format_time(report.best_lap_ms)} |",
        f"| Schnitt | {_format_time(int(report.avg_lap_ms)) if report.avg_lap_ms else '–'} |",
        f"| Streuung | {_de(report.stddev_ms, 0) + ' ms' if report.stddev_ms is not None else '–'} |",
        f"| Theoretisch beste Runde | {_format_time(report.theoretical_best_ms)} |",
        f"| Topspeed | {_de(report.top_speed_kmh, 1) + ' km/h' if report.top_speed_kmh else '–'} |",
        f"| Bedingungen | {report.conditions or '–'} |",
        "",
        "## Stints",
        "",
    ]
    if report.stints:
        lines.extend(
            [
                "| Stint | Runden | Beste | Schnitt | Setup | Reifen | Fuel/Rd |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for stint in report.stints:
            setup = (stint.setup_name or "–").replace("|", "/")
            compound = (stint.tyre_compound or "–").replace("|", "/")
            fuel = (
                f"{_de(stint.fuel_per_lap_l, 2)} L"
                if stint.fuel_per_lap_l
                else "–"
            )
            lines.append(
                f"| {stint.stint_number} | {stint.lap_count} | "
                f"{_format_time(stint.best_lap_ms)} | "
                f"{_format_time(int(stint.avg_lap_ms)) if stint.avg_lap_ms else '–'} | "
                f"{setup} | {compound} | {fuel} |"
            )
    else:
        lines.append("Keine Runden gespeichert.")
    lines.append("")
    lines.append("## Hinweise")
    lines.append("")
    if report.notes:
        lines.extend(f"- {note}" for note in report.notes)
    else:
        lines.append("- Keine Auffälligkeiten.")
    lines.append("")
    return "\n".join(lines)
