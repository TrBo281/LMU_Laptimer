"""Add the trace reasons to laps that were recorded without them.

Run it once on the PC with the archive:

    .venv\\Scripts\\python.exe scripts\\backfill_reasons.py
    .venv\\Scripts\\python.exe scripts\\backfill_reasons.py --dry-run
    .venv\\Scripts\\python.exe scripts\\backfill_reasons.py --data C:\\Pfad\\zu\\data

Only the reasons ``teleport`` and ``incomplete`` are added, and only to laps
that have no reasons yet. Lap time, sectors, the valid flag and everything
else stay untouched. Restart the bridge afterwards so the app sees the new
list.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE_DIR))

from lmu_bridge.repair import backfill_laps  # noqa: E402
from lmu_bridge.store import Store  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Runden-Gründe aus den Spuren ergänzen")
    parser.add_argument(
        "--data",
        default=str(BRIDGE_DIR / "data"),
        help="Datenordner der Bridge (Standard: bridge/data)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="nur zeigen, was sich ändern würde",
    )
    args = parser.parse_args()

    data_dir = Path(args.data).resolve()
    if not (data_dir / "sessions").exists():
        print(f"Kein Archiv gefunden: {data_dir / 'sessions'}")
        print("Bitte den Ordner mit --data angeben.")
        return 1

    store = Store(data_dir)
    summary = backfill_laps(store, dry_run=args.dry_run)

    print(f"Archiv:      {data_dir}")
    print(f"Geprüft:     {summary['checked']} Runden")
    if summary["changed"] == 0:
        print("Ergänzt:     nichts – alle Runden haben schon Gründe oder saubere Spuren.")
        return 0
    print(f"Ergänzt:     {summary['changed']} Runden")
    print(f"  teleport:   {summary['teleport']}")
    print(f"  incomplete: {summary['incomplete']}")
    if args.dry_run:
        print("\nProbelauf: es wurde nichts geschrieben. Ohne --dry-run wird es gespeichert.")
    else:
        print("\nGespeichert. Bridge neu starten, dann holt die App die Gründe beim Abgleich.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
