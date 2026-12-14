"""Setup archive, stint links and A/B comparison.

A setup is a free-form list of ``key=value`` lines, the same text the Android
setup log stores. The archive lives next to the session spool, so the bridge
keeps working without the phone. Every link points at one stint of one session;
that is what makes a measured comparison possible: either the best lap of the
linked stints, or every valid lap of those stints.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable

from pydantic import BaseModel, Field

from .models import LapSamples, LapSummary, SessionSummary, utcnow

logger = logging.getLogger(__name__)

WHEELS = ("VL", "VR", "HL", "HR")
MODES = ("lap", "stint")

SampleLoader = Callable[[str], LapSamples | None]


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


def parse_values(text: str) -> dict[str, str]:
    """Read ``key=value`` or ``key: value`` lines.

    Newlines and semicolons separate entries. Commas stay untouched because
    German setup values often use a decimal comma (``Sturz=-1,8``).
    Blank lines and lines starting with ``#`` are ignored.
    """
    values: dict[str, str] = {}
    if not text:
        return values
    for raw in text.replace(";", "\n").splitlines():
        line = raw.strip().strip("{}[]\"")
        if not line or line.startswith("#"):
            continue
        cut = -1
        for marker in ("=", ":"):
            index = line.find(marker)
            if index > 0 and (cut < 0 or index < cut):
                cut = index
        if cut <= 0:
            continue
        key = line[:cut].strip().strip('"')
        value = line[cut + 1 :].strip().strip('"')
        if key:
            values[key] = value
    return values


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    cleaned = value.strip().replace("°", "").replace("%", "").replace(" ", "")
    cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _payload_text(values: dict[str, str]) -> str:
    return "\n".join(f"{key}={value}" for key, value in values.items())


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #


class Setup(BaseModel):
    id: str
    name: str
    car: str = ""
    track: str = ""
    notes: str = ""
    values: dict[str, str] = Field(default_factory=dict)
    external_id: str = ""
    origin: str = "bridge"
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @property
    def payload(self) -> str:
        return _payload_text(self.values)


class SetupInput(BaseModel):
    name: str
    car: str = ""
    track: str = ""
    notes: str = ""
    values: dict[str, str] = Field(default_factory=dict)
    payload: str = ""
    external_id: str = ""
    origin: str = "bridge"


class SetupLink(BaseModel):
    session_id: str
    stint_number: int
    setup_id: str


class SetupArchive(BaseModel):
    setups: list[Setup] = Field(default_factory=list)
    links: list[SetupLink] = Field(default_factory=list)


class LinkInput(BaseModel):
    session_id: str
    stint_number: int = 1


class ScopeStint(BaseModel):
    session_id: str
    stint_number: int
    track: str = ""
    car: str = ""
    lap_count: int = 0


class LapDetail(BaseModel):
    lap_id: str
    session_id: str
    lap_number: int
    stint_number: int
    lap_time_ms: int
    sector1_ms: int | None = None
    sector2_ms: int | None = None
    sector3_ms: int | None = None
    top_speed_kmh: float = 0.0
    avg_speed_kmh: float = 0.0
    fuel_used_l: float = 0.0
    ve_used: float = 0.0
    track: str = ""
    car: str = ""


class WearReading(BaseModel):
    start_pct: float | None = None
    end_pct: float | None = None
    used_pct: float | None = None


class SetupOutcome(BaseModel):
    setup: Setup
    scope: str = "stint"
    stint_count: int = 0
    lap_count: int = 0
    best_lap_ms: int | None = None
    avg_lap_ms: float | None = None
    stddev_ms: float | None = None
    top_speed_kmh: float | None = None
    fuel_per_lap_l: float | None = None
    ve_per_lap: float | None = None
    tyre_wear: dict[str, WearReading] = Field(default_factory=dict)
    stints: list[ScopeStint] = Field(default_factory=list)
    lap: LapDetail | None = None
    warnings: list[str] = Field(default_factory=list)


class ValueDiff(BaseModel):
    key: str
    left: str | None = None
    right: str | None = None
    delta: float | None = None


class ParameterDiff(BaseModel):
    changed: list[ValueDiff] = Field(default_factory=list)
    only_left: list[str] = Field(default_factory=list)
    only_right: list[str] = Field(default_factory=list)
    same_count: int = 0
    total_keys: int = 0


class SetupFilters(BaseModel):
    """Limits which linked laps count for a comparison."""

    car: str = ""
    track: str = ""
    conditions: str = ""  # "" | "dry" | "wet"
    min_laps: int = 0
    since_days: int = 0


class Fairness(BaseModel):
    """How fair the measured comparison between two setups is."""

    comparable: bool = False
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    same_car: bool = False
    same_track: bool = False
    same_conditions: bool | None = None
    left_laps: int = 0
    right_laps: int = 0
    confidence: str = "niedrig"
    notes: list[str] = Field(default_factory=list)


class SetupComparison(BaseModel):
    mode: str
    left: SetupOutcome
    right: SetupOutcome
    parameters: ParameterDiff
    delta: dict[str, float | None] = Field(default_factory=dict)
    fairness: Fairness = Field(default_factory=Fairness)


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #


class SetupStore:
    """Setup archive plus stint links, persisted as one JSON file."""

    def __init__(self, root: Path) -> None:
        self.path = Path(root) / "setups.json"
        self._lock = threading.RLock()
        self._setups: dict[str, Setup] = {}
        self._links: dict[tuple[str, int], str] = {}
        self.load()

    # -- loading -----------------------------------------------------------
    def load(self) -> None:
        with self._lock:
            self._setups.clear()
            self._links.clear()
            if not self.path.exists():
                return
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001 - a broken archive must not block startup
                logger.warning("Could not read setup archive %s: %s", self.path, exc)
                return
            for item in payload.get("setups", []):
                try:
                    setup = Setup.model_validate(item)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Skipping unreadable setup: %s", exc)
                    continue
                self._setups[setup.id] = setup
            for item in payload.get("links", []):
                try:
                    link = SetupLink.model_validate(item)
                except Exception:  # noqa: BLE001
                    continue
                if link.setup_id in self._setups and link.stint_number >= 1:
                    self._links[(link.session_id, link.stint_number)] = link.setup_id

    def _persist(self) -> None:
        payload = {
            "setups": [
                setup.model_dump(mode="json")
                for setup in sorted(self._setups.values(), key=lambda item: item.updated_at)
            ],
            "links": [
                {"session_id": session_id, "stint_number": stint, "setup_id": setup_id}
                for (session_id, stint), setup_id in sorted(self._links.items())
            ],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # -- setups ------------------------------------------------------------
    def list_setups(self) -> list[Setup]:
        with self._lock:
            return sorted(self._setups.values(), key=lambda item: item.updated_at, reverse=True)

    def get_setup(self, setup_id: str) -> Setup | None:
        with self._lock:
            return self._setups.get(setup_id)

    def save(self, data: SetupInput, setup_id: str | None = None) -> Setup | None:
        """Create a setup, or replace one when ``setup_id`` exists.

        An identical setup is returned as-is, without a new timestamp or
        origin. Only a missing external id is filled in.
        """
        with self._lock:
            now = utcnow()
            current: Setup | None = None
            if setup_id:
                current = self._setups.get(setup_id)
                if current is None:
                    return None
                created = current.created_at
                external_id = data.external_id.strip() or current.external_id
                # The API always sends the default "bridge"; keep the origin
                # of an imported app setup unless the caller names another one.
                origin = current.origin or "bridge"
                if data.origin.strip() and data.origin.strip() != "bridge":
                    origin = data.origin.strip()
            else:
                setup_id = uuid.uuid4().hex[:10]
                created = now
                # A bridge-created setup can be pulled by the app and pushed
                # back later. Using its own id as the external key keeps that
                # round trip idempotent instead of creating a duplicate.
                external_id = data.external_id.strip() or setup_id
                origin = data.origin.strip() or "bridge"
            values = {
                str(key).strip(): str(value).strip()
                for key, value in data.values.items()
                if str(key).strip()
            }
            values.update(parse_values(data.payload))
            name = data.name.strip() or "Setup"
            car = data.car.strip()
            track = data.track.strip()
            notes = data.notes.strip()
            if current is not None and (
                current.name == name
                and current.car == car
                and current.track == track
                and current.notes == notes
                and current.values == values
            ):
                # The app pushes its whole archive on every sync. An unchanged
                # setup is not a new version: keep the old timestamp and the
                # origin, otherwise auto-link would treat it as freshly saved.
                # The external id is identity, not content: fill it in without
                # counting the setup as changed (older archives have none).
                if not current.external_id and external_id:
                    current.external_id = external_id
                    self._persist()
                return current
            setup = Setup(
                id=setup_id,
                name=name,
                car=car,
                track=track,
                notes=notes,
                values=values,
                external_id=external_id,
                origin=origin,
                created_at=created,
                updated_at=now,
            )
            self._setups[setup.id] = setup
            self._persist()
            return setup

    def delete(self, setup_id: str) -> bool:
        with self._lock:
            if self._setups.pop(setup_id, None) is None:
                return False
            for key, value in list(self._links.items()):
                if value == setup_id:
                    del self._links[key]
            self._persist()
            return True

    def external(self, external_id: str) -> Setup | None:
        """Find a setup by the id the phone uses for the same entry.

        Older archives have no external id, so the bridge id is accepted too.
        """
        wanted = external_id.strip()
        if not wanted:
            return None
        with self._lock:
            for setup in self._setups.values():
                if setup.external_id == wanted:
                    return setup
            return self._setups.get(wanted)

    def upsert_external(self, data: SetupInput) -> Setup:
        """Create or update a setup by its external id.

        The app can push its archive repeatedly: the same external id updates
        the same entry instead of growing duplicates.
        """
        with self._lock:
            current = self.external(data.external_id)
            saved = self.save(data, current.id if current else None)
            if saved is None:  # pragma: no cover - only a broken id can miss
                saved = self.save(data)
            assert saved is not None
            return saved

    # -- links -------------------------------------------------------------
    def links(self) -> list[SetupLink]:
        with self._lock:
            return [
                SetupLink(session_id=session_id, stint_number=stint, setup_id=setup_id)
                for (session_id, stint), setup_id in sorted(self._links.items())
            ]

    def link_map(self) -> dict[tuple[str, int], str]:
        with self._lock:
            return dict(self._links)

    def link_for(self, session_id: str, stint_number: int) -> str:
        with self._lock:
            return self._links.get((session_id, stint_number), "")

    def link(self, setup_id: str, session_id: str, stint_number: int) -> bool:
        with self._lock:
            if setup_id not in self._setups or not session_id or stint_number < 1:
                return False
            self._links[(session_id, stint_number)] = setup_id
            self._persist()
            return True

    def unlink(self, session_id: str, stint_number: int) -> bool:
        with self._lock:
            if self._links.pop((session_id, stint_number), None) is None:
                return False
            self._persist()
            return True


# --------------------------------------------------------------------------- #
# Comparison
# --------------------------------------------------------------------------- #


def _parameter_diff(left: dict[str, str], right: dict[str, str]) -> ParameterDiff:
    keys = sorted(set(left) | set(right), key=str.casefold)
    changed: list[ValueDiff] = []
    only_left: list[str] = []
    only_right: list[str] = []
    same = 0
    for key in keys:
        a = left.get(key)
        b = right.get(key)
        if a is None:
            only_right.append(key)
            continue
        if b is None:
            only_left.append(key)
            continue
        if a.strip() == b.strip():
            same += 1
            continue
        na, nb = _number(a), _number(b)
        changed.append(
            ValueDiff(
                key=key,
                left=a,
                right=b,
                delta=round(nb - na, 4) if na is not None and nb is not None else None,
            )
        )
    return ParameterDiff(
        changed=changed,
        only_left=only_left,
        only_right=only_right,
        same_count=same,
        total_keys=len(keys),
    )


def _wear_from_samples(
    laps: list[LapSummary],
    sample_loader: SampleLoader | None,
) -> dict[str, WearReading]:
    if not laps or sample_loader is None:
        return {}
    start_samples = _load(sample_loader, laps[0].id)
    end_samples = _load(sample_loader, laps[-1].id)
    if start_samples is None or end_samples is None:
        return {}
    if not start_samples.tyre_wear_raw or not end_samples.tyre_wear_raw:
        return {}
    start = start_samples.tyre_wear_raw[0]
    end = end_samples.tyre_wear_raw[-1]
    if len(start) < 4 or len(end) < 4:
        return {}
    readings: dict[str, WearReading] = {}
    for index, wheel in enumerate(WHEELS):
        start_pct = round(start[index] * 100, 2)
        end_pct = round(end[index] * 100, 2)
        readings[wheel] = WearReading(
            start_pct=start_pct,
            end_pct=end_pct,
            used_pct=round(max(end_pct - start_pct, 0.0), 2),
        )
    return readings


def _load(loader: SampleLoader, lap_id: str) -> LapSamples | None:
    try:
        return loader(lap_id)
    except Exception:  # noqa: BLE001 - missing telemetry is not an error here
        logger.debug("Could not load samples for %s", lap_id, exc_info=True)
        return None


def _matches(value: str, wanted: str) -> bool:
    return not wanted.strip() or wanted.strip().casefold() in value.casefold()


def _wet(lap: LapSummary) -> bool:
    return lap.conditions.rain > 0.05 or lap.conditions.wetness > 0.05


def _laps_for_setup(
    sessions: Iterable[SessionSummary],
    links: Iterable[SetupLink],
    setup_id: str,
    filters: SetupFilters | None = None,
    now: datetime | None = None,
) -> tuple[list[LapSummary], list[ScopeStint], list[str]]:
    filters = filters or SetupFilters()
    if filters.conditions not in ("", "dry", "wet"):
        raise ValueError("conditions must be dry, wet or empty")
    cutoff = None
    if filters.since_days > 0:
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=filters.since_days)
    wanted = {
        (link.session_id, link.stint_number)
        for link in links
        if link.setup_id == setup_id
    }
    laps: list[LapSummary] = []
    stints: list[ScopeStint] = []
    observed: set[tuple[str, int]] = set()
    warnings: list[str] = []
    for session in sessions:
        if not _matches(session.car, filters.car) or not _matches(session.track, filters.track):
            continue
        session_stints = {lap.stint_number for lap in session.laps}
        for stint in sorted(session_stints):
            if (session.id, stint) not in wanted:
                continue
            observed.add((session.id, stint))
            stint_laps = [
                lap
                for lap in session.laps
                if lap.stint_number == stint and lap.valid and not lap.out_lap and lap.lap_time_ms > 0
            ]
            if cutoff is not None:
                stint_laps = [lap for lap in stint_laps if lap.started_at >= cutoff]
            if filters.conditions:
                wet = filters.conditions == "wet"
                stint_laps = [lap for lap in stint_laps if _wet(lap) == wet]
            if filters.min_laps and len(stint_laps) < filters.min_laps:
                warnings.append(
                    f"Stint {stint} der Session {session.id} hat nur {len(stint_laps)} "
                    f"passende Runden (Filter: mindestens {filters.min_laps})."
                )
                continue
            stints.append(
                ScopeStint(
                    session_id=session.id,
                    stint_number=stint,
                    track=session.track,
                    car=session.car,
                    lap_count=len(stint_laps),
                )
            )
            laps.extend(stint_laps)
    laps.sort(key=lambda lap: lap.started_at)
    warnings.extend(
        f"Stint {stint} der Session {session_id} ist nicht mehr im Speicher."
        for session_id, stint in sorted(wanted - observed)
    )
    return laps, stints, warnings


def _outcome(
    setup: Setup,
    laps: list[LapSummary],
    stints: list[ScopeStint],
    mode: str,
    sample_loader: SampleLoader | None,
    warnings: list[str],
) -> SetupOutcome:
    outcome = SetupOutcome(
        setup=setup,
        scope=mode,
        stint_count=len(stints),
        stints=stints,
        warnings=list(warnings),
    )
    if not laps:
        outcome.warnings.append("Keine gültigen Runden für dieses Setup verknüpft.")
        return outcome

    usable = laps
    if mode == "lap":
        best = min(laps, key=lambda lap: lap.lap_time_ms)
        usable = [best]
        outcome.lap = LapDetail(
            lap_id=best.id,
            session_id=best.session_id,
            lap_number=best.lap_number,
            stint_number=best.stint_number,
            lap_time_ms=best.lap_time_ms,
            sector1_ms=best.sector1_ms,
            sector2_ms=best.sector2_ms,
            sector3_ms=best.sector3_ms,
            top_speed_kmh=best.top_speed_kmh,
            avg_speed_kmh=best.avg_speed_kmh,
            fuel_used_l=best.fuel_used_l,
            ve_used=best.ve_used,
            track=best.track,
            car=best.car,
        )

    times = [lap.lap_time_ms for lap in usable]
    outcome.lap_count = len(times)
    outcome.best_lap_ms = min(times)
    mean = sum(times) / len(times)
    outcome.avg_lap_ms = round(mean, 1)
    outcome.stddev_ms = (
        round((sum((time - mean) ** 2 for time in times) / len(times)) ** 0.5, 1)
        if len(times) > 1
        else 0.0
    )
    outcome.top_speed_kmh = round(max(lap.top_speed_kmh for lap in usable), 1)
    fuel = [lap.fuel_used_l for lap in usable if lap.fuel_used_l > 0]
    outcome.fuel_per_lap_l = round(sum(fuel) / len(fuel), 3) if fuel else (
        round(usable[0].fuel_used_l, 3) if usable[0].fuel_used_l > 0 else None
    )
    ve = [lap.ve_used for lap in usable if lap.ve_used > 0]
    outcome.ve_per_lap = round(sum(ve) / len(ve), 4) if ve else None
    outcome.tyre_wear = _wear_from_samples(usable, sample_loader)
    return outcome


SAFETY_TERMS = (
    "bremse",
    "brems",
    "brake",
    "bias",
    "reifendruck",
    "pressure",
    "feder",
    "spring",
    "sturz",
    "camber",
    "stab",
    "anti-roll",
    "arb",
    "bodenfreiheit",
    "ride height",
    "dämpfer",
    "damper",
)


def _safety_changes(diff: ParameterDiff) -> list[str]:
    return [
        change.key
        for change in diff.changed
        if any(term in change.key.casefold() for term in SAFETY_TERMS)
    ]


def _condition(laps: list[LapSummary]) -> bool | str | None:
    if not laps:
        return None
    wet = sum(1 for lap in laps if _wet(lap))
    if wet == 0:
        return False
    if wet == len(laps):
        return True
    return "mixed"


def _fairness(
    left: Setup,
    right: Setup,
    left_laps: list[LapSummary],
    right_laps: list[LapSummary],
    diff: ParameterDiff,
    outcome_left: SetupOutcome,
    outcome_right: SetupOutcome,
    filters: SetupFilters,
) -> Fairness:
    same_car = bool(left.car.strip()) and left.car.strip().casefold() == right.car.strip().casefold()
    same_track = (
        bool(left.track.strip()) and left.track.strip().casefold() == right.track.strip().casefold()
    )
    condition_left = _condition(left_laps)
    condition_right = _condition(right_laps)
    if condition_left is None or condition_right is None:
        same_conditions: bool | None = None
    elif condition_left == "mixed" or condition_right == "mixed":
        same_conditions = False
    else:
        same_conditions = condition_left == condition_right

    reasons: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    if not same_car:
        reasons.append(
            "Die Setups haben kein gemeinsames Fahrzeug"
            + (f" ({left.car or 'ohne Angabe'} gegen {right.car or 'ohne Angabe'})." if left.car or right.car else ".")
        )
    if not same_track:
        reasons.append(
            "Die Setups haben keine gemeinsame Strecke"
            + (f" ({left.track or 'ohne Angabe'} gegen {right.track or 'ohne Angabe'})." if left.track or right.track else ".")
        )
    if not left_laps or not right_laps:
        reasons.append("Auf mindestens einer Seite fehlen gültige Runden im Vergleich.")

    if same_conditions is False:
        warnings.append("Die Runden stammen nicht aus denselben Bedingungen (trocken/nass).")
    if 0 < len(left_laps) < 3 or 0 < len(right_laps) < 3:
        warnings.append("Weniger als 3 gültige Runden auf einer Seite: der Vergleich ist unsicher.")
    if left_laps and right_laps:
        ratio = max(len(left_laps), len(right_laps)) / max(min(len(left_laps), len(right_laps)), 1)
        if ratio > 2:
            warnings.append(
                f"Sehr unterschiedliche Rundenzahl ({len(left_laps)} gegen {len(right_laps)})."
            )

    risky = _safety_changes(diff)
    if risky:
        warnings.append(
            "Sicherheitsrelevant geändert: "
            + ", ".join(risky)
            + ". Prüfe die Änderung auf der Strecke, nicht nur die Rundenzeit."
        )

    for wheel in WHEELS:
        a = outcome_left.tyre_wear.get(wheel)
        b = outcome_right.tyre_wear.get(wheel)
        if a is None or b is None or a.used_pct is None or b.used_pct is None:
            continue
        spread = abs(a.used_pct - b.used_pct)
        if spread > 10.0:
            warnings.append(
                f"Reifenverschleiß {wheel} unterscheidet sich um {spread:.1f} Prozentpunkte "
                "– vergleiche nur Stints mit ähnlicher Länge."
            )

    comparable = same_car and same_track and bool(left_laps) and bool(right_laps)
    if comparable and not reasons:
        reasons.append("Fahrzeug, Strecke und gültige Runden passen zusammen.")

    if not comparable:
        confidence = "niedrig"
    elif len(left_laps) >= 5 and len(right_laps) >= 5 and same_conditions:
        confidence = "hoch"
    elif len(left_laps) >= 3 and len(right_laps) >= 3:
        confidence = "mittel"
    else:
        confidence = "niedrig"

    notes.append(
        f"Gültige Runden im Vergleich: {len(left_laps)} links, {len(right_laps)} rechts."
    )
    if same_conditions is True:
        notes.append("Beide Seiten: " + ("nasse Bedingungen." if condition_left else "trockene Bedingungen."))
    active = []
    if filters.conditions:
        active.append("nass" if filters.conditions == "wet" else "trocken")
    if filters.min_laps:
        active.append(f"mindestens {filters.min_laps} Runden")
    if filters.since_days:
        active.append(f"letzte {filters.since_days} Tage")
    if filters.car:
        active.append(f"Fahrzeug {filters.car}")
    if filters.track:
        active.append(f"Strecke {filters.track}")
    if active:
        notes.append("Filter aktiv: " + ", ".join(active) + ".")

    return Fairness(
        comparable=comparable,
        reasons=reasons,
        warnings=warnings,
        same_car=same_car,
        same_track=same_track,
        same_conditions=same_conditions,
        left_laps=len(left_laps),
        right_laps=len(right_laps),
        confidence=confidence,
        notes=notes,
    )


def compare_setups(
    left: Setup,
    right: Setup,
    sessions: Iterable[SessionSummary],
    links: Iterable[SetupLink],
    mode: str = "stint",
    sample_loader: SampleLoader | None = None,
    filters: SetupFilters | None = None,
) -> SetupComparison:
    """Compare values and measured pace of two setups.

    ``mode="lap"`` uses the fastest valid lap of each setup, ``mode="stint"``
    uses every valid lap (outlaps excluded) of the linked stints. ``filters``
    narrows the linked laps before they are measured.
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    filters = filters or SetupFilters()
    sessions = list(sessions)
    links = list(links)

    left_laps, left_stints, left_warnings = _laps_for_setup(
        sessions, links, left.id, filters
    )
    right_laps, right_stints, right_warnings = _laps_for_setup(
        sessions, links, right.id, filters
    )
    left_out = _outcome(left, left_laps, left_stints, mode, sample_loader, left_warnings)
    right_out = _outcome(right, right_laps, right_stints, mode, sample_loader, right_warnings)

    delta: dict[str, float | None] = {}

    def add_delta(key: str, a: float | int | None, b: float | int | None, digits: int = 3) -> None:
        delta[key] = round(float(b) - float(a), digits) if a is not None and b is not None else None

    add_delta("best_lap_ms", left_out.best_lap_ms, right_out.best_lap_ms, 0)
    add_delta("avg_lap_ms", left_out.avg_lap_ms, right_out.avg_lap_ms, 1)
    add_delta("stddev_ms", left_out.stddev_ms, right_out.stddev_ms, 1)
    add_delta("top_speed_kmh", left_out.top_speed_kmh, right_out.top_speed_kmh, 1)
    add_delta("fuel_per_lap_l", left_out.fuel_per_lap_l, right_out.fuel_per_lap_l, 3)
    add_delta("ve_per_lap", left_out.ve_per_lap, right_out.ve_per_lap, 4)
    for wheel in WHEELS:
        a = left_out.tyre_wear.get(wheel)
        b = right_out.tyre_wear.get(wheel)
        add_delta(
            f"wear_{wheel}",
            a.used_pct if a is not None else None,
            b.used_pct if b is not None else None,
            2,
        )

    parameters = _parameter_diff(left.values, right.values)

    return SetupComparison(
        mode=mode,
        left=left_out,
        right=right_out,
        parameters=parameters,
        delta=delta,
        fairness=_fairness(
            left,
            right,
            left_laps,
            right_laps,
            parameters,
            left_out,
            right_out,
            filters,
        ),
    )


