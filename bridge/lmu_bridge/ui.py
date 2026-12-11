"""Local desktop window for the bridge.

The bridge can run headless (``--no-ui``). On Windows it opens a small
pit-wall cockpit instead: source status, speed, gear, lap times, fuel, tyres,
storage usage plus shortcuts to the pairing page, the engineer page and the
data folder. Everything is read in-process from the recorder, so the window
needs no token and no HTTP round trip.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from . import __version__
from .config import Config

logger = logging.getLogger(__name__)

FONT = "Consolas"
BG = "#0b0d0c"
PANEL = "#151916"
LINE = "#29312b"
TEXT = "#eef3ee"
DIM = "#8b9a8f"
LIME = "#b6ff3b"
CYAN = "#54d7ff"
WARN = "#ffb84d"
BAD = "#ff5d5d"
FLAG_COLORS = {
    "green": LIME,
    "yellow": WARN,
    "red": BAD,
    "blue": CYAN,
    "checkered": TEXT,
    "none": DIM,
}
FLAG_NAMES = {
    "green": "GRÜN",
    "yellow": "GELB",
    "red": "ROT",
    "blue": "BLAU",
    "checkered": "ZIEL",
    "none": "KEINE",
}
REFRESH_MS = 250
USAGE_SECONDS = 5.0


def format_time(seconds: float | None) -> str:
    """``1:23.456`` for lap times, ``–`` when the value is missing."""
    if not seconds or seconds <= 0:
        return "–"
    minutes = int(seconds // 60)
    rest = seconds - minutes * 60
    return f"{minutes}:{rest:06.3f}" if minutes else f"{rest:.3f}"


def format_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


class BridgeWindow:
    """Tkinter window bound to a running ``create_app`` instance."""

    def __init__(self, config: Config, app: Any, server: Any = None) -> None:
        import tkinter as tk

        self.tk = tk
        self.config = config
        self.app = app
        self.server = server
        self.closed = False
        self._usage: dict[str, Any] = {}
        self._usage_at = 0.0

        root = tk.Tk()
        self.root = root
        root.title(f"LMU Laptimer Bridge {__version__}")
        root.configure(bg=BG)
        root.geometry("860x620")
        root.minsize(820, 580)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _event: self.close())

        self._build()
        # Some launchers start hidden or minimized; the cockpit should be visible.
        root.update_idletasks()
        root.deiconify()
        root.after(400, root.deiconify)
        self.refresh()

    # -- layout ------------------------------------------------------------
    def _label(
        self,
        parent: Any,
        text: str,
        size: int = 11,
        color: str = TEXT,
        weight: str = "normal",
        bg: str = BG,
    ) -> Any:
        return self.tk.Label(
            parent,
            text=text,
            font=(FONT, size, weight),
            fg=color,
            bg=bg,
            anchor="w",
        )

    def _panel(self, parent: Any, **pack: Any) -> Any:
        frame = self.tk.Frame(
            parent,
            bg=PANEL,
            highlightbackground=LINE,
            highlightthickness=1,
        )
        frame.pack(**pack)
        return frame

    def _button(
        self,
        parent: Any,
        text: str,
        command: Any,
        primary: bool = False,
        danger: bool = False,
    ) -> Any:
        button = self.tk.Button(
            parent,
            text=text,
            command=command,
            font=(FONT, 10, "bold" if primary else "normal"),
            bg=LIME if primary else PANEL,
            fg=BG if primary else (BAD if danger else TEXT),
            activebackground=LINE,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            highlightthickness=0,
        )
        button.pack(side="left", padx=(0, 8))
        return button

    def _build(self) -> None:
        tk = self.tk
        root = self.root

        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=18, pady=(14, 2))
        self._label(header, "LMU LAP TIMER · BRIDGE", 14, LIME, "bold").pack(side="left")
        self.source_label = self._label(header, "startet …", 10, DIM)
        self.source_label.pack(side="right")

        status = tk.Frame(root, bg=BG)
        status.pack(fill="x", padx=18, pady=(4, 0))
        self.dot = self._label(status, "●", 12, WARN)
        self.dot.pack(side="left")
        self.status_label = self._label(status, "Bridge startet …", 11, TEXT)
        self.status_label.pack(side="left", padx=(6, 0))
        self.flag_label = self._label(status, "–", 11, DIM, "bold")
        self.flag_label.pack(side="right")

        self.track_label = self._label(root, "keine Telemetrie", 11, DIM)
        self.track_label.pack(fill="x", padx=18, pady=(2, 10))

        footer = tk.Frame(root, bg=BG)
        footer.pack(side="bottom", fill="x", padx=18, pady=14)
        self._button(footer, "Pairing-Seite", self.open_pairing, primary=True)
        self._button(footer, "Engineer-Ansicht", self.open_engineer)
        self.token_button = self._button(footer, "Token kopieren", self.copy_token)
        self._button(footer, "Datenordner", self.open_data)
        self.voice_button = self._button(footer, "Sprache: –", self.toggle_voice)
        self._button(footer, "Beenden", self.close, danger=True)

        stats = self._panel(root, fill="x", padx=18)
        self.values: dict[str, Any] = {}
        cells = (
            ("speed", "SPEED km/h", CYAN),
            ("gear", "GANG", TEXT),
            ("lap", "RUNDE", TEXT),
            ("delta", "DELTA", LIME),
        )
        for column, (key, title, color) in enumerate(cells):
            cell = tk.Frame(stats, bg=PANEL)
            cell.grid(row=0, column=column, sticky="nsew", padx=14, pady=(10, 12))
            self._label(cell, title, 9, DIM, bg=PANEL).pack(fill="x")
            value = self._label(cell, "–", 26, color, "bold", PANEL)
            value.pack(fill="x")
            self.values[key] = value
            stats.columnconfigure(column, weight=1)

        middle = tk.Frame(root, bg=BG)
        middle.pack(fill="both", expand=True, padx=18, pady=(10, 0))

        fuel = self._panel(middle, side="left", fill="both", expand=True, padx=(0, 7))
        self._label(fuel, "KRAFTSTOFF", 9, DIM, bg=PANEL).pack(anchor="w", padx=14, pady=(10, 0))
        self.fuel_value = self._label(fuel, "–", 24, CYAN, "bold", PANEL)
        self.fuel_value.pack(fill="x", padx=14)
        self.fuel_bar = tk.Canvas(fuel, height=9, bg=LINE, highlightthickness=0)
        self.fuel_bar.pack(fill="x", padx=14, pady=(6, 6))
        self.fuel_detail = self._label(fuel, "–", 9, DIM, bg=PANEL)
        self.fuel_detail.pack(fill="x", padx=14)
        self.ve_detail = self._label(fuel, "–", 9, DIM, bg=PANEL)
        self.ve_detail.pack(fill="x", padx=14, pady=(2, 12))

        tyres = self._panel(middle, side="left", fill="both", expand=True, padx=(7, 0))
        self._label(tyres, "REIFEN", 9, DIM, bg=PANEL).pack(anchor="w", padx=14, pady=(10, 4))
        grid = tk.Frame(tyres, bg=PANEL)
        grid.pack(fill="both", expand=True, padx=8, pady=(0, 10))
        self.tyre_labels: list[tuple[Any, Any, Any, Any]] = []
        for index, name in enumerate(("VL", "VR", "HL", "HR")):
            cell = tk.Frame(grid, bg=PANEL)
            cell.grid(row=index // 2, column=index % 2, sticky="nsew", padx=6, pady=3)
            title_row = tk.Frame(cell, bg=PANEL)
            title_row.pack(fill="x")
            self._label(title_row, name, 11, LIME, "bold", PANEL).pack(side="left")
            compound = self._label(title_row, "", 9, DIM, bg=PANEL)
            compound.pack(side="right")
            main = self._label(cell, "–", 13, TEXT, "bold", PANEL)
            main.pack(fill="x")
            sub = self._label(cell, "–", 9, DIM, bg=PANEL)
            sub.pack(fill="x")
            brake = self._label(cell, "–", 9, DIM, bg=PANEL)
            brake.pack(fill="x")
            self.tyre_labels.append((compound, main, sub, brake))
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        laps = tk.Frame(root, bg=BG)
        laps.pack(fill="x", padx=18, pady=(10, 0))
        self.lap_values: dict[str, Any] = {}
        lap_cells = (
            ("current", "AKTUELLE RUNDE"),
            ("last", "LETZTE RUNDE"),
            ("best", "BESTE RUNDE"),
        )
        for column, (key, title) in enumerate(lap_cells):
            cell = tk.Frame(laps, bg=BG)
            cell.grid(row=0, column=column, sticky="nsew", padx=(0, 18))
            self._label(cell, title, 9, DIM).pack(anchor="w")
            value = self._label(cell, "–", 15, TEXT, "bold")
            value.pack(anchor="w")
            self.lap_values[key] = value
            laps.columnconfigure(column, weight=1)

        self.storage_label = self._label(root, "Speicher wird gelesen …", 9, DIM)
        self.storage_label.pack(fill="x", padx=18, pady=(6, 0))
        self.path_label = self._label(root, "", 9, DIM)
        self.path_label.pack(fill="x", padx=18)
        self._update_voice_button()

    # -- actions -----------------------------------------------------------
    def _open(self, path: str) -> None:
        webbrowser.open(f"http://127.0.0.1:{self.config.port}{path}")

    def open_pairing(self) -> None:
        self._open("/pair")

    def open_engineer(self) -> None:
        self._open(f"/engineer#t={self.config.token}")

    def open_data(self) -> None:
        folder = str(self.config.data_dir)
        try:
            os.startfile(folder)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            webbrowser.open(Path(folder).as_uri())

    def toggle_voice(self) -> None:
        voice = getattr(self.app.state, "voice", None)
        if voice is None or not getattr(voice, "supported", False):
            return
        voice.set_enabled(not voice.enabled)
        self._update_voice_button()

    def _update_voice_button(self) -> None:
        voice = getattr(self.app.state, "voice", None)
        if voice is None or not getattr(voice, "supported", False):
            self.voice_button.config(text="Sprache: aus", state="disabled")
            return
        self.voice_button.config(text=f"Sprache: {'Ein' if voice.enabled else 'Aus'}")

    def copy_token(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.config.token)
        self.token_button.config(text="Token kopiert")
        self.root.after(1500, lambda: self.token_button.config(text="Token kopieren"))

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.server is not None:
            self.server.should_exit = True
        self.root.destroy()

    # -- live data ---------------------------------------------------------
    def refresh(self) -> None:
        if self.closed:
            return
        state = self.app.state
        recorder = getattr(state, "recorder", None)
        if recorder is None or (self.server is not None and not self.server.started):
            self.status_label.config(text="Bridge startet …")
            self.root.after(REFRESH_MS, self.refresh)
            return

        live = recorder.live()
        stats = recorder.stats()
        age = stats.get("last_frame_age_s")
        fresh = live.connected and (age is None or age < 3.0)

        self.dot.config(fg=LIME if fresh else WARN)
        if fresh:
            detail = f" · letztes Paket vor {age:.1f} s" if age is not None else ""
            self.status_label.config(text=f"verbunden{detail}")
        else:
            self.status_label.config(text="warte auf Telemetrie")
        source = live.source if live.connected else getattr(state, "source_name", live.source)
        self.source_label.config(text=f"QUELLE {source.upper()}")

        flag = FLAG_NAMES.get(live.flag, (live.flag or "none").upper())
        flag_detail = f" · {live.flag_detail}" if live.flag_detail else ""
        self.flag_label.config(text=flag + flag_detail, fg=FLAG_COLORS.get(live.flag, DIM))

        if live.connected and live.track:
            position = f" · P{live.position}/{live.num_vehicles}" if live.position else ""
            self.track_label.config(
                text=f"{live.track} · {live.car} · {live.session_type}{position}",
                fg=TEXT,
            )
        else:
            self.track_label.config(
                text="keine Telemetrie – LMU starten oder Demo-Modus nutzen",
                fg=DIM,
            )

        if live.connected:
            self.values["speed"].config(text=f"{live.speed_kmh:.0f}")
            self.values["gear"].config(text=str(live.gear) if live.gear else "N")
            self.values["lap"].config(text=str(live.lap_number))
            delta = live.delta_best_s
            self.values["delta"].config(
                text=f"{delta:+.3f}",
                fg=LIME if delta <= 0 else WARN,
            )
        else:
            for label in self.values.values():
                label.config(text="–")
            self.values["delta"].config(fg=LIME)

        self.lap_values["current"].config(
            text=format_time(live.current_lap_s) if live.connected else "–"
        )
        self.lap_values["last"].config(text=format_time(live.last_lap_s))
        self.lap_values["best"].config(text=format_time(live.best_lap_s))

        fuel_l = live.fuel_l
        capacity = live.fuel_capacity_l
        self.fuel_value.config(text=f"{fuel_l:.1f} L" if live.connected else "–")
        self.fuel_bar.delete("all")
        if capacity > 0 and live.connected:
            ratio = max(0.0, min(1.0, fuel_l / capacity))
            color = BAD if ratio < 0.15 else (WARN if ratio < 0.35 else CYAN)
            width = max(self.fuel_bar.winfo_width(), 60)
            self.fuel_bar.create_rectangle(0, 0, int(width * ratio), 9, fill=color, outline="")
            self.fuel_detail.config(text=f"von {capacity:.0f} L · {ratio * 100:.0f} %")
        else:
            self.fuel_detail.config(text="keine Tankgröße gemeldet")

        per_lap = live.fuel_per_lap_stint
        range_laps = f"{fuel_l / per_lap:.1f} Runden" if per_lap > 0 else "–"
        self.ve_detail.config(
            text=(
                f"VE {live.virtual_energy * 100:.1f} % · Verbrauch {per_lap:.2f} L/Rd"
                f" · reicht {range_laps}"
            )
        )

        tyres = live.tyres
        for index, (compound, main, sub, brake) in enumerate(self.tyre_labels):
            if index < len(tyres):
                tyre = tyres[index]
                compound.config(text=tyre.compound or "")
                main.config(
                    text=f"{tyre.temp_center_c:.0f} °C",
                    fg=WARN if tyre.temp_center_c >= 100 else TEXT,
                )
                sub.config(text=f"{tyre.pressure_kpa / 100:.2f} bar · {tyre.wear_raw * 100:.0f} %")
                brake.config(text=f"Bremse {tyre.brake_temp_c:.0f} °C")
            else:
                compound.config(text="")
                main.config(text="–", fg=TEXT)
                sub.config(text="keine Reifendaten")
                brake.config(text="")

        store = getattr(state, "store", None)
        now = time.monotonic()
        if store is not None and now - self._usage_at >= USAGE_SECONDS:
            try:
                self._usage = store.usage()
                self._usage_at = now
            except OSError:
                logger.debug("Could not read spool usage", exc_info=True)
        if self._usage:
            sessions = int(self._usage.get("sessions", 0))
            laps = int(self._usage.get("laps", 0))
            self.storage_label.config(
                text=(
                    f"{sessions} {'Session' if sessions == 1 else 'Sessions'} · "
                    f"{laps} {'Runde' if laps == 1 else 'Runden'} · "
                    f"{format_bytes(int(self._usage.get('total_bytes', 0)))} auf der Platte · "
                    f"{stats.get('frames_received', 0)} Frames"
                )
            )
        self.path_label.config(text=f"Daten: {self.config.data_dir}")

        self.root.after(REFRESH_MS, self.refresh)

    def run(self) -> None:
        self.root.mainloop()


def run_with_ui(config: Config, app: Any, log_level: str = "info") -> int:
    """Serve the app in a background thread and show the window in the main one."""
    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(app, host=config.host, port=config.port, log_level=log_level)
    )
    thread = threading.Thread(target=server.run, name="bridge-server", daemon=True)
    thread.start()

    deadline = time.monotonic() + 15.0
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)
    if not server.started:
        logger.error("Bridge could not start on port %s (already in use?)", config.port)
        server.should_exit = True
        thread.join(timeout=3)
        return 1

    try:
        window = BridgeWindow(config, app, server)
    except Exception:  # noqa: BLE001 - no display must not stop the bridge
        logger.exception("Could not open the bridge window - running headless")
        try:
            while thread.is_alive():
                thread.join(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.should_exit = True
            thread.join(timeout=8)
        return 0

    try:
        window.run()
    finally:
        server.should_exit = True
        thread.join(timeout=8)
    return 0


def ui_supported() -> bool:
    """The window uses Tkinter and is built for the PC that runs the bridge."""
    if sys.platform != "win32":
        return False
    try:
        import tkinter  # noqa: F401
    except Exception:  # noqa: BLE001 - Tk is optional on stripped Python builds
        logger.debug("Tkinter not available", exc_info=True)
        return False
    return True
