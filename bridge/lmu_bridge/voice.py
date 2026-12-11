"""Spoken race calls for the bridge.

The bridge watches its own live snapshot and turns important changes into
short German sentences: flags, fuel range, new best laps, session time, pit
stops and penalties.

Speech uses the Windows system voice (System.Speech through PowerShell), so no
extra Python package is needed. Every call starts one short PowerShell process
with the text encoded as UTF-16, which keeps umlauts intact.
"""

from __future__ import annotations

import base64
import logging
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from .models import LiveSnapshot

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.5
FLAG_COOLDOWN_S = 5.0
FUEL_TIERS = (
    (3.0, "Kraftstoff reicht noch {laps} Runden."),
    (1.5, "Kraftstoff reicht noch {laps} Runden. Tanken einplanen."),
    (0.8, "Kraftstoff fast leer. Box diese Runde."),
)


def _number(value: float) -> str:
    """German decimal comma, one digit: 2.9 -> ``2,9``."""
    return f"{value:.1f}".replace(".", ",")


def speak_time(seconds: float) -> str:
    """A lap time in words: ``3 Minuten 34,1 Sekunden``."""
    if seconds <= 0:
        return ""
    minutes = int(seconds // 60)
    rest = seconds - minutes * 60
    if minutes:
        unit = "Minute" if minutes == 1 else "Minuten"
        return f"{minutes} {unit} {_number(rest)} Sekunden"
    return f"{_number(rest)} Sekunden"


class WindowsSpeaker:
    """One-shot speech through the Windows System.Speech engine."""

    supported = sys.platform == "win32"

    def __init__(self) -> None:
        self.last_error = ""

    def say(self, text: str) -> bool:
        if not self.supported or not text:
            return False
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$v = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$de = $v.GetInstalledVoices() | "
            "Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'de*' } | "
            "Select-Object -First 1; "
            "if ($de) { $v.SelectVoice($de.VoiceInfo.Name) }; "
            f"$v.Speak('{text.replace(chr(39), chr(39) * 2)}')"
        )
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                capture_output=True,
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self.last_error = str(exc)
            logger.debug("Speech failed: %s", exc)
            return False
        if result.returncode != 0:
            self.last_error = (result.stderr or b"").decode(errors="replace")[-300:].strip()
            logger.debug("Speech failed (%s): %s", result.returncode, self.last_error)
            return False
        self.last_error = ""
        return True


