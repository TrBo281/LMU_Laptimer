"""Prueft, ob die Version in README, App und Bridge gleich ist.

Aufruf:
    python tools/check_version.py
    python tools/check_version.py --tag v1.2.0

Rueckgabewert 0, wenn alles passt, sonst 1.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (Datei, Beschreibung, Muster mit einer Gruppe fuer die Version)
SOURCES = [
    (
        "README.md",
        "README",
        re.compile(r"\*\*Version (\d+\.\d+\.\d+)\*\*"),
    ),
    (
        "android/app/build.gradle.kts",
        "App (versionName)",
        re.compile(r'versionName\s*=\s*"(\d+\.\d+\.\d+)"'),
    ),
    (
        "bridge/lmu_bridge/__init__.py",
        "Bridge (__version__)",
        re.compile(r'__version__\s*=\s*"(\d+\.\d+\.\d+)"'),
    ),
]


def read_version(relative: str, label: str, pattern: re.Pattern[str]) -> str | None:
    path = ROOT / relative
    if not path.exists():
        print(f"FEHLER: {relative} fehlt")
        return None
    match = pattern.search(path.read_text(encoding="utf-8"))
    if match is None:
        print(f"FEHLER: keine Version in {relative} ({label}) gefunden")
        return None
    return match.group(1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Versionen im Projekt vergleichen")
    parser.add_argument(
        "--tag",
        help="Git-Tag pruefen, z. B. v1.2.0 (ohne Tag wird nur verglichen)",
    )
    args = parser.parse_args()

    found: dict[str, str] = {}
    for relative, label, pattern in SOURCES:
        version = read_version(relative, label, pattern)
        if version is None:
            return 1
        found[f"{label} ({relative})"] = version

    for source, version in found.items():
        print(f"{version}  {source}")

    versions = set(found.values())
    if len(versions) != 1:
        print("FEHLER: die Versionen sind nicht gleich:")
        for source, version in found.items():
            print(f"  {version}  {source}")
        return 1

    version = versions.pop()

    if args.tag is not None:
        tag_version = args.tag[1:] if args.tag.startswith("v") else args.tag
        if tag_version != version:
            print(f"FEHLER: Tag {args.tag} passt nicht zur Version {version}")
            return 1
        print(f"Tag {args.tag} passt zur Version {version}")

    print(f"OK: Version {version} ist an allen Stellen gleich")
    return 0


if __name__ == "__main__":
    sys.exit(main())
