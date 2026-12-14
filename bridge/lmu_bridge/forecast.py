"""Stint forecast: how many laps do fuel, virtual energy and tyres last?

The forecast uses only the laps of the current (last) stint. Fuel and VE come
from the recorded lap usage; tyre wear comes from the 50 Hz samples, because a
lap summary does not carry the tread state. All values are estimates from the
driver's own data, not a physical model of the car.
"""

from __future__ import annotations

import logging
from typing import Callable

from pydantic import BaseModel, Field

from .models import LapSamples, LapSummary, SessionSummary

logger = logging.getLogger(__name__)

WHEELS = ("VL", "VR", "HL", "HR")
SampleLoader = Callable[[str], LapSamples | None]


class StintForecast(BaseModel):
    lap_count: int = 0
    fuel_per_lap_l: float | None = None
    ve_per_lap: float | None = None
    fuel_l: float = 0.0
    fuel_capacity_l: float = 0.0
    virtual_energy: float = 0.0
    wear_used_pct: dict[str, float] = Field(default_factory=dict)
    wear_per_lap_pct: dict[str, float] = Field(default_factory=dict)
    tyre_remaining_pct: dict[str, float] = Field(default_factory=dict)
    laps_to_fuel: int | None = None
    laps_to_ve: int | None = None
    laps_to_tyres: int | None = None
    limiting: str = ""
    target_laps: int | None = None
    can_finish: bool | None = None
    pit_window_lap: int | None = None
    notes: list[str] = Field(default_factory=list)


def _load(loader: SampleLoader | None, lap_id: str) -> LapSamples | None:
    if loader is None:
        return None
    try:
        return loader(lap_id)
    except Exception:  # noqa: BLE001 - missing telemetry is not an error here
        logger.debug("Could not load samples for %s", lap_id, exc_info=True)
        return None


def _valid_laps(laps: list[LapSummary]) -> list[LapSummary]:
    return [
        lap
        for lap in laps
        if lap.valid and not lap.out_lap and lap.lap_time_ms > 0
    ]


def _current_stint(laps: list[LapSummary]) -> list[LapSummary]:
    """Valid laps of the last stint, in driving order."""
    usable = _valid_laps(laps)
    if not usable:
        return []
    stint = usable[-1].stint_number
    return [lap for lap in usable if lap.stint_number == stint]


def _mean(values: list[float]) -> float | None:
    clean = [value for value in values if value > 0]
    if not clean:
        return None
    return sum(clean) / len(clean)


def _per_lap_from_samples(
    laps: list[LapSummary],
    loader: SampleLoader | None,
    attribute: str,
) -> float | None:
    """Average per-lap drop of ``fuel_l`` or ``virtual_energy`` from samples."""
    drops: list[float] = []
    for lap in laps:
        samples = _load(loader, lap.id)
        if samples is None:
            continue
        column = getattr(samples, attribute, None)
        if not column or len(column) < 2:
            continue
        drop = column[0] - column[-1]
        if drop > 0:
            drops.append(drop)
    return _mean(drops)


def tyre_wear_for_stint(
    stint: list[LapSummary],
    loader: SampleLoader | None,
) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    """Return (used in stint %, % per lap, current absolute wear %).

    ``tyre_wear_raw`` grows from 0 (new) to 1 (worn out), so a lap's usage is
    the difference between its first and last sample. Readings that decrease
    (a fresh set in the same stint) are ignored.
    """
    if not stint or loader is None:
        return {}, {}, {}

    first: list[float] | None = None
    last: list[float] | None = None
    per_lap_samples: dict[str, list[float]] = {wheel: [] for wheel in WHEELS}

    for lap in stint:
        samples = _load(loader, lap.id)
        if samples is None or not samples.tyre_wear_raw:
            continue
        start = samples.tyre_wear_raw[0]
        end = samples.tyre_wear_raw[-1]
        if len(start) < 4 or len(end) < 4:
            continue
        for index, wheel in enumerate(WHEELS):
            usage = (end[index] - start[index]) * 100.0
            if usage >= 0:
                per_lap_samples[wheel].append(usage)
        if first is None:
            first = start
        last = end

    if first is None or last is None:
        return {}, {}, {}

    used = {
        wheel: round(max((last[index] - first[index]) * 100.0, 0.0), 2)
        for index, wheel in enumerate(WHEELS)
    }
    per_lap = {
        wheel: round(_mean(per_lap_samples[wheel]) or 0.0, 2) for wheel in WHEELS
    }
    current = {
        wheel: round(max(last[index] * 100.0, 0.0), 2)
        for index, wheel in enumerate(WHEELS)
    }
    return used, per_lap, current


def _laps_left(amount: float, rate: float | None) -> int | None:
    if rate is None:
        return None
    if rate <= 0:
        return None
    value = amount / rate
    nearest = round(value)
    # 1.0 / 0.02 must read as 50 laps, not 49 due to float rounding.
    if abs(value - nearest) < 1e-6:
        return max(int(nearest), 0)
    return max(int(value), 0)