class RaceAnnouncer:
    """Turn changes in the live snapshot into short spoken messages.

    ``poll`` is pure: it returns the sentences for this snapshot and keeps the
    state for the next call. Tests use that without starting any audio.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        flag_cooldown: float = FLAG_COOLDOWN_S,
    ) -> None:
        self._clock = clock
        self._flag_cooldown = flag_cooldown
        self._last_flag = ""
        self._flag_at = 0.0
        self._best_lap = 0.0
        self._fuel_tier = 0
        self._fuel_seen = 0.0
        self._stint = 1
        self._time_tier = 0
        self._penalties: int | None = None
        self._pit_stops: int | None = None

    def poll(self, live: LiveSnapshot) -> list[str]:
        if not live.connected:
            self._last_flag = ""
            return []
        now = self._clock()
        messages: list[str] = []
        messages.extend(self._flag_messages(live, now))
        messages.extend(self._fuel_messages(live))
        messages.extend(self._lap_messages(live))
        messages.extend(self._session_messages(live))
        messages.extend(self._pit_messages(live))
        return messages

    # -- flags -------------------------------------------------------------
    def _flag_messages(self, live: LiveSnapshot, now: float) -> list[str]:
        flag = live.flag or "none"
        if flag == self._last_flag:
            return []
        previous = self._last_flag
        self._last_flag = flag
        if not previous:
            return []  # first snapshot after connecting: no call yet
        if now - self._flag_at < self._flag_cooldown:
            return []
        detail = live.flag_detail.strip()
        if flag == "yellow":
            if "Safety Car" in detail or "FCY" in detail:
                message = "Gelbe Flagge. Safety Car."
            elif detail:
                message = f"Gelbe Flagge. {detail}."
            else:
                message = "Gelbe Flagge."
        elif flag == "blue":
            message = "Blaue Flagge. Platz machen."
        elif flag == "red":
            message = "Rote Flagge. Session gestoppt."
        elif flag == "checkered":
            message = "Zielflagge. Session beendet."
        elif flag == "green":
            if previous not in {"yellow", "red", "blue"}:
                return []
            message = "Grüne Flagge. Strecke frei."
        else:
            return []
        self._flag_at = now
        return [message]

    # -- fuel --------------------------------------------------------------
    def _fuel_messages(self, live: LiveSnapshot) -> list[str]:
        if live.stint_number != self._stint:
            self._stint = live.stint_number
            self._fuel_tier = 0
        if live.fuel_l > self._fuel_seen + 8.0:
            self._fuel_tier = 0  # refuelled
        self._fuel_seen = live.fuel_l
        if live.in_pits or live.fuel_per_lap_stint <= 0:
            return []
        laps = live.fuel_l / live.fuel_per_lap_stint
        message = ""
        while self._fuel_tier < len(FUEL_TIERS) and laps <= FUEL_TIERS[self._fuel_tier][0]:
            template = FUEL_TIERS[self._fuel_tier][1]
            message = template.format(laps=_number(laps))
            self._fuel_tier += 1
        return [message] if message else []

    # -- laps --------------------------------------------------------------
    def _lap_messages(self, live: LiveSnapshot) -> list[str]:
        best = live.best_lap_s
        if best <= 0:
            self._best_lap = 0.0
            return []
        message = ""
        if self._best_lap > 0 and best < self._best_lap - 0.001 and live.lap_number > 1:
            message = f"Neue Bestzeit: {speak_time(best)}."
        self._best_lap = best
        return [message] if message else []

    # -- session -----------------------------------------------------------
    def _session_messages(self, live: LiveSnapshot) -> list[str]:
        remaining = live.session_time_remaining_s
        if remaining <= 0:
            return []
        if remaining > 300:
            self._time_tier = 0
            return []
        message = ""
        if remaining <= 60 and self._time_tier < 2:
            self._time_tier = 2
            message = "Noch eine Minute."
        elif remaining <= 300 and self._time_tier < 1:
            self._time_tier = 1
            message = "Noch 5 Minuten."
        return [message] if message else []

    # -- pit stops and penalties -------------------------------------------
    def _pit_messages(self, live: LiveSnapshot) -> list[str]:
        messages: list[str] = []
        if self._penalties is None:
            self._penalties = live.penalties
        elif live.penalties > self._penalties:
            self._penalties = live.penalties
            messages.append(f"Neue Strafe: {live.penalties}.")
        if self._pit_stops is None:
            self._pit_stops = live.pit_stops
        elif live.pit_stops > self._pit_stops:
            self._pit_stops = live.pit_stops
            if live.last_pit_s > 0:
                messages.append(f"Boxenstopp: {live.last_pit_s:.0f} Sekunden.")
        return messages


class VoiceService:
    """Poll the live snapshot in the background and speak its race calls."""

    def __init__(
        self,
        live_getter: Callable[[], LiveSnapshot],
        enabled: bool = True,
        speaker: Any = None,
        interval: float = POLL_SECONDS,
        announcer: RaceAnnouncer | None = None,
    ) -> None:
        self.live_getter = live_getter
        self.enabled = bool(enabled) and WindowsSpeaker.supported
        self.speaker = speaker or WindowsSpeaker()
        self.announcer = announcer or RaceAnnouncer()
        self._interval = interval
        self._stop = threading.Event()
        self._messages: queue.Queue[str] = queue.Queue(maxsize=16)
        self._threads: list[threading.Thread] = []
        self.last_error = ""

    @property
    def supported(self) -> bool:
        return WindowsSpeaker.supported

    def start(self) -> None:
        if not WindowsSpeaker.supported or self._threads:
            return
        self._stop.clear()
        for target, name in ((self._poll_loop, "voice-poll"), (self._speak_loop, "voice-speak")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=2.0)
        self._threads.clear()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled) and WindowsSpeaker.supported
        if not self.enabled:
            while True:
                try:
                    self._messages.get_nowait()
                except queue.Empty:
                    break

    def say(self, text: str) -> None:
        if not self.enabled or not text:
            return
        try:
            self._messages.put_nowait(text)
        except queue.Full:
            logger.debug("Voice queue full - dropping: %s", text)

    def _poll_loop(self) -> None:
        while not self._stop.wait(self._interval):
            if not self.enabled:
                continue
            try:
                for message in self.announcer.poll(self.live_getter()):
                    self.say(message)
            except Exception as exc:  # noqa: BLE001 - speech must never break telemetry
                self.last_error = str(exc)
                logger.debug("Voice poll failed: %s", exc)

    def _speak_loop(self) -> None:
        while not self._stop.is_set():
            try:
                text = self._messages.get(timeout=0.5)
            except queue.Empty:
                continue
            if not self.enabled:
                continue
            try:
                if not self.speaker.say(text):
                    self.last_error = getattr(self.speaker, "last_error", "")
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                logger.debug("Speech failed: %s", exc)
