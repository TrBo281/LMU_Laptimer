"""Import and export of setup files.

LMU stores setups as nested JSON (the rFactor ``.svm`` layout). The Android
app and the bridge archive use flat ``key=value`` text. This module converts
between both worlds without knowing every car-specific key, so new setup
fields keep working.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .setups import Setup, SetupInput, parse_values


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def flatten_json(value: Any, prefix: str = "") -> dict[str, str]:
    """Flatten nested JSON to ``parent/child`` keys with text values."""
    result: dict[str, str] = {}
    if isinstance(value, dict):
        for key, item in value.items():
            name = f"{prefix}/{key}" if prefix else str(key)
            result.update(flatten_json(item, name))
    elif isinstance(value, list):
        scalars = [item for item in value if not isinstance(item, (dict, list))]
        if len(scalars) == len(value):
            result[prefix] = ", ".join(_scalar(item) for item in value)
        else:
            for index, item in enumerate(value):
                name = f"{prefix}/{index}" if prefix else str(index)
                result.update(flatten_json(item, name))
    elif prefix:
        result[prefix] = _scalar(value)
    return result


def _from_json(payload: Any) -> tuple[dict[str, str], dict[str, str]]:
    """Return ``(values, meta)`` for a decoded JSON setup."""
    meta: dict[str, str] = {}
    if not isinstance(payload, dict):
        return flatten_json(payload), meta

    for key in ("name", "car", "track", "notes"):
        item = payload.get(key)
        if isinstance(item, str):
            meta[key] = item.strip()

    values = payload.get("values")
    if isinstance(values, dict):
        return flatten_json(values), meta
    return flatten_json(payload), meta


def import_setup_text(
    text: str,
    name: str = "",
    car: str = "",
    track: str = "",
    filename: str = "",
) -> SetupInput:
    """Read a setup from JSON or ``key=value`` text.

    JSON is tried first when the text starts with ``{`` or ``[``. A nested
    LMU/rFactor document is flattened to slash-separated keys; a document with
    a flat ``values`` map is taken as-is. Everything else uses the same parser
    as the setup editor.
    """
    raw = (text or "").lstrip("\ufeff").strip()
    meta: dict[str, str] = {}
    values: dict[str, str] = {}

    if raw.startswith(("{", "[")):
        try:
            values, meta = _from_json(json.loads(raw))
        except json.JSONDecodeError:
            values = {}

    if not values:
        values = parse_values(raw)

    fallback = Path(filename).stem if filename else ""
    chosen_name = (
        name.strip()
        or meta.get("name", "")
        or fallback
        or "Setup"
    )
    # A flat export contains no metadata; the caller's values win.
    return SetupInput(
        name=chosen_name,
        car=car.strip() or meta.get("car", ""),
        track=track.strip() or meta.get("track", ""),
        notes=meta.get("notes", ""),
        values=values,
        origin="bridge",
    )


def import_setup_file(path: Path, car: str = "", track: str = "") -> SetupInput:
    """Read a setup file from disk, tolerating the usual encodings."""
    data = Path(path).read_bytes()
    text = ""
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    return import_setup_text(text, car=car, track=track, filename=Path(path).name)


def export_setup_text(setup: Setup) -> str:
    """Write a setup as deterministic ``key=value`` lines."""
    keys = sorted(setup.values, key=str.casefold)
    return "\n".join(f"{key}={setup.values[key]}" for key in keys)
