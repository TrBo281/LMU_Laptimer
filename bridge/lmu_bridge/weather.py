"""Weather state and dry/wet crossover advice.

The bridge has no weather forecast. It compares the best dry and wet laps from
the local archive and turns the current rain/wetness values into one clear
recommendation. Missing data lowers the confidence instead of inventing a lap
time delta.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from .models import LapSummary

CROSSOVER_WETNESS = 0.35


class WeatherPlan(BaseModel):
    state: str = "trocken"
    rain: float = 0.0
    wetness: float = 0.0
    crossover_wetness: float = CROSSOVER_WETNESS
    recommendation: str = ""
    tyre: str = "Slicks"
    expected_delta_s: float | None = None
    dry_best_ms: int | None = None
    wet_best_ms: int | None = None
    fuel_delta_l: float | None = None
    confidence: str = "niedrig"
    notes: list[str] = Field(default_factory=list)


def _wet(lap: LapSummary) -> bool:
    return lap.conditions.rain > 0.05 or lap.conditions.wetness > 0.05


def _usable(lap: LapSummary, track: str, car: str) -> bool:
    if not lap.valid or lap.out_lap or lap.lap_time_ms <= 0:
        return False
    if track and track.casefold() not in lap.track.casefold():
        return False
    if car and car.casefold() not in lap.car.casefold():
        return False
    return True


def _state(rain: float, wetness: float) -> str:
    level = max(rain, wetness)
    if level < 0.05:
        return "trocken"
    if level < CROSSOVER_WETNESS:
        return "feucht"
    return "nass"


def plan_weather(
    laps: list[LapSummary],
    rain: float,
    wetness: float,
    track: str = "",
    car: str = "",
) -> WeatherPlan:
    """Recommend a tyre from current conditions and archived lap times.

    ``expected_delta_s`` is positive when the wet lap is slower. It is only
    filled when the archive has both a dry and a wet reference lap.
    """
    rain = max(0.0, float(rain))
    wetness = max(0.0, float(wetness))
    state = _state(rain, wetness)
    usable = [lap for lap in laps if _usable(lap, track, car)]
    dry_laps = [lap for lap in usable if not _wet(lap)]
    wet_laps = [lap for lap in usable if _wet(lap)]
    dry_best = min((lap.lap_time_ms for lap in dry_laps), default=None)
    wet_best = min((lap.lap_time_ms for lap in wet_laps), default=None)

    plan = WeatherPlan(
        state=state,
        rain=round(rain, 3),
        wetness=round(wetness, 3),
        dry_best_ms=dry_best,
        wet_best_ms=wet_best,
    )

    if state == "trocken":
        plan.tyre = "Slicks"
        plan.recommendation = "Trocken: Slicks fahren, kein Reifenwechsel nötig."
    elif state == "feucht":
        plan.tyre = "Intermediates"
        plan.recommendation = (
            "Feucht: Intermediates prüfen. Unter 0,35 Nässe sind Slicks meist "
            "noch schneller."
        )
    else:
        plan.tyre = "Regenreifen"
        plan.recommendation = "Nass: Regenreifen aufziehen und Bremswege verlängern."

    if dry_best is not None and wet_best is not None:
        plan.expected_delta_s = round((wet_best - dry_best) / 1000.0, 3)
        plan.confidence = "hoch"
    else:
        plan.confidence = "mittel" if state != "trocken" else "niedrig"
        missing = []
        if dry_best is None:
            missing.append("trockene Referenzrunde")
        if wet_best is None:
            missing.append("nasse Referenzrunde")
        if missing:
            plan.notes.append(
                "Keine " + " und keine ".join(missing) + " im Archiv: Delta geschätzt nicht."
            )

    if state != "trocken":
        fuel_values = [lap.fuel_used_l for lap in usable if lap.fuel_used_l > 0]
        if fuel_values:
            average = sum(fuel_values) / len(fuel_values)
            plan.fuel_delta_l = round(average * 0.05, 3)
            plan.notes.append("Mehrverbrauch grob +5 % pro Runde, aus dem Archivmittel.")
        else:
            plan.notes.append("Kein Verbrauchswert im Archiv: kein Fuel-Zuschlag berechnet.")

    if state == "nass":
        plan.notes.append(
            "Reifenwechsel bei Nässe über 0,35 einplanen; Boxenverlust kann den "
            "Zeitgewinn auffressen."
        )
        if rain > 0.6 or wetness > 0.7:
            plan.notes.append("Starkregen: Aquaplaning möglich, Tempo anpassen.")
    elif state == "feucht":
        plan.notes.append("Crossover beobachten: Strecke kann schnell abtrocknen.")

    if not usable:
        plan.notes.append("Keine gültigen Runden im Archiv. Empfehlung ohne Datenbasis.")
        plan.confidence = "niedrig"
    return plan


def crossover_advice(plan: WeatherPlan) -> str:
    """One short sentence for the cockpit or the voice output."""
    if plan.state == "trocken":
        return "Crossover: unter 0,35 Nässe bleiben Slicks die schnellste Wahl."
    if plan.state == "feucht":
        return "Crossover: Intermediates erst ab 0,35 Nässe aufziehen."
    return "Über 0,35 Nässe: Regenreifen, Slicks verlieren deutlich Zeit."
