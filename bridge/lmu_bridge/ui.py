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
from .coaching import coach, engineer_advice
from .config import Config
from .forecast import forecast_stint
from .progress import progress_history
from .report import build_report, compare_stints, same_track_and_car
from .setups import SetupFilters, SetupInput, auto_link, compare_setups
from .setupio import import_setup_text
from .weather import plan_weather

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


def usable_laps(session: Any) -> list[Any]:
    """Laps that count for a stint: no outlap, real lap time."""
    if session is None:
        return []
    return [lap for lap in session.laps if not lap.out_lap and lap.lap_time_ms > 0]


# Characters in the session menus; labels are trimmed to this width.
SESSION_MENU_WIDTH = 42
SETUP_MENU_WIDTH = 38

STINT_HINT = "Session B zeigt nur Sessions mit gleicher Strecke und gleichem Fahrzeug."
STINT_HINT_NO_LAPS = "Session {side} hat keine Runden – wähle eine andere Session."
STINT_HINT_NO_B = "Keine andere passende Session B – nur Session A passt."


def session_label(session: Any, width: int = SESSION_MENU_WIDTH) -> str:
    """Menu label of a session; the track is trimmed so the note stays visible."""
    started = f"{session.started_at.astimezone():%d.%m. %H:%M}"
    note = "" if usable_laps(session) else " · 0 Rd"
    track = session.track or "Strecke?"
    room = width - len(started) - len(note) - 3
    return f"{started} · {track[:room]}{note}"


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
        self.setup_window: SetupWindow | None = None
        self.workshop_window: WorkshopWindow | None = None
        self._usage: dict[str, Any] = {}
        self._usage_at = 0.0

        root = tk.Tk()
        self.root = root
        root.title(f"LMU Laptimer Bridge {__version__}")
        root.configure(bg=BG)
        root.geometry("900x680")
        root.minsize(860, 640)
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
        footer.pack(side="bottom", fill="x", padx=18, pady=(6, 14))
        upper = tk.Frame(footer, bg=BG)
        lower = tk.Frame(footer, bg=BG)
        # side="bottom" stacks upwards: pack the secondary row first so the
        # primary actions stay on top.
        lower.pack(side="bottom", fill="x")
        upper.pack(side="bottom", fill="x", pady=(0, 8))
        self._button(upper, "Pairing-Seite", self.open_pairing, primary=True)
        self._button(upper, "Engineer-Ansicht", self.open_engineer)
        self.token_button = self._button(upper, "Token kopieren", self.copy_token)
        self._button(upper, "Setups", self.open_setups)
        self._button(upper, "Werkstatt", self.open_workshop, primary=False)
        self._button(lower, "Datenordner", self.open_data)
        self.voice_button = self._button(lower, "Sprache: –", self.toggle_voice)
        self._button(lower, "Beenden", self.close, danger=True)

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

        self.advice_label = self._label(root, "", 9, DIM)
        self.advice_label.pack(fill="x", padx=18, pady=(6, 0))
        self.storage_label = self._label(root, "Speicher wird gelesen …", 9, DIM)
        self.storage_label.pack(fill="x", padx=18, pady=(2, 0))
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

    def open_workshop(self) -> None:
        if self.workshop_window is not None:
            try:
                self.workshop_window.top.deiconify()
                self.workshop_window.top.lift()
                self.workshop_window.refresh()
                return
            except Exception:  # noqa: BLE001 - window was closed behind our back
                self.workshop_window = None
        self.workshop_window = WorkshopWindow(self)

    def open_setups(self) -> None:
        if self.setup_window is not None:
            try:
                self.setup_window.top.deiconify()
                self.setup_window.top.lift()
                self.setup_window.refresh()
                return
            except Exception:  # noqa: BLE001 - window was closed behind our back
                self.setup_window = None
        self.setup_window = SetupWindow(self)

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
        for window in (self.setup_window, self.workshop_window):
            if window is not None:
                try:
                    window.top.destroy()
                except Exception:  # noqa: BLE001
                    pass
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

        try:
            sessions = store.list_sessions() if store is not None else []
            hints = engineer_advice(
                live,
                sessions[0].laps if sessions else [],
                fuel_per_lap=per_lap if per_lap > 0 else None,
            )
        except Exception:  # noqa: BLE001 - advice must never stop the cockpit
            logger.debug("Could not build engineer advice", exc_info=True)
            hints = []
        if hints:
            severity = hints[0].severity
            self.advice_label.config(
                text=f"FUNK · {hints[0].message}",
                fg=BAD if severity == "critical" else (WARN if severity == "warn" else CYAN),
            )
        elif live.connected:
            self.advice_label.config(text="FUNK · keine Hinweise", fg=DIM)
        else:
            self.advice_label.config(text="", fg=DIM)

        self.root.after(REFRESH_MS, self.refresh)

    def run(self) -> None:
        self.root.mainloop()