# --------------------------------------------------------------------------- #
# Automatic stint assignment
# --------------------------------------------------------------------------- #


class AutoLink(BaseModel):
    session_id: str
    stint_number: int
    setup_id: str
    setup_name: str
    reason: str = ""


class AutoLinkResult(BaseModel):
    dry_run: bool = False
    linked: list[AutoLink] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)


def auto_link(
    store: SetupStore,
    sessions: list[SessionSummary],
    dry_run: bool = False,
) -> AutoLinkResult:
    """Assign setups to unlinked stints by car, track and time.

    A setup only counts for a stint when it was already saved before the stint
    started. Of the remaining candidates the most recently updated wins. With
    ``dry_run`` the result is reported but nothing is stored.
    """
    result = AutoLinkResult(dry_run=dry_run)
    existing = store.link_map()
    setups = store.list_setups()

    for session in sorted(sessions, key=lambda item: item.started_at):
        for stint in sorted({lap.stint_number for lap in session.laps}):
            if (session.id, stint) in existing:
                continue
            stint_laps = [lap for lap in session.laps if lap.stint_number == stint]
            if not stint_laps:
                continue
            started_at = min(lap.started_at for lap in stint_laps)
            candidates = [
                setup
                for setup in setups
                if setup.car.strip()
                and setup.track.strip()
                and setup.car.strip().casefold() in session.car.casefold()
                and setup.track.strip().casefold() in session.track.casefold()
                and max(setup.created_at, setup.updated_at) <= started_at
            ]
            if not candidates:
                result.skipped.append(
                    f"Session {session.id}, Stint {stint}: kein Setup mit passendem "
                    "Fahrzeug und passender Strecke vor dem Stintbeginn."
                )
                continue
            chosen = max(candidates, key=lambda setup: setup.updated_at)
            result.linked.append(
                AutoLink(
                    session_id=session.id,
                    stint_number=stint,
                    setup_id=chosen.id,
                    setup_name=chosen.name,
                    reason=(
                        "Fahrzeug und Strecke passen; das Setup war vor dem "
                        "Stintbeginn zuletzt aktualisiert."
                    ),
                )
            )
            if not dry_run:
                store.link(chosen.id, session.id, stint)
                existing[(session.id, stint)] = chosen.id
    return result