def _de(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def forecast_stint(
    laps: list[LapSummary],
    sample_loader: SampleLoader | None,
    fuel_l: float,
    fuel_capacity_l: float,
    virtual_energy: float,
    target_laps: int | None = None,
    tyre_limit_pct: float = 80.0,
) -> StintForecast:
    """Estimate how long the current stint can continue.

    ``virtual_energy`` is a fraction (1.0 = full battery), ``fuel_l`` is litres.
    ``tyre_limit_pct`` is the tread wear at which the stint should end.
    """
    stint = _current_stint(laps)
    forecast = StintForecast(
        lap_count=len(stint),
        fuel_l=round(max(fuel_l, 0.0), 3),
        fuel_capacity_l=round(max(fuel_capacity_l, 0.0), 2),
        virtual_energy=round(max(virtual_energy, 0.0), 4),
        target_laps=target_laps,
    )
    if not stint:
        forecast.notes.append(
            "Keine gültigen Runden im aktuellen Stint – keine Prognose möglich."
        )
        return forecast

    # Fuel and VE: the last laps are the best indicator of the current pace.
    recent = stint[-5:]
    fuel_rate = _mean([lap.fuel_used_l for lap in recent])
    if fuel_rate is None:
        fuel_rate = _per_lap_from_samples(recent, sample_loader, "fuel_l")
    ve_rate = _mean([lap.ve_used for lap in recent])
    if ve_rate is None:
        ve_rate = _per_lap_from_samples(recent, sample_loader, "virtual_energy")

    forecast.fuel_per_lap_l = round(fuel_rate, 3) if fuel_rate else None
    forecast.ve_per_lap = round(ve_rate, 4) if ve_rate else None

    used, per_lap, current = tyre_wear_for_stint(stint, sample_loader)
    forecast.wear_used_pct = used
    forecast.wear_per_lap_pct = per_lap
    forecast.tyre_remaining_pct = {
        wheel: round(max(100.0 - worn, 0.0), 2) for wheel, worn in current.items()
    }

    forecast.laps_to_fuel = _laps_left(forecast.fuel_l, forecast.fuel_per_lap_l)
    forecast.laps_to_ve = _laps_left(forecast.virtual_energy, forecast.ve_per_lap)

    tyre_laps: list[int] = []
    for wheel in WHEELS:
        rate = per_lap.get(wheel, 0.0)
        if rate <= 0 or wheel not in current:
            continue
        remaining = max(tyre_limit_pct - current[wheel], 0.0)
        tyre_laps.append(int(remaining // rate))
    if tyre_laps:
        forecast.laps_to_tyres = min(tyre_laps)

    limits = {
        "fuel": forecast.laps_to_fuel,
        "ve": forecast.laps_to_ve,
        "tyres": forecast.laps_to_tyres,
    }
    available = {name: value for name, value in limits.items() if value is not None}
    if available:
        forecast.limiting = min(available, key=lambda name: (available[name], name))
        forecast.pit_window_lap = forecast.lap_count + available[forecast.limiting]

    if target_laps is not None and available:
        forecast.can_finish = target_laps <= available[forecast.limiting]

    # Notes are for the driver: short, measurable, no jargon.
    if forecast.fuel_per_lap_l:
        text = (
            f"Tank: {_de(forecast.fuel_per_lap_l, 2)} L/Runde, "
            f"{_de(forecast.fuel_l, 1)} L an Bord"
        )
        if forecast.laps_to_fuel is not None:
            text += f" – reicht noch {forecast.laps_to_fuel} Runden."
        else:
            text += "."
        forecast.notes.append(text)
    else:
        forecast.notes.append("Kein Fuel-Verbrauch messbar – Tankprognose fehlt.")

    if forecast.ve_per_lap:
        text = (
            f"VE: {_de(forecast.ve_per_lap * 100, 2)} %/Runde, "
            f"{_de(forecast.virtual_energy * 100, 1)} % an Bord"
        )
        if forecast.laps_to_ve is not None:
            text += f" – reicht noch {forecast.laps_to_ve} Runden."
        else:
            text += "."
        forecast.notes.append(text)

    if used:
        values = ", ".join(
            f"{wheel} {_de(used[wheel], 1)} %" for wheel in WHEELS if wheel in used
        )
        forecast.notes.append(f"Reifenverschleiß im Stint: {values}.")
    if forecast.laps_to_tyres is not None:
        forecast.notes.append(
            f"Reifen halten bei {_de(tyre_limit_pct, 0)} % Limit noch "
            f"{forecast.laps_to_tyres} Runden."
        )

    if target_laps is not None:
        if forecast.can_finish is True:
            forecast.notes.append(f"Ziel {target_laps} Runden: der Stint reicht.")
        elif forecast.can_finish is False:
            names = {"fuel": "Tank", "ve": "VE", "tyres": "Reifen"}
            reason = names.get(forecast.limiting, forecast.limiting)
            forecast.notes.append(
                f"Ziel {target_laps} Runden: reicht nicht – {reason} limitiert "
                f"({available[forecast.limiting]} Runden)."
            )

    return forecast


def forecast_for_session(
    session: SessionSummary,
    sample_loader: SampleLoader | None,
    fuel_l: float,
    fuel_capacity_l: float,
    virtual_energy: float,
    target_laps: int | None = None,
) -> StintForecast:
    """Forecast for the last stint of a stored session."""
    return forecast_stint(
        session.laps,
        sample_loader,
        fuel_l,
        fuel_capacity_l,
        virtual_energy,
        target_laps=target_laps,
    )