class SetupWindow:
    """Setup archive, stint assignment and A/B comparison."""

    def __init__(self, parent: BridgeWindow) -> None:
        self.tk = parent.tk
        self.parent = parent
        self.state = parent.app.state
        self.archive = self.state.setups
        self.store = self.state.store

        self._setup_rows: list[Any] = []
        self._setup_choices: dict[str, Any] = {}
        self._session_choices: dict[str, Any] = {}
        self._session_picked = False
        self._stints: list[int] = []

        top = self.tk.Toplevel(parent.root)
        self.top = top
        top.title("Setup-Vergleich")
        top.configure(bg=BG)
        top.geometry("1000x700")
        top.minsize(920, 620)
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.bind("<Escape>", lambda _event: self.close())
        self._build()
        self.refresh()
        top.lift()

    # -- widgets -----------------------------------------------------------
    def _label(
        self,
        parent: Any,
        text: str,
        size: int = 10,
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
            font=(FONT, 9, "bold" if primary else "normal"),
            bg=LIME if primary else PANEL,
            fg=BG if primary else (BAD if danger else TEXT),
            activebackground=LINE,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            highlightthickness=0,
        )
        button.pack(side="left", padx=(0, 6))
        return button

    def _menu(
        self,
        parent: Any,
        var: Any,
        width: int = 26,
        command: Any = None,
    ) -> Any:
        menu = self.tk.OptionMenu(parent, var, "", command=command)
        menu.configure(
            bg=PANEL,
            fg=TEXT,
            activebackground=LINE,
            activeforeground=TEXT,
            font=(FONT, 9),
            relief="flat",
            bd=0,
            highlightthickness=0,
            width=width,
            anchor="w",
            cursor="hand2",
        )
        menu["menu"].configure(
            bg=PANEL,
            fg=TEXT,
            activebackground=LINE,
            activeforeground=LIME,
            font=(FONT, 9),
        )
        menu.pack(side="left", padx=(0, 8))
        return menu

    def _fill_menu(self, menu: Any, var: Any, labels: list[str], empty: str = "keine Setups") -> None:
        sub = menu["menu"]
        sub.delete(0, "end")
        for label in labels:
            sub.add_command(label=label, command=lambda value=label: var.set(value))
        if labels:
            if var.get() not in labels:
                var.set(labels[0])
        else:
            var.set(empty)

    def _selected(self, var: Any) -> Any:
        return self._setup_choices.get(var.get())

    # -- layout ------------------------------------------------------------
    def _build(self) -> None:
        tk = self.tk
        top = self.top

        header = tk.Frame(top, bg=BG)
        header.pack(fill="x", padx=18, pady=(14, 6))
        self._label(header, "SETUP-VERGLEICH", 14, LIME, "bold").pack(side="left")
        self._label(header, "Werte, beste Runde oder ganzer Stint", 10, DIM).pack(side="right")

        body = tk.Frame(top, bg=BG)
        body.pack(fill="x", padx=18, pady=(0, 8))

        left = tk.Frame(body, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        left.pack(side="left", fill="both", expand=True, padx=(0, 7))
        self._label(left, "SETUPS", 9, DIM, bg=PANEL).pack(anchor="w", padx=12, pady=(10, 4))
        setup_box = tk.Frame(left, bg=PANEL)
        setup_box.pack(fill="both", expand=True, padx=12)
        self.setup_list = tk.Listbox(
            setup_box,
            height=6,
            bg=BG,
            fg=TEXT,
            font=(FONT, 10),
            selectbackground=LINE,
            selectforeground=LIME,
            relief="flat",
            bd=0,
            highlightthickness=0,
            exportselection=False,
        )
        setup_scroll = tk.Scrollbar(setup_box, command=self.setup_list.yview)
        self.setup_list.configure(yscrollcommand=setup_scroll.set)
        setup_scroll.pack(side="right", fill="y")
        self.setup_list.pack(side="left", fill="both", expand=True)
        setup_buttons = tk.Frame(left, bg=PANEL)
        setup_buttons.pack(fill="x", padx=12, pady=8)
        self._button(setup_buttons, "Neu …", self._new_setup, primary=True)
        self._button(setup_buttons, "Bearbeiten …", self._edit_setup)
        self._button(setup_buttons, "Importieren …", self._import_setup)
        self._button(setup_buttons, "Auto-Zuordnung", self._auto_link)
        self._button(setup_buttons, "Löschen", self._delete_setup, danger=True)

        right = tk.Frame(body, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        right.pack(side="left", fill="both", expand=True, padx=(7, 0))
        self._label(right, "STINT ZUORDNEN", 9, DIM, bg=PANEL).pack(anchor="w", padx=12, pady=(10, 4))
        session_row = tk.Frame(right, bg=PANEL)
        session_row.pack(fill="x", padx=12)
        self.session_var = tk.StringVar(value="")
        # The menu items only set the variable, so the stint list needs its own
        # trigger. Without it the list keeps the previous session's stints.
        self.session_var.trace_add("write", lambda *_args: self._reload_stints())
        self.session_option = self._menu(
            session_row,
            self.session_var,
            width=SETUP_MENU_WIDTH,
            command=lambda _value: self._reload_stints(),
        )
        stint_row = tk.Frame(right, bg=PANEL)
        stint_row.pack(fill="both", expand=True, padx=12, pady=(4, 0))
        self.stint_list = tk.Listbox(
            stint_row,
            height=5,
            bg=BG,
            fg=TEXT,
            font=(FONT, 9),
            selectbackground=LINE,
            selectforeground=LIME,
            relief="flat",
            bd=0,
            highlightthickness=0,
            exportselection=False,
        )
        stint_scroll = tk.Scrollbar(stint_row, command=self.stint_list.yview)
        self.stint_list.configure(yscrollcommand=stint_scroll.set)
        stint_scroll.pack(side="right", fill="y")
        self.stint_list.pack(side="left", fill="both", expand=True)
        link_row = tk.Frame(right, bg=PANEL)
        link_row.pack(fill="x", padx=12, pady=8)
        self.link_setup_var = tk.StringVar(value="")
        self.link_option = self._menu(link_row, self.link_setup_var, width=30)
        self._button(link_row, "Zuordnen", self._assign)
        self._button(link_row, "Lösen", self._unlink)
        self._label(
            right,
            "Session wählen, Stint markieren, Setup zuordnen.",
            9,
            DIM,
            bg=PANEL,
        ).pack(anchor="w", padx=12, pady=(0, 8))

        compare = tk.Frame(top, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        compare.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        compare_head = tk.Frame(compare, bg=PANEL)
        compare_head.pack(fill="x", padx=12, pady=(10, 2))
        self._label(compare_head, "VERGLEICH", 9, DIM, bg=PANEL).pack(side="left")
        self._label(
            compare_head,
            "B − A: negativ heißt, B ist schneller.",
            9,
            DIM,
            bg=PANEL,
        ).pack(side="right")
        controls = tk.Frame(compare, bg=PANEL)
        controls.pack(fill="x", padx=12, pady=(2, 4))
        self._label(controls, "A", 9, DIM, bg=PANEL).pack(side="left", padx=(0, 4))
        self.left_var = tk.StringVar(value="")
        self.left_option = self._menu(controls, self.left_var, width=28)
        self._label(controls, "B", 9, DIM, bg=PANEL).pack(side="left", padx=(0, 4))
        self.right_var = tk.StringVar(value="")
        self.right_option = self._menu(controls, self.right_var, width=28)
        self.mode_var = tk.StringVar(value="stint")
        for value, text in (("lap", "Beste Runde"), ("stint", "Ganzer Stint")):
            radio = tk.Radiobutton(
                controls,
                text=text,
                value=value,
                variable=self.mode_var,
                bg=PANEL,
                fg=TEXT,
                selectcolor=BG,
                activebackground=PANEL,
                activeforeground=TEXT,
                font=(FONT, 9),
                highlightthickness=0,
                bd=0,
            )
            radio.pack(side="left", padx=(0, 8))
        self._button(controls, "Vergleichen", self._compare, primary=True)

        filters = tk.Frame(compare, bg=PANEL)
        filters.pack(fill="x", padx=12, pady=(0, 4))
        self._label(filters, "Fair filtern:", 9, DIM, bg=PANEL).pack(side="left", padx=(0, 6))
        self.filter_car = tk.StringVar(value="")
        self.filter_track = tk.StringVar(value="")
        self.filter_laps = tk.StringVar(value="0")
        self.filter_conditions = tk.StringVar(value="alle")
        for variable, width, hint in (
            (self.filter_car, 16, "Fahrzeug"),
            (self.filter_track, 20, "Strecke"),
            (self.filter_laps, 5, "min. Runden"),
        ):
            entry = tk.Entry(
                filters,
                textvariable=variable,
                width=width,
                bg=BG,
                fg=TEXT,
                insertbackground=TEXT,
                font=(FONT, 9),
                relief="flat",
                highlightbackground=LINE,
                highlightthickness=1,
            )
            entry.pack(side="left", padx=(0, 6))
            self._label(filters, hint, 8, DIM, bg=PANEL).pack(side="left", padx=(0, 10))
        conditions = tk.OptionMenu(
            filters, self.filter_conditions, "alle", "trocken", "nass"
        )
        conditions.configure(
            bg=PANEL,
            fg=TEXT,
            activebackground=LINE,
            activeforeground=TEXT,
            font=(FONT, 9),
            relief="flat",
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        conditions["menu"].configure(bg=PANEL, fg=TEXT, activebackground=LINE)
        conditions.pack(side="left")

        result_box = tk.Frame(compare, bg=PANEL)
        result_box.pack(fill="both", expand=True, padx=12, pady=(2, 12))
        self.result = tk.Text(
            result_box,
            bg=BG,
            fg=TEXT,
            font=(FONT, 9),
            relief="flat",
            bd=0,
            padx=12,
            pady=10,
            wrap="none",
            state="disabled",
            highlightthickness=0,
        )
        result_scroll = tk.Scrollbar(result_box, command=self.result.yview)
        self.result.configure(yscrollcommand=result_scroll.set)
        result_scroll.pack(side="right", fill="y")
        self.result.pack(side="left", fill="both", expand=True)
        self.result.tag_configure("head", foreground=LIME, font=(FONT, 10, "bold"))
        self.result.tag_configure("dim", foreground=DIM)
        self.result.tag_configure("warn", foreground=WARN)

    # -- data --------------------------------------------------------------
    def refresh(self) -> None:
        self._load_setups()
        self._load_sessions()

    def _load_setups(self) -> None:
        rows = self.archive.list_setups()
        self._setup_rows = rows
        display: dict[str, Any] = {}
        for setup in rows:
            base = f"{setup.name} · {setup.car}" if setup.car else setup.name
            label = base
            counter = 2
            while label in display:
                label = f"{base} ({counter})"
                counter += 1
            display[label] = setup
        self._setup_choices = display
        labels = list(display)
        self.setup_list.delete(0, "end")
        for label in labels:
            self.setup_list.insert("end", label)
        self._fill_menu(self.left_option, self.left_var, labels)
        self._fill_menu(self.right_option, self.right_var, labels)
        self._fill_menu(self.link_option, self.link_setup_var, labels)
        if len(labels) > 1 and self.right_var.get() == self.left_var.get():
            self.right_var.set(labels[1])

    def _load_sessions(self) -> None:
        sessions = self.store.list_sessions()[:15]
        mapping: dict[str, Any] = {}
        for session in sessions:
            base = session_label(session, SETUP_MENU_WIDTH)
            label = base
            counter = 2
            while label in mapping:
                label = f"{base} ({counter})"
                counter += 1
            mapping[label] = session
        self._session_choices = mapping
        labels = list(mapping)
        self._fill_menu(self.session_option, self.session_var, labels, empty="keine Sessions")
        # An empty session would leave the stint list blank, so pick one with laps.
        # This happens once on open; a later choice of the user is kept.
        if labels and not self._session_picked:
            self._session_picked = True
            if not usable_laps(mapping.get(self.session_var.get())):
                with_laps = [label for label in labels if usable_laps(mapping[label])]
                if with_laps:
                    self.session_var.set(with_laps[0])
        self._reload_stints()

    def _reload_stints(self) -> None:
        session = self._session_choices.get(self.session_var.get())
        self.stint_list.delete(0, "end")
        self._stints = []
        if session is None:
            return
        for stint in sorted({lap.stint_number for lap in session.laps}):
            laps = [lap for lap in session.laps if lap.stint_number == stint]
            usable = [
                lap for lap in laps if lap.valid and not lap.out_lap and lap.lap_time_ms > 0
            ]
            best = (
                format_time(min(lap.lap_time_ms for lap in usable) / 1000.0)
                if usable
                else "–"
            )
            setup_id = self.archive.link_for(session.id, stint)
            setup = self.archive.get_setup(setup_id) if setup_id else None
            name = setup.name if setup else "–"
            self.stint_list.insert(
                "end",
                f"Stint {stint} · {len(usable)} Runden · Best {best} · {name}",
            )
            self._stints.append(stint)

    # -- actions -----------------------------------------------------------
    def _current_session(self) -> Any:
        return self._session_choices.get(self.session_var.get())

    def _new_setup(self) -> None:
        SetupEditor(self)

    def _edit_setup(self) -> None:
        selection = self.setup_list.curselection()
        if not selection or selection[0] >= len(self._setup_rows):
            return
        SetupEditor(self, self._setup_rows[selection[0]])

    def _import_setup(self) -> None:
        from tkinter import filedialog, messagebox

        path = filedialog.askopenfilename(
            parent=self.top,
            title="Setup importieren",
            filetypes=(
                ("Setups", "*.svm *.json *.txt *.ini"),
                ("Alle Dateien", "*.*"),
            ),
        )
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = Path(path).read_text(encoding="latin-1")
        except OSError as exc:
            messagebox.showerror("Import", f"Datei nicht lesbar: {exc}", parent=self.top)
            return
        setup_input = import_setup_text(text, filename=Path(path).name)
        setup = self.archive.save(setup_input)
        if setup is None:
            messagebox.showerror("Import", "Setup konnte nicht gespeichert werden.", parent=self.top)
            return
        self.refresh()
        messagebox.showinfo(
            "Import",
            f"„{setup.name}“ mit {len(setup.values)} Werten importiert.",
            parent=self.top,
        )

    def _auto_link(self) -> None:
        from tkinter import messagebox

        result = auto_link(self.archive, self.store.list_sessions())
        self.refresh()
        text = f"{len(result.linked)} Stint(s) zugeordnet."
        if result.skipped:
            text += f"\n{len(result.skipped)} ohne passendes Setup."
        messagebox.showinfo("Auto-Zuordnung", text, parent=self.top)

    def _delete_setup(self) -> None:
        selection = self.setup_list.curselection()
        if not selection or selection[0] >= len(self._setup_rows):
            return
        setup = self._setup_rows[selection[0]]
        from tkinter import messagebox

        if not messagebox.askyesno(
            "Setup löschen",
            f"Setup „{setup.name}“ und alle Stint-Zuordnungen löschen?",
            parent=self.top,
        ):
            return
        self.archive.delete(setup.id)
        self.refresh()

    def _assign(self) -> None:
        session = self._current_session()
        selection = self.stint_list.curselection()
        setup = self._selected(self.link_setup_var)
        if session is None or not selection or setup is None:
            return
        index = selection[0]
        self.archive.link(setup.id, session.id, self._stints[index])
        self._reload_stints()
        self.stint_list.selection_set(index)

    def _unlink(self) -> None:
        session = self._current_session()
        selection = self.stint_list.curselection()
        if session is None or not selection:
            return
        index = selection[0]
        self.archive.unlink(session.id, self._stints[index])
        self._reload_stints()
        self.stint_list.selection_set(index)

    def _compare(self) -> None:
        left = self._selected(self.left_var)
        right = self._selected(self.right_var)
        if left is None or right is None:
            self._show([("Noch keine Setups angelegt. Lege links ein Setup an.\n", "warn")])
            return
        if left.id == right.id:
            self._show([("Bitte zwei verschiedene Setups wählen.\n", "warn")])
            return
        try:
            min_laps = int(self.filter_laps.get().strip() or 0)
        except ValueError:
            min_laps = 0
        filters = SetupFilters(
            car=self.filter_car.get().strip(),
            track=self.filter_track.get().strip(),
            conditions={"trocken": "dry", "nass": "wet"}.get(
                self.filter_conditions.get(), ""
            ),
            min_laps=max(0, min_laps),
        )
        if not (filters.car or filters.track or filters.conditions or filters.min_laps):
            filters = None
        comparison = compare_setups(
            left,
            right,
            self.store.list_sessions(),
            self.archive.links(),
            mode=self.mode_var.get(),
            sample_loader=self.store.get_samples,
            filters=filters,
        )
        self._render(comparison)

    # -- output ------------------------------------------------------------
    def _show(self, parts: list[tuple[str, str | None]]) -> None:
        self.result.configure(state="normal")
        self.result.delete("1.0", "end")
        for text, tag in parts:
            self.result.insert("end", text, tag if tag else ())
        self.result.configure(state="disabled")

    @staticmethod
    def _fmt_ms(value: float | None) -> str:
        return format_time(value / 1000.0) if value else "–"

    @staticmethod
    def _fmt(value: float | None, digits: int = 2, suffix: str = "") -> str:
        return f"{value:.{digits}f}{suffix}" if value is not None else "–"

    @staticmethod
    def _signed(value: float | None, digits: int = 3, scale: float = 1.0, suffix: str = "") -> str:
        if value is None:
            return "–"
        return f"{value / scale:+.{digits}f}{suffix}"

    @staticmethod
    def _row(label: str, a: str, b: str, delta: str = "") -> str:
        return f"  {label:<18}{a:>16}{b:>16}{delta:>10}\n"

    def _wear_cell(self, outcome: Any, wheel: str) -> str:
        wear = outcome.tyre_wear.get(wheel)
        if wear is None or wear.start_pct is None or wear.end_pct is None:
            return "–"
        return f"{wear.start_pct:.1f}→{wear.end_pct:.1f} %"

    def _render(self, comparison: Any) -> None:
        p = comparison.parameters
        left = comparison.left
        right = comparison.right
        parts: list[tuple[str, str | None]] = [
            (f"A  {left.setup.name}\nB  {right.setup.name}\n", "head"),
            (
                f"{left.setup.car or 'Fahrzeug –'} · {left.setup.track or 'Strecke –'}"
                f"{('  |  ' + right.setup.car) if right.setup.car and right.setup.car != left.setup.car else ''}\n",
                "dim",
            ),
            (
                f"\n{p.total_keys} Werte · {len(p.changed)} geändert · "
                f"{len(p.only_left)} nur in A · {len(p.only_right)} nur in B · "
                f"{p.same_count} gleich\n",
                None,
            ),
        ]
        fair = comparison.fairness
        parts.append(("\nFAIRNESS\n", "head"))
        parts.append(
            (
                f"  Konfidenz {fair.confidence} · vergleichbar: "
                f"{'ja' if fair.comparable else 'nein'} · "
                f"{fair.left_laps} gegen {fair.right_laps} Runden\n",
                None if fair.comparable else "warn",
            )
        )
        for reason in fair.reasons:
            parts.append((f"  · {reason}\n", "warn"))
        for warning in fair.warnings:
            parts.append((f"  ! {warning}\n", "warn"))
        for note in fair.notes:
            parts.append((f"  · {note}\n", "dim"))

        if p.changed:
            parts.append(("\nPARAMETER (A → B)\n", "head"))
            for diff in p.changed:
                delta = f"{diff.delta:+g}" if diff.delta is not None else ""
                parts.append(
                    (
                        f"  {diff.key[:26]:<26}{diff.left[:16]:>18} → {diff.right[:16]:<18}{delta:>8}\n",
                        None,
                    )
                )
        if p.only_left:
            parts.append((f"\nNur in A: {', '.join(p.only_left)}\n", "dim"))
        if p.only_right:
            parts.append((f"\nNur in B: {', '.join(p.only_right)}\n", "dim"))

        title = "BESTE RUNDE" if comparison.mode == "lap" else "GANZER STINT"
        parts.append((f"\n{title}\n", "head"))
        parts.append((f"  {'':<18}{'A':>16}{'B':>16}{'B−A':>10}\n", "dim"))
        d = comparison.delta
        if comparison.mode == "lap":
            lap_a = left.lap
            lap_b = right.lap
            parts.append(
                (
                    self._row(
                        "Rundenzeit",
                        self._fmt_ms(left.best_lap_ms),
                        self._fmt_ms(right.best_lap_ms),
                        self._signed(d.get("best_lap_ms"), 3, 1000.0),
                    ),
                    None,
                )
            )
            for index, field in enumerate(("sector1_ms", "sector2_ms", "sector3_ms"), start=1):
                a = getattr(lap_a, field) if lap_a else None
                b = getattr(lap_b, field) if lap_b else None
                delta = (b - a) / 1000.0 if a and b else None
                parts.append(
                    (
                        self._row(
                            f"Sektor {index}",
                            self._fmt_ms(a),
                            self._fmt_ms(b),
                            self._signed(delta, 3),
                        ),
                        None,
                    )
                )
            parts.append(
                (
                    self._row(
                        "Topspeed",
                        self._fmt(left.top_speed_kmh, 1, " km/h"),
                        self._fmt(right.top_speed_kmh, 1, " km/h"),
                        self._signed(d.get("top_speed_kmh"), 1, 1.0, " km/h"),
                    ),
                    None,
                )
            )
            parts.append(
                (
                    self._row(
                        "Tank",
                        self._fmt(lap_a.fuel_used_l if lap_a else None, 3, " L"),
                        self._fmt(lap_b.fuel_used_l if lap_b else None, 3, " L"),
                        self._signed(d.get("fuel_per_lap_l"), 3, 1.0, " L"),
                    ),
                    None,
                )
            )
            parts.append(
                (
                    self._row(
                        "VE",
                        self._fmt(lap_a.ve_used if lap_a else None, 4),
                        self._fmt(lap_b.ve_used if lap_b else None, 4),
                        self._signed(d.get("ve_per_lap"), 4),
                    ),
                    None,
                )
            )
            for wheel in ("VL", "VR", "HL", "HR"):
                parts.append(
                    (
                        self._row(
                            f"Reifen {wheel}",
                            self._wear_cell(left, wheel),
                            self._wear_cell(right, wheel),
                            self._signed(d.get(f"wear_{wheel}"), 2, 1.0, " %"),
                        ),
                        None,
                    )
                )
        else:
            rows = (
                ("Stints", f"{left.stint_count}", f"{right.stint_count}", ""),
                ("Runden (gültig)", f"{left.lap_count}", f"{right.lap_count}", ""),
                (
                    "Beste Runde",
                    self._fmt_ms(left.best_lap_ms),
                    self._fmt_ms(right.best_lap_ms),
                    self._signed(d.get("best_lap_ms"), 3, 1000.0),
                ),
                (
                    "Schnitt",
                    self._fmt_ms(left.avg_lap_ms),
                    self._fmt_ms(right.avg_lap_ms),
                    self._signed(d.get("avg_lap_ms"), 3, 1000.0),
                ),
                (
                    "Streuung",
                    self._fmt(left.stddev_ms, 1, " ms"),
                    self._fmt(right.stddev_ms, 1, " ms"),
                    self._signed(d.get("stddev_ms"), 1, 1.0, " ms"),
                ),
                (
                    "Topspeed",
                    self._fmt(left.top_speed_kmh, 1, " km/h"),
                    self._fmt(right.top_speed_kmh, 1, " km/h"),
                    self._signed(d.get("top_speed_kmh"), 1, 1.0, " km/h"),
                ),
                (
                    "Tank / Runde",
                    self._fmt(left.fuel_per_lap_l, 3, " L"),
                    self._fmt(right.fuel_per_lap_l, 3, " L"),
                    self._signed(d.get("fuel_per_lap_l"), 3, 1.0, " L"),
                ),
                (
                    "VE / Runde",
                    self._fmt(left.ve_per_lap, 4),
                    self._fmt(right.ve_per_lap, 4),
                    self._signed(d.get("ve_per_lap"), 4),
                ),
                (
                    "Reifen VL",
                    self._wear_cell(left, "VL"),
                    self._wear_cell(right, "VL"),
                    self._signed(d.get("wear_VL"), 2, 1.0, " %"),
                ),
                (
                    "Reifen VR",
                    self._wear_cell(left, "VR"),
                    self._wear_cell(right, "VR"),
                    self._signed(d.get("wear_VR"), 2, 1.0, " %"),
                ),
                (
                    "Reifen HL",
                    self._wear_cell(left, "HL"),
                    self._wear_cell(right, "HL"),
                    self._signed(d.get("wear_HL"), 2, 1.0, " %"),
                ),
                (
                    "Reifen HR",
                    self._wear_cell(left, "HR"),
                    self._wear_cell(right, "HR"),
                    self._signed(d.get("wear_HR"), 2, 1.0, " %"),
                ),
            )
            for label, a, b, delta in rows:
                parts.append((self._row(label, a, b, delta), None))

        if comparison.mode == "lap":
            lap = left.lap
            if lap is not None:
                parts.append(
                    (f"\n  Runde {lap.lap_number} · Stint {lap.stint_number} · {lap.track}\n", "dim")
                )
            elif left.lap_count == 0 or right.lap_count == 0:
                parts.append(
                    (
                        "\n  Noch keine Runden verknüpft. Wähle oben eine Session und ordne Stints zu.\n",
                        "warn",
                    )
                )
        if comparison.mode == "stint" and left.lap_count == 0 and right.lap_count == 0:
            parts.append(
                (
                    "\n  Noch keine Runden verknüpft. Wähle oben eine Session und ordne Stints zu.\n",
                    "warn",
                )
            )
        for side in (left, right):
            for warning in side.warnings:
                parts.append((f"\n  {side.setup.name}: {warning}", "warn"))
        self._show(parts)

    def close(self) -> None:
        self.parent.setup_window = None
        self.top.destroy()


class WorkshopWindow:
    """Analysis workbench: report, forecast, corner coaching, weather, progress."""

    def __init__(self, parent: BridgeWindow) -> None:
        from tkinter import ttk

        self.tk = parent.tk
        self.parent = parent
        self.state = parent.app.state
        self.store = self.state.store
        self.archive = self.state.setups
        self._sessions: dict[str, Any] = {}
        self._menus: list[tuple[Any, Any]] = []
        self._lap_choices: dict[str, Any] = {}
        self._stint_picked = False

        tk = self.tk
        top = tk.Toplevel(parent.root)
        self.top = top
        top.title("Werkstatt · Analyse")
        top.configure(bg=BG)
        top.geometry("1040x700")
        top.minsize(940, 620)
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.bind("<Escape>", lambda _event: self.close())

        header = tk.Frame(top, bg=BG)
        header.pack(fill="x", padx=18, pady=(14, 6))
        self._label(header, "WERKSTATT", 14, LIME, "bold").pack(side="left")
        self._label(
            header,
            "Bericht · Prognose · Kurven · Wetter · Fortschritt – alles lokal",
            9,
            DIM,
        ).pack(side="right")

        self.notebook = ttk.Notebook(top)
        self.notebook.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        style = ttk.Style(top)
        style.theme_use("clam")
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL, foreground=TEXT, padding=(14, 6))
        style.map(
            "TNotebook.Tab",
            background=[("selected", LINE)],
            foreground=[("selected", LIME)],
        )

        self._build_report()
        self._build_stint_compare()
        self._build_forecast()
        self._build_coaching()
        self._build_weather()
        self._build_progress()
        self.refresh()
        if self._sessions:
            self._show_report()
        top.lift()

    # -- widgets -----------------------------------------------------------
    def _label(
        self,
        parent: Any,
        text: str,
        size: int = 10,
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

    def _button(self, parent: Any, text: str, command: Any, primary: bool = False) -> Any:
        button = self.tk.Button(
            parent,
            text=text,
            command=command,
            font=(FONT, 9, "bold" if primary else "normal"),
            bg=LIME if primary else PANEL,
            fg=BG if primary else TEXT,
            activebackground=LINE,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            highlightthickness=0,
        )
        button.pack(side="left", padx=(0, 6))
        return button

    def _entry(self, parent: Any, variable: Any, width: int = 12) -> Any:
        entry = self.tk.Entry(
            parent,
            textvariable=variable,
            width=width,
            bg=BG,
            fg=TEXT,
            insertbackground=TEXT,
            font=(FONT, 10),
            relief="flat",
            highlightbackground=LINE,
            highlightthickness=1,
        )
        entry.pack(side="left", padx=(0, 8))
        return entry

    def _tab(self, title: str) -> Any:
        frame = self.tk.Frame(self.notebook, bg=BG)
        self.notebook.add(frame, text=title)
        return frame

    def _output(self, parent: Any) -> Any:
        box = self.tk.Frame(parent, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        box.pack(fill="both", expand=True, padx=12, pady=(2, 12))
        text = self.tk.Text(
            box,
            bg=BG,
            fg=TEXT,
            font=(FONT, 9),
            relief="flat",
            bd=0,
            padx=12,
            pady=10,
            wrap="word",
            state="disabled",
            highlightthickness=0,
        )
        scroll = self.tk.Scrollbar(box, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.tag_configure("head", foreground=LIME, font=(FONT, 10, "bold"))
        text.tag_configure("dim", foreground=DIM)
        text.tag_configure("warn", foreground=WARN)
        return text

    def _write(self, widget: Any, parts: list[tuple[str, str | None]]) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        for text, tag in parts:
            widget.insert("end", text, tag if tag else ())
        widget.configure(state="disabled")

    def _session_menu(
        self,
        parent: Any,
        variable: Any,
        on_change: Any = None,
        shared: bool = True,
    ) -> Any:
        menu = self.tk.OptionMenu(parent, variable, "")
        menu.configure(
            bg=PANEL,
            fg=TEXT,
            activebackground=LINE,
            activeforeground=TEXT,
            font=(FONT, 9),
            relief="flat",
            bd=0,
            highlightthickness=0,
            width=SESSION_MENU_WIDTH,
            anchor="w",
            cursor="hand2",
        )
        menu["menu"].configure(
            bg=PANEL,
            fg=TEXT,
            activebackground=LINE,
            activeforeground=LIME,
            font=(FONT, 9),
        )
        menu.pack(side="left", padx=(0, 8))
        if shared:
            self._menus.append((variable, menu))
        if on_change is not None:
            variable.trace_add("write", lambda *_args: on_change())
        return menu

    def _controls(self, tab: Any) -> Any:
        row = self.tk.Frame(tab, bg=BG)
        row.pack(fill="x", padx=12, pady=(10, 6))
        return row

    # -- tabs --------------------------------------------------------------
    def _build_report(self) -> None:
        tab = self._tab("Bericht")
        row = self._controls(tab)
        self.report_var = self.tk.StringVar(value="")
        self._session_menu(row, self.report_var)
        self._button(row, "Anzeigen", self._show_report, primary=True)
        self._button(row, "Markdown speichern", self._save_report)
        self._button(row, "Berichtsordner", self._open_reports)
        self.report_text = self._output(tab)

    def _build_stint_compare(self) -> None:
        tab = self._tab("Stint-Vergleich")
        self._stint_loading = False
        row = self._controls(tab)
        self._label(row, "Session A", 9, DIM).pack(side="left", padx=(0, 4))
        self.stint_session = self.tk.StringVar(value="")
        self._session_menu(row, self.stint_session, on_change=self._reload_stints)
        self._label(row, "Stint A", 9, DIM).pack(side="left", padx=(4, 4))
        self.stint_left = self.tk.StringVar(value="")
        self.stint_left_menu = self.tk.OptionMenu(row, self.stint_left, "")
        self._style_menu(self.stint_left_menu)
        row = self._controls(tab)
        self._label(row, "Session B", 9, DIM).pack(side="left", padx=(0, 4))
        self.stint_session_b = self.tk.StringVar(value="")
        self.stint_session_b_menu = self._session_menu(
            row,
            self.stint_session_b,
            on_change=self._reload_stints,
            shared=False,
        )
        self._label(row, "Stint B", 9, DIM).pack(side="left", padx=(4, 4))
        self.stint_right = self.tk.StringVar(value="")
        self.stint_right_menu = self.tk.OptionMenu(row, self.stint_right, "")
        self._style_menu(self.stint_right_menu)
        self._button(row, "Vergleichen", self._show_stint_compare, primary=True)
        self.stint_hint = self._label(tab, STINT_HINT, 9, DIM)
        self.stint_hint.pack(fill="x", padx=12, pady=(0, 4))
        self.stint_text = self._output(tab)
        self._stint_a_options: dict[str, int] = {}
        self._stint_b_options: dict[str, int] = {}

    def _build_forecast(self) -> None:
        tab = self._tab("Stint-Prognose")
        row = self._controls(tab)
        self.forecast_var = self.tk.StringVar(value="")
        self._session_menu(row, self.forecast_var)
        self._label(row, "Zielrunden", 9, DIM).pack(side="left", padx=(4, 4))
        self.target_var = self.tk.StringVar(value="20")
        self._entry(row, self.target_var, width=6)
        self._label(row, "Tank (leer = letzter Stand)", 9, DIM).pack(side="left", padx=(4, 4))
        self.fuel_var = self.tk.StringVar(value="")
        self._entry(row, self.fuel_var, width=7)
        self._button(row, "Prognose", self._show_forecast, primary=True)
        self.forecast_text = self._output(tab)

    def _build_coaching(self) -> None:
        tab = self._tab("Kurven-Coaching")
        row = self._controls(tab)
        self.coach_session = self.tk.StringVar(value="")
        self._session_menu(row, self.coach_session, on_change=self._reload_laps)
        self._label(row, "Runde", 9, DIM).pack(side="left", padx=(4, 4))
        self.coach_target = self.tk.StringVar(value="")
        self.coach_target_menu = self.tk.OptionMenu(row, self.coach_target, "")
        self._style_menu(self.coach_target_menu)
        self._label(row, "Referenz", 9, DIM).pack(side="left", padx=(4, 4))
        self.coach_reference = self.tk.StringVar(value="")
        self.coach_reference_menu = self.tk.OptionMenu(row, self.coach_reference, "")
        self._style_menu(self.coach_reference_menu)
        self._button(row, "Vergleichen", self._show_coaching, primary=True)
        self.coach_text = self._output(tab)

    def _style_menu(self, menu: Any) -> None:
        menu.configure(
            bg=PANEL,
            fg=TEXT,
            activebackground=LINE,
            activeforeground=TEXT,
            font=(FONT, 9),
            relief="flat",
            bd=0,
            highlightthickness=0,
            width=24,
            anchor="w",
            cursor="hand2",
        )
        menu["menu"].configure(
            bg=PANEL,
            fg=TEXT,
            activebackground=LINE,
            activeforeground=LIME,
            font=(FONT, 9),
        )
        menu.pack(side="left", padx=(0, 8))

    def _build_weather(self) -> None:
        tab = self._tab("Wetter")
        row = self._controls(tab)
        self.weather_var = self.tk.StringVar(value="Live")
        menu = self.tk.OptionMenu(row, self.weather_var, "Live", *[])
        self._style_menu(menu)
        self._weather_menu = menu
        self._label(row, "Regen", 9, DIM).pack(side="left", padx=(4, 4))
        self.rain_var = self.tk.StringVar(value="")
        self._entry(row, self.rain_var, width=6)
        self._label(row, "Nässe", 9, DIM).pack(side="left", padx=(4, 4))
        self.wetness_var = self.tk.StringVar(value="")
        self._entry(row, self.wetness_var, width=6)
        self._button(row, "Empfehlung", self._show_weather, primary=True)
        self.weather_text = self._output(tab)

    def _build_progress(self) -> None:
        tab = self._tab("Fortschritt")
        row = self._controls(tab)
        self._label(row, "Strecke", 9, DIM).pack(side="left", padx=(0, 4))
        self.progress_track = self.tk.StringVar(value="")
        self._entry(row, self.progress_track, width=22)
        self._label(row, "Fahrzeug", 9, DIM).pack(side="left", padx=(0, 4))
        self.progress_car = self.tk.StringVar(value="")
        self._entry(row, self.progress_car, width=18)
        self.progress_wet = self.tk.StringVar(value="alle")
        for value in ("alle", "trocken", "nass"):
            radio = self.tk.Radiobutton(
                row,
                text=value,
                value=value,
                variable=self.progress_wet,
                bg=BG,
                fg=TEXT,
                selectcolor=PANEL,
                activebackground=BG,
                activeforeground=TEXT,
                font=(FONT, 9),
                highlightthickness=0,
                bd=0,
            )
            radio.pack(side="left", padx=(0, 6))
        self._button(row, "Anzeigen", self._show_progress, primary=True)
        self.progress_text = self._output(tab)

    # -- data --------------------------------------------------------------
    def refresh(self) -> None:
        sessions = self.store.list_sessions()[:25]
        labels: list[str] = []
        self._sessions = {}
        for session in sessions:
            label = session_label(session)
            counter = 2
            base = label
            while label in self._sessions:
                label = f"{base} ({counter})"
                counter += 1
            self._sessions[label] = session
            labels.append(label)
        for variable, menu in self._menus:
            sub = menu["menu"]
            sub.delete(0, "end")
            for label in labels:
                sub.add_command(label=label, command=lambda value=label, var=variable: var.set(value))
            if labels and variable.get() not in labels:
                variable.set(labels[0])
            elif not labels:
                variable.set("")
        sub = self._weather_menu["menu"]
        sub.delete(0, "end")
        sub.add_command(label="Aktuell (Live)", command=lambda: self.weather_var.set("Live"))
        for label in labels:
            sub.add_command(label=label, command=lambda value=label: self.weather_var.set(value))
        if self.weather_var.get() not in (["Live"] + labels):
            self.weather_var.set("Live")
        live = self.state.recorder.live()
        if not self.rain_var.get() and live.connected:
            self.rain_var.set(f"{live.conditions.rain:.2f}")
        if not self.wetness_var.get() and live.connected:
            self.wetness_var.set(f"{live.conditions.wetness:.2f}")
        self._reload_laps()
        self._pick_stint_session()
        self._reload_stints()

    def _pick_stint_session(self) -> None:
        """Preselect sessions with laps on open; a later choice is kept."""
        if self._stint_picked or not self._sessions:
            return
        self._stint_picked = True
        with_laps = [
            label for label, session in self._sessions.items() if usable_laps(session)
        ]
        if not with_laps or self.stint_session.get() in with_laps:
            return
        base = with_laps[0]
        self.stint_session.set(base)
        if len({lap.stint_number for lap in usable_laps(self._sessions[base])}) > 1:
            # Two stints in one session: compare them against each other.
            self.stint_session_b.set(base)
            return
        # One stint only: B needs another session, else its menu stays empty.
        self.stint_session_b.set(
            next((label for label in with_laps if label != base), base)
        )

    def _reload_stints(self) -> None:
        # Session B follows session A, so the two menus can write to each other.
        if self._stint_loading:
            return
        self._stint_loading = True
        try:
            base = self._sessions.get(self.stint_session.get())
            others = self._reload_stint_session_b(base)
            self._stint_a_options = {}
            self._stint_b_options = {}
            self._fill_stint_menu(
                self.stint_left_menu, self.stint_left, base, self._stint_a_options
            )
            same_session = self.stint_session_b.get() == self.stint_session.get()
            base_b = self._sessions.get(self.stint_session_b.get())
            self._fill_stint_menu(
                self.stint_right_menu,
                self.stint_right,
                base_b,
                self._stint_b_options,
                skip=self.stint_left.get() if same_session else "",
            )
            # An empty menu needs a reason. Session B follows Session A, so a
            # hint about the laps in A is enough when both sides are empty.
            if base is None:
                hint = STINT_HINT
            elif not usable_laps(base):
                hint = STINT_HINT_NO_LAPS.format(side="A")
            elif base_b is not None and not usable_laps(base_b):
                hint = STINT_HINT_NO_LAPS.format(side="B")
            elif not others and not self.stint_right.get():
                hint = STINT_HINT_NO_B
            else:
                hint = STINT_HINT
            self.stint_hint.configure(text=hint)
        finally:
            self._stint_loading = False

    def _reload_stint_session_b(self, base: Any) -> list[str]:
        """Fill the B menu; return the matching sessions other than A."""
        menu = self.stint_session_b_menu["menu"]
        menu.delete(0, "end")
        labels = [
            label
            for label, session in self._sessions.items()
            if base is not None and same_track_and_car(base, session)
        ]
        for label in labels:
            menu.add_command(
                label=label, command=lambda value=label: self.stint_session_b.set(value)
            )
        if self.stint_session_b.get() not in labels:
            # Prefer another matching session, so the stint B menu has content.
            session_a = self.stint_session.get()
            others = [
                label
                for label in labels
                if label != session_a and usable_laps(self._sessions[label])
            ]
            if others:
                self.stint_session_b.set(others[0])
            else:
                self.stint_session_b.set(session_a if labels else "")
        return [label for label in labels if label != self.stint_session.get()]

    def _fill_stint_menu(
        self,
        menu: Any,
        variable: Any,
        session: Any,
        options: dict[str, int],
        skip: str = "",
    ) -> None:
        """Fill one stint menu; ``skip`` keeps the preset off the other side."""
        menu["menu"].delete(0, "end")
        counts: dict[int, int] = {}
        for lap in usable_laps(session):
            counts[lap.stint_number] = counts.get(lap.stint_number, 0) + 1
        labels: list[str] = []
        for number in sorted(counts):
            label = f"Stint {number} · {counts[number]} Rd"
            options[label] = number
            labels.append(label)
            menu["menu"].add_command(
                label=label, command=lambda value=label: variable.set(value)
            )
        if variable.get() not in labels or variable.get() == skip:
            choices = [label for label in labels if label != skip] if skip else labels
            variable.set(choices[0] if choices else "")

    def _reload_laps(self) -> None:
        session = self._sessions.get(self.coach_session.get())
        self._lap_choices = {}
        for menu in (self.coach_target_menu, self.coach_reference_menu):
            menu["menu"].delete(0, "end")
        if session is None:
            return
        labels: list[str] = []
        for lap in session.laps:
            if lap.out_lap or lap.lap_time_ms <= 0 or not lap.valid:
                continue
            label = f"Runde {lap.lap_number} · {format_time(lap.lap_time_ms / 1000.0)}"
            self._lap_choices[label] = lap
            labels.append(label)
            for menu in (self.coach_target_menu, self.coach_reference_menu):
                menu["menu"].add_command(
                    label=label,
                    command=lambda value=label, target=menu: self._pick_lap(target, value),
                )
        if labels:
            if self.coach_target.get() not in labels:
                self.coach_target.set(labels[0])
            others = [label for label in labels if label != self.coach_target.get()]
            if self.coach_reference.get() not in others:
                self.coach_reference.set(others[0] if others else labels[0])
        else:
            # A demo session can be empty; do not leave lap names from the
            # previous session in the menus.
            self.coach_target.set("")
            self.coach_reference.set("")

    def _pick_lap(self, menu: Any, label: str) -> None:
        if menu is self.coach_target_menu:
            self.coach_target.set(label)
            if self.coach_reference.get() == label:
                others = [value for value in self._lap_choices if value != label]
                if others:
                    self.coach_reference.set(others[0])
        else:
            self.coach_reference.set(label)
            if self.coach_target.get() == label:
                others = [value for value in self._lap_choices if value != label]
                if others:
                    self.coach_target.set(others[0])

    def _selected(self, variable: Any) -> Any:
        return self._sessions.get(variable.get())

    # -- actions -----------------------------------------------------------
    @staticmethod
    def _ms(value: int | None) -> str:
        return format_time(value / 1000.0) if value else "–"

    def _report_parts(self, report: Any) -> list[tuple[str, str | None]]:
        started = report.started_at
        if started.tzinfo is not None:
            started = started.astimezone()
        parts: list[tuple[str, str | None]] = [
            (f"{report.track or 'Strecke?'} · {report.car or 'Fahrzeug?'}\n", "head"),
            (
                f"{report.session_type or 'Session'} · {started:%d.%m.%Y %H:%M}"
                f" · {report.conditions}\n\n",
                "dim",
            ),
            ("KENNZAHLEN\n", "head"),
            (f"  Runden (ohne Outlap)   {report.lap_count}\n", None),
            (f"  Gültige Runden         {report.valid_laps}\n", None),
            (f"  Beste Runde            {self._ms(report.best_lap_ms)}\n", None),
            (
                f"  Schnitt                {self._ms(int(report.avg_lap_ms) if report.avg_lap_ms else None)}\n",
                None,
            ),
            (
                f"  Streuung               {report.stddev_ms:.0f} ms\n"
                if report.stddev_ms is not None
                else "  Streuung               –\n",
                None,
            ),
            (
                f"  Theoretisch beste      {self._ms(report.theoretical_best_ms)}\n",
                None,
            ),
            (
                f"  Topspeed               {report.top_speed_kmh:.1f} km/h\n"
                if report.top_speed_kmh is not None
                else "  Topspeed               –\n",
                None,
            ),
        ]
        if report.stints:
            parts.append(("\nSTINTS\n", "head"))
            for stint in report.stints:
                setup = stint.setup_name or "kein Setup"
                parts.append(
                    (
                        f"  Stint {stint.stint_number}  {stint.lap_count:>2} Rd"
                        f"  Best {self._ms(stint.best_lap_ms):>9}"
                        f"  Schnitt {self._ms(int(stint.avg_lap_ms) if stint.avg_lap_ms else None):>9}"
                        f"  {setup}\n",
                        None,
                    )
                )
        if report.notes:
            parts.append(("\nHINWEISE\n", "head"))
            for note in report.notes:
                parts.append((f"  · {note}\n", "dim"))
        return parts

    def _stint_parts(self, comparison: Any) -> list[tuple[str, str | None]]:
        width = 16
        left = comparison.left
        right = comparison.right
        delta = comparison.delta

        def time_ms(value: float | None) -> str:
            return format_time(value / 1000.0) if value else "–"

        def ms(value: float | None) -> str:
            return f"{value:.0f} ms" if value is not None else "–"

        def number(value: float | None, digits: int, suffix: str) -> str:
            return f"{value:.{digits}f} {suffix}" if value is not None else "–"

        def time_delta(value: float | None) -> str:
            return f"{value / 1000:+.3f} s" if value is not None else "–"

        def number_delta(value: float | None, digits: int, suffix: str) -> str:
            return f"{value:+.{digits}f} {suffix}" if value is not None else "–"

        def row(
            label: str, a: str, b: str, diff: str = ""
        ) -> tuple[str, str | None]:
            return (f"  {label:<18}{a:>{width}}{b:>{width}}{diff:>12}\n", None)

        def wear(side: Any, wheel: str) -> str:
            value = side.wear_used_pct.get(wheel)
            return f"{value:.2f} %" if value is not None else "–"

        def wear_delta(wheel: str) -> str:
            value = delta.wear_used_pct.get(wheel)
            return f"{value:+.2f} %" if value is not None else "–"

        parts: list[tuple[str, str | None]] = [
            (
                f"  {'':<18}{'A · Stint ' + str(left.stint_number):>{width}}"
                f"{'B · Stint ' + str(right.stint_number):>{width}}"
                f"{'B − A':>12}\n",
                "head",
            ),
            row(
                "Runden",
                f"{left.valid_laps} gültig / {left.lap_count}",
                f"{right.valid_laps} gültig / {right.lap_count}",
            ),
            row(
                "Schnitt",
                time_ms(left.avg_lap_ms),
                time_ms(right.avg_lap_ms),
                time_delta(delta.avg_lap_ms),
            ),
            row(
                "Streuung",
                ms(left.stddev_ms),
                ms(right.stddev_ms),
                number_delta(delta.stddev_ms, 0, "ms"),
            ),
            row(
                "Tank",
                number(left.fuel_per_lap_l, 2, "L/Rd"),
                number(right.fuel_per_lap_l, 2, "L/Rd"),
                number_delta(delta.fuel_per_lap_l, 2, "L/Rd"),
            ),
            row(
                "VE",
                number(left.ve_per_lap * 100 if left.ve_per_lap else None, 2, "%/Rd"),
                number(
                    right.ve_per_lap * 100 if right.ve_per_lap else None, 2, "%/Rd"
                ),
                number_delta(
                    delta.ve_per_lap * 100
                    if delta.ve_per_lap is not None
                    else None,
                    2,
                    "%/Rd",
                ),
            ),
        ]
        if left.wear_used_pct or right.wear_used_pct:
            for wheel in ("VL", "VR", "HL", "HR"):
                parts.append(
                    row(
                        f"Reifen {wheel}",
                        wear(left, wheel),
                        wear(right, wheel),
                        wear_delta(wheel),
                    )
                )
        else:
            parts.append(row("Reifen", "–", "–", "–"))
        for note in comparison.notes:
            parts.append((f"  · {note}\n", "dim"))
        parts.append(
            (
                "  B − A: positiv heißt Stint B liegt höher, bei der Rundenzeit "
                "also langsamer.\n",
                "dim",
            )
        )
        return parts

    def _show_report(self) -> None:
        session = self._selected(self.report_var)
        if session is None:
            self._write(self.report_text, [("Keine Session im Speicher.\n", "warn")])
            return
        report = build_report(session, self.archive.list_setups(), self.archive.links())
        self._report_cache = report
        self._write(self.report_text, self._report_parts(report))

    def _show_stint_compare(self) -> None:
        session_a = self._sessions.get(self.stint_session.get())
        session_b = self._sessions.get(self.stint_session_b.get())
        if session_a is None or session_b is None:
            self._write(self.stint_text, [("Keine Session im Speicher.\n", "warn")])
            return
        left = self._stint_a_options.get(self.stint_left.get())
        right = self._stint_b_options.get(self.stint_right.get())
        if left is None or right is None:
            self._write(
                self.stint_text,
                [("Wähle für A und B je einen Stint.\n", "warn")],
            )
            return
        if session_a.id == session_b.id and left == right:
            self._write(
                self.stint_text,
                [("Wähle zwei verschiedene Stints.\n", "warn")],
            )
            return
        try:
            comparison = compare_stints(
                session_a,
                left,
                right,
                self.store.get_samples,
                right_session=session_b,
            )
        except ValueError as error:
            self._write(self.stint_text, [(f"{error}\n", "warn")])
            return
        started_a = session_a.started_at.astimezone()
        if session_a.id == session_b.id:
            when = (
                f"{session_a.session_type or 'Session'}"
                f" · {started_a:%d.%m.%Y %H:%M}\n\n"
            )
        else:
            started_b = session_b.started_at.astimezone()
            when = (
                f"A: {session_a.session_type or 'Session'}"
                f" · {started_a:%d.%m.%Y %H:%M}\n"
                f"B: {session_b.session_type or 'Session'}"
                f" · {started_b:%d.%m.%Y %H:%M}\n\n"
            )
        parts: list[tuple[str, str | None]] = [
            (
                f"{session_a.track or 'Strecke?'} · {session_a.car or 'Fahrzeug?'}\n",
                "head",
            ),
            (when, "dim"),
        ]
        parts.extend(self._stint_parts(comparison))
        self._write(self.stint_text, parts)

    def _save_report(self) -> None:
        from tkinter import messagebox

        session = self._selected(self.report_var)
        if session is None:
            return
        report = build_report(session, self.archive.list_setups(), self.archive.links())
        folder = self.state.config.data_dir / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{session.id}.md"
        path.write_text(report.markdown, encoding="utf-8")
        messagebox.showinfo("Bericht", f"Gespeichert:\n{path}", parent=self.top)

    def _open_reports(self) -> None:
        folder = self.state.config.data_dir / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            webbrowser.open(folder.as_uri())

    def _show_forecast(self) -> None:
        session = self._selected(self.forecast_var)
        if session is None:
            self._write(self.forecast_text, [("Keine Session im Speicher.\n", "warn")])
            return
        try:
            target = int(self.target_var.get().strip() or 0) or None
        except ValueError:
            target = None
        live = self.state.recorder.live()
        same_track = bool(live.track) and live.track.casefold() == session.track.casefold()
        usable = [lap for lap in session.laps if not lap.out_lap and lap.lap_time_ms > 0]
        last = usable[-1] if usable else None
        try:
            fuel = float(self.fuel_var.get().replace(",", "."))
        except ValueError:
            fuel = (
                live.fuel_l
                if same_track and live.connected
                else (last.fuel_end_l if last else 0.0)
            )
        capacity = live.fuel_capacity_l if same_track and live.connected else 0.0
        ve = (
            live.virtual_energy
            if same_track and live.connected
            else (last.ve_end if last else 0.0)
        )
        forecast = forecast_stint(
            session.laps,
            self.store.get_samples,
            fuel_l=fuel,
            fuel_capacity_l=capacity,
            virtual_energy=ve,
            target_laps=target,
        )
        parts: list[tuple[str, str | None]] = [
            (f"{session.track or 'Strecke?'} · {session.car or 'Fahrzeug?'}\n", "head"),
            (f"Letzter Stint: {forecast.lap_count} Runden\n\n", None),
            (
                f"  Tank      {forecast.fuel_l:.1f} L"
                + (f" von {forecast.fuel_capacity_l:.1f} L" if forecast.fuel_capacity_l else "")
                + (
                    f" · {forecast.fuel_per_lap_l:.3f} L/Rd · reicht {forecast.laps_to_fuel} Rd\n"
                    if forecast.fuel_per_lap_l
                    else " · kein Verbrauch bekannt\n"
                ),
                None,
            ),
            (
                f"  VE        {forecast.virtual_energy * 100:.1f} %"
                + (
                    f" · {forecast.ve_per_lap * 100:.2f} %/Rd · reicht {forecast.laps_to_ve} Rd\n"
                    if forecast.ve_per_lap
                    else " · kein Verbrauch bekannt\n"
                ),
                None,
            ),
        ]
        if forecast.wear_used_pct:
            parts.append(("\nREIFEN\n", "head"))
            for wheel in ("VL", "VR", "HL", "HR"):
                if wheel not in forecast.wear_used_pct:
                    continue
                parts.append(
                    (
                        f"  {wheel}  genutzt {forecast.wear_used_pct[wheel]:.1f} %"
                        f" · {forecast.wear_per_lap_pct.get(wheel, 0.0):.2f} %/Rd"
                        f" · Rest {forecast.tyre_remaining_pct.get(wheel, 0.0):.1f} %"
                        f" · reicht {forecast.laps_to_tyres if forecast.laps_to_tyres is not None else '–'} Rd\n",
                        None,
                    )
                )
        if forecast.limiting:
            parts.append(
                (
                    f"\nBegrenzt durch: {forecast.limiting.upper()}"
                    f" · Boxenfenster nach Runde {forecast.pit_window_lap}\n",
                    "warn",
                )
            )
        if forecast.can_finish is not None:
            parts.append(
                (
                    "Ziel erreichbar mit dem aktuellen Stint.\n"
                    if forecast.can_finish
                    else "Ziel NICHT mit dem aktuellen Stint erreichbar.\n",
                    None if forecast.can_finish else "warn",
                )
            )
        for note in forecast.notes:
            parts.append((f"  · {note}\n", "dim"))
        self._write(self.forecast_text, parts)

    def _show_coaching(self) -> None:
        target_lap = self._lap_choices.get(self.coach_target.get())
        reference_lap = self._lap_choices.get(self.coach_reference.get())
        if target_lap is None or reference_lap is None or target_lap.id == reference_lap.id:
            self._write(
                self.coach_text,
                [("Wähle zwei verschiedene gültige Runden derselben Session.\n", "warn")],
            )
            return
        target = self.store.get_samples(target_lap.id)
        reference = self.store.get_samples(reference_lap.id)
        if target is None or reference is None:
            self._write(
                self.coach_text,
                [("Keine 50-Hz-Spuren für diese Runden gespeichert.\n", "warn")],
            )
            return
        report = coach(
            reference,
            target,
            lap_id=target_lap.id,
            reference_id=reference_lap.id,
        )
        parts: list[tuple[str, str | None]] = [
            (
                f"Ziel Runde {target_lap.lap_number} gegen Referenz Runde {reference_lap.lap_number}\n",
                "head",
            ),
            (
                f"Gesamt {report.total_delta_s:+.3f} s · {report.corner_count} Kurven erkannt\n\n",
                None,
            ),
        ]
        for item in report.corners:
            corner = item.corner
            parts.append(
                (
                    f"Kurve {corner.index} · ab {corner.start_m:.0f} m · Apex {corner.apex_m:.0f} m\n"
                    f"  {item.time_delta_s:+.3f} s · Apex {item.apex_speed_delta_kmh:+.1f} km/h"
                    f" · Bremspunkt {item.brake_point_delta_m:+.0f} m"
                    f" · Ausgang {item.exit_speed_delta_kmh:+.1f} km/h\n"
                    f"  {item.advice}\n",
                    None if item.time_delta_s <= 0 else "warn",
                )
            )
        if report.tips:
            parts.append(("\nTIPPS\n", "head"))
            for tip in report.tips:
                parts.append((f"  · {tip}\n", None))
        self._write(self.coach_text, parts)

    def _show_weather(self) -> None:
        session = self._selected(self.weather_var)
        live = self.state.recorder.live()
        if session is not None:
            laps = session.laps
            track, car = session.track, session.car
        else:
            laps = [lap for item in self.store.list_sessions() for lap in item.laps]
            track, car = live.track, live.car
        try:
            rain = float(self.rain_var.get().replace(",", ".") or 0.0)
        except ValueError:
            rain = live.conditions.rain
        try:
            wetness = float(self.wetness_var.get().replace(",", ".") or 0.0)
        except ValueError:
            wetness = live.conditions.wetness
        plan = plan_weather(laps, rain=rain, wetness=wetness, track=track, car=car)
        parts: list[tuple[str, str | None]] = [
            (f"{plan.state.upper()} · Regen {plan.rain:.2f} · Nässe {plan.wetness:.2f}\n", "head"),
            (f"{plan.recommendation}\n\n", None),
            (f"Reifen: {plan.tyre}\n", None),
        ]
        if plan.expected_delta_s is not None:
            parts.append((f"Nass gegen trocken: {plan.expected_delta_s:+.3f} s pro Runde\n", None))
        if plan.fuel_delta_l is not None:
            parts.append((f"Tankzuschlag: {plan.fuel_delta_l:+.2f} L pro Stint\n", None))
        parts.append((f"Konfidenz: {plan.confidence}\n", None))
        for note in plan.notes:
            parts.append((f"  · {note}\n", "dim"))
        self._write(self.weather_text, parts)

    def _show_progress(self) -> None:
        wet = {"alle": None, "trocken": False, "nass": True}.get(self.progress_wet.get())
        history = progress_history(
            self.store.list_sessions(),
            track=self.progress_track.get().strip(),
            car=self.progress_car.get().strip(),
            wet=wet,
        )
        parts: list[tuple[str, str | None]] = [
            (
                f"{history.track or 'alle Strecken'} · {history.car or 'alle Fahrzeuge'}\n",
                "head",
            ),
            (
                f"{history.session_count} Sessions · Trend {history.trend}"
                + (
                    f" · {history.improvement_ms / 1000:+.3f} s seit dem ersten Lauf\n\n"
                    if history.improvement_ms is not None
                    else "\n\n"
                ),
                None,
            ),
        ]
        for point in history.points:
            parts.append(
                (
                    f"  {point.at.astimezone():%d.%m.%Y %H:%M}  {format_time(point.best_lap_ms / 1000.0):>10}"
                    f"  {point.lap_count:>3} Rd  {'nass' if point.wet else 'trocken'}"
                    f"  {point.track[:22]}\n",
                    None,
                )
            )
        if not history.points:
            parts.append(("Keine gültigen Runden für diesen Filter.\n", "warn"))
        self._write(self.progress_text, parts)

    def close(self) -> None:
        self.parent.workshop_window = None
        self.top.destroy()


class SetupEditor:
    """Small dialog for one setup: name, car, track, values, notes."""

    def __init__(self, window: SetupWindow, setup: Any = None) -> None:
        self.tk = window.tk
        self.window = window
        self.setup = setup
        tk = self.tk

        top = tk.Toplevel(window.top)
        self.top = top
        top.title("Setup")
        top.configure(bg=BG)
        top.geometry("560x600")
        top.minsize(500, 540)
        top.transient(window.top)
        top.grab_set()

        header = tk.Frame(top, bg=BG)
        header.pack(fill="x", padx=16, pady=(14, 8))
        title = "SETUP BEARBEITEN" if setup else "NEUES SETUP"
        tk.Label(
            header,
            text=title,
            font=(FONT, 13, "bold"),
            fg=LIME,
            bg=BG,
            anchor="w",
        ).pack(side="left")

        form = tk.Frame(top, bg=BG)
        form.pack(fill="x", padx=16)
        self.name = self._entry(form, "Name", setup.name if setup else "")
        row = tk.Frame(form, bg=BG)
        row.pack(fill="x", pady=(0, 6))
        left = tk.Frame(row, bg=BG)
        left.pack(side="left", fill="x", expand=True, padx=(0, 6))
        right = tk.Frame(row, bg=BG)
        right.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.car = self._entry(left, "Fahrzeug", setup.car if setup else "")
        self.track = self._entry(right, "Strecke", setup.track if setup else "")

        tk.Label(
            form,
            text="Werte (eine Zeile je Eintrag, z. B. Heckflügel=3)",
            font=(FONT, 9),
            fg=DIM,
            bg=BG,
            anchor="w",
        ).pack(fill="x")
        self.values = tk.Text(
            form,
            height=12,
            bg=PANEL,
            fg=TEXT,
            insertbackground=TEXT,
            font=(FONT, 10),
            relief="flat",
            bd=0,
            padx=8,
            pady=8,
            highlightthickness=1,
            highlightbackground=LINE,
            highlightcolor=LIME,
        )
        self.values.pack(fill="both", expand=True, pady=(2, 8))
        if setup is not None:
            self.values.insert("1.0", setup.payload)

        tk.Label(
            form,
            text="Notizen",
            font=(FONT, 9),
            fg=DIM,
            bg=BG,
            anchor="w",
        ).pack(fill="x")
        self.notes = tk.Text(
            form,
            height=3,
            bg=PANEL,
            fg=TEXT,
            insertbackground=TEXT,
            font=(FONT, 9),
            relief="flat",
            bd=0,
            padx=8,
            pady=6,
            highlightthickness=1,
            highlightbackground=LINE,
            highlightcolor=LIME,
        )
        self.notes.pack(fill="x", pady=(2, 10))
        if setup is not None:
            self.notes.insert("1.0", setup.notes)

        buttons = tk.Frame(top, bg=BG)
        buttons.pack(fill="x", padx=16, pady=(0, 14))
        tk.Button(
            buttons,
            text="Speichern",
            command=self.save,
            font=(FONT, 10, "bold"),
            bg=LIME,
            fg=BG,
            activebackground=LINE,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            padx=14,
            pady=6,
            cursor="hand2",
            highlightthickness=0,
        ).pack(side="right")
        tk.Button(
            buttons,
            text="Abbrechen",
            command=top.destroy,
            font=(FONT, 10),
            bg=PANEL,
            fg=TEXT,
            activebackground=LINE,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            padx=14,
            pady=6,
            cursor="hand2",
            highlightthickness=0,
        ).pack(side="right", padx=(0, 8))
        self.name.focus_set()

    def _entry(self, parent: Any, label: str, value: str) -> Any:
        self.tk.Label(
            parent,
            text=label,
            font=(FONT, 9),
            fg=DIM,
            bg=BG,
            anchor="w",
        ).pack(fill="x")
        entry = self.tk.Entry(
            parent,
            bg=PANEL,
            fg=TEXT,
            insertbackground=TEXT,
            font=(FONT, 10),
            relief="flat",
            highlightthickness=1,
            highlightbackground=LINE,
            highlightcolor=LIME,
        )
        entry.insert(0, value)
        entry.pack(fill="x", pady=(0, 6))
        return entry

    def save(self) -> None:
        from tkinter import messagebox

        name = self.name.get().strip()
        if not name:
            messagebox.showwarning("Setup", "Der Name fehlt.", parent=self.top)
            return
        data = SetupInput(
            name=name,
            car=self.car.get().strip(),
            track=self.track.get().strip(),
            notes=self.notes.get("1.0", "end").strip(),
            payload=self.values.get("1.0", "end"),
        )
        self.window.archive.save(data, self.setup.id if self.setup else None)
        self.top.destroy()
        self.window.refresh()


def run_with_ui(config: Config, app: Any, log_level: str = "info") -> int:
    """Serve the app in a background thread and show the window in the main one."""
    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(app, host=config.host, port=config.port, log_level=log_level)
    )
    thread = threading.Thread(target=server.run, name="bridge-server", daemon=True)
    thread.start()

    deadline = time.monotonic() + 60.0
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)
    if not server.started:
        if thread.is_alive():
            logger.error("Bridge server did not finish starting within 60 seconds")
        else:
            logger.error(
                "Port %s is already used by another program - close the other bridge or free the port",
                config.port,
            )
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
