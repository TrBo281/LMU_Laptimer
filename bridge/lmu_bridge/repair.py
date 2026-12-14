"""One-time repair of stored laps: add the reasons the trace proves.

Laps recorded before the reason list existed have no ``invalid_reasons``.
The 50-Hz trace can prove two of the reasons without guessing:

- ``teleport``: the lap distance jumps, so the car was moved or reset.
- ``incomplete``: the trace is too short or too sparse to be a whole lap.

Nothing else is written. Lap time, sectors, valid flag and every other field
stay as they are, so the archive keeps its history.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from .laps import MIN_LAP_FRAMES, trace_teleported
from .models import LapSamples
from .store import Store, _write_json

logger = logging.getLogger(__name__)

# Only these reasons may be derived from a trace alone.
SAFE_REASONS = ("teleport", "incomplete")
# Below this rate the trace cannot show a lap shape.
MIN_SAMPLE_HZ = 5.0


def trace_reasons(samples: LapSamples | None) -> list[str]:
    """Reasons that the stored trace itself proves, or an empty list."""
    if samples is None:
        return []
    distances = list(samples.distance_m)
    if len(distances) < MIN_LAP_FRAMES:
        return ["incomplete"]
    if samples.sample_hz and samples.sample_hz < MIN_SAMPLE_HZ:
        return ["incomplete"]
    # Same rule as the live recorder, including the line crossing at the end.
    if trace_teleported(distances):
        return ["teleport"]
    return []


def merge_reasons(existing: list[str], derived: list[str]) -> list[str]:
    """Keep existing reasons, append only safe new ones, never duplicate."""
    merged = list(existing)
    for reason in derived:
        if reason in SAFE_REASONS and reason not in merged:
            merged.append(reason)
    return merged


def _rewrite_lap_reasons(path: Path, reasons: list[str]) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"unexpected lap payload in {path}")
    before = {key: value for key, value in payload.items() if key != "invalid_reasons"}
    payload["invalid_reasons"] = reasons
    _write_json(path, payload)
    written = json.loads(path.read_text(encoding="utf-8"))
    for key, value in before.items():
        if written.get(key) != value:
            raise RuntimeError(f"field {key} changed in {path}")
    return written


def backfill_laps(store: Store, *, dry_run: bool = True) -> dict:
    """Add the trace reasons to laps that have none yet.

    Returns a summary dict. With ``dry_run`` nothing is written.
    """
    changes: list[tuple[str, str, list[str]]] = []
    counts = {reason: 0 for reason in SAFE_REASONS}
    checked = 0
    for session in store.list_sessions():
        for lap in session.laps:
            checked += 1
            if lap.invalid_reasons:
                continue
            samples = store.get_samples(lap.id)
            derived = trace_reasons(samples)
            merged = merge_reasons(lap.invalid_reasons, derived)
            if merged == lap.invalid_reasons:
                continue
            for reason in merged:
                if reason in counts and reason not in lap.invalid_reasons:
                    counts[reason] += 1
            changes.append((session.id, lap.id, merged))

    if not dry_run:
        for session_id, lap_id, reasons in changes:
            path = store.sessions_dir / session_id / "laps" / f"{lap_id}.json"
            try:
                _rewrite_lap_reasons(path, reasons)
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the run
                logger.warning("Could not repair %s: %s", path, exc)

    return {
        "checked": checked,
        "changed": len(changes),
        "teleport": counts.get("teleport", 0),
        "incomplete": counts.get("incomplete", 0),
        "dry_run": dry_run,
    }
