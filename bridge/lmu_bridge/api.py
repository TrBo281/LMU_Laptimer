"""FastAPI surface consumed by the Android app."""

from __future__ import annotations

import asyncio
import atexit
import ctypes
import logging
import secrets
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from . import __version__
from .capture import CaptureWriter, ReplaySource
from .coaching import coach, engineer_advice
from .config import Config
from .demo import DemoSource
from .discovery import Discovery
from .hue import HueService
from .laps import consistency, delta_trace, theoretical_best
from .lmu.rest import RestClient
from .lmu.shmem import LMUSharedMemory, SharedMemoryUnavailable
from .models import (
    Diagnostics,
    Health,
    LapSamples,
    LapSummary,
    LiveSnapshot,
    SessionSummary,
    StorageInfo,
)
from .recorder import Recorder
from .report import SessionReport, build_report
from .setups import (
    AutoLinkResult,
    LinkInput,
    Setup,
    SetupArchive,
    SetupComparison,
    SetupFilters,
    SetupInput,
    SetupStore,
    auto_link,
    compare_setups,
)
from .setupio import export_setup_text, import_setup_text
from .store import Store
from .voice import VoiceService
from .weather import WeatherPlan, plan_weather
from .forecast import StintForecast, forecast_stint
from .progress import ProgressHistory, progress_history

logger = logging.getLogger(__name__)

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_timer_lock = threading.Lock()
_timer_precise = False


class SetupImportInput(BaseModel):
    text: str = ""
    name: str = ""
    car: str = ""
    track: str = ""
    filename: str = ""


class SetupSyncInput(BaseModel):
    setups: list[SetupInput] = Field(default_factory=list)


def _enable_precise_timers() -> None:
    """Raise the Windows scheduler tick to 1 ms.

    Without this, ``asyncio.sleep(1/30)`` wakes on the default 15.6 ms timer
    tick, which lowers the measured stream rate to roughly 25 Hz. The bridge
    is a short-lived local process, so the extra timer resolution is a good
    trade for a smooth telemetry stream. Other platforms already use
    high-resolution timers.
    """
    global _timer_precise
    if sys.platform != "win32":
        return
    with _timer_lock:
        if _timer_precise:
            return
        try:
            winmm = ctypes.windll.winmm  # type: ignore[attr-defined]
            if winmm.timeBeginPeriod(1) != 0:
                return
            _timer_precise = True
            atexit.register(winmm.timeEndPeriod, 1)
        except Exception:  # noqa: BLE001 - purely a latency optimisation
            logger.debug("Could not enable 1 ms Windows timer resolution", exc_info=True)


def _build_source(config: Config) -> tuple[object, str, str, dict]:
    """Return (source, name, detail, diagnostics)."""
    if config.source == "replay":
        if not config.replay_file:
            logger.error("Replay requested without --replay FILE - using demo data")
            source = DemoSource(config.demo_lap_seconds)
            return source, "demo", "replay file missing, demo data", {"error": "replay file missing"}
        try:
            replay = ReplaySource(Path(config.replay_file).resolve(), config.replay_loop)
            return replay, "replay", replay.detail, replay.info()
        except FileNotFoundError as exc:
            logger.error("Replay file not found: %s", exc)
            source = DemoSource(config.demo_lap_seconds)
            return source, "demo", f"replay file not found: {exc}", {"error": str(exc)}

    if config.source == "demo":
        source = DemoSource(config.demo_lap_seconds)
        return source, "demo", source.detail, source.info()

    try:
        shmem = LMUSharedMemory()
    except SharedMemoryUnavailable as exc:
        if config.source == "shmem":
            logger.error("Shared memory requested but unavailable: %s", exc)
            source = DemoSource(config.demo_lap_seconds)
            return source, "demo", f"shared memory unavailable: {exc}", {"error": str(exc)}
        logger.warning("LMU shared memory unavailable (%s) - using demo data", exc)
        source = DemoSource(config.demo_lap_seconds)
        return source, "demo", f"LMU not running, demo data ({exc})", {"error": str(exc)}

    if not shmem.is_game_running():
        detail = "LMU shared memory is empty (game not on track)"
        if config.source == "shmem":
            # Explicit shared-memory mode: keep waiting. The watcher starts the
            # bridge together with the game, which may still be in the menus.
            logger.warning("LMU shared memory is empty - waiting for telemetry")
            return shmem, "shmem", detail, {"shared_memory": "empty"}
        # Auto mode: the mapping can be opened (and is even created) while LMU
        # is closed or still in the menus. Recording zeros as laps would be
        # worse than demo data, and holding the mapping open could get in the
        # game's way.
        shmem.close()
        logger.warning("LMU shared memory is empty - using demo data")
        source = DemoSource(config.demo_lap_seconds)
        return source, "demo", detail, {"shared_memory": "empty"}

    detail = "LMU native shared memory"
    return shmem, "shmem", detail, shmem.info()


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _enable_precise_timers()
        config.ensure()
        store = Store(config.data_dir)
        setups = SetupStore(config.data_dir)
        source, source_name, source_detail, source_info = _build_source(config)
        rest = RestClient()
        recorder = Recorder(store, sample_hz=config.sample_hz)
        recorder.attach_source(source)
        capture = CaptureWriter(config.capture_dir) if config.capture and config.source != "replay" else None
        if capture is not None:
            recorder.attach_capture(capture)
        recorder.start()
        store.cleanup(config.retention_days, config.max_spool_gb)
        hue = HueService(config.data_dir / "hue.json", recorder.live)
        hue.start()
        voice = VoiceService(recorder.live, enabled=config.voice)
        voice.start()
        discovery = Discovery(config.port, __version__) if config.discovery else None
        if discovery is not None:
            # mDNS can block for several seconds on some networks. It is
            # optional, so start it in the background and serve right away.
            threading.Thread(
                target=discovery.start, name="mdns-discovery", daemon=True
            ).start()
        app.state.config = config
        app.state.store = store
        app.state.setups = setups
        app.state.recorder = recorder
        app.state.source_name = source_name
        app.state.source_detail = source_detail
        app.state.source_info = source_info
        app.state.source = source
        app.state.capture = capture
        app.state.rest = rest
        app.state.hue = hue
        app.state.voice = voice
        app.state.discovery = discovery
        logger.info("Bridge ready on %s (%s)", config.base_url, source_detail)
        try:
            yield
        finally:
            voice.stop()
            recorder.stop()
            hue.stop()
            if discovery is not None:
                discovery.stop()
            if capture is not None:
                capture.close()
            close = getattr(source, "close", None)
            if callable(close):
                close()

    app = FastAPI(title="LMU Laptimer Bridge", version=__version__, lifespan=lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    def require_token(request: Request) -> None:
        cfg: Config = request.app.state.config
        if not cfg.require_token:
            return
        host = request.client.host if request.client else ""
        if host in LOOPBACK:
            return
        token = request.headers.get("x-bridge-token") or request.query_params.get("token") or ""
        if not secrets.compare_digest(token, cfg.token):
            raise HTTPException(status_code=401, detail="invalid bridge token")

    # -- unauthenticated ---------------------------------------------------
    @app.get("/health", response_model=Health)
    def health(request: Request) -> Health:
        live: LiveSnapshot = request.app.state.recorder.live()
        stats = request.app.state.recorder.stats()
        return Health(
            status="ok",
            version=__version__,
            source=request.app.state.source_name,
            connected=live.connected,
            track=live.track,
            car=live.car,
            lap_number=live.lap_number,
            frames_received=stats["frames_received"],
        )

    @app.get("/engineer", response_class=HTMLResponse)
    def engineer() -> HTMLResponse:
        page = Path(__file__).resolve().parent / "web" / "engineer.html"
        if not page.exists():
            raise HTTPException(status_code=404, detail="engineer page missing")
        return HTMLResponse(page.read_text(encoding="utf-8"))

    @app.get("/pair", response_class=HTMLResponse)
    def pair(request: Request) -> HTMLResponse:
        cfg: Config = request.app.state.config
        host = request.client.host if request.client else ""
        if host not in LOOPBACK:
            raise HTTPException(status_code=403, detail="open the pairing page on the PC itself")
        return HTMLResponse(
            f"""<!doctype html><meta charset="utf-8">
<title>LMU Laptimer - Pairing</title>
<style>body{{font-family:ui-monospace,Consolas,monospace;background:#111;color:#e6e6e6;padding:32px}}
code{{background:#1e1e1e;padding:2px 6px;border-radius:4px;color:#b6ff3b}}</style>
<h2>LMU Laptimer Bridge</h2>
<p>Bridge-URL: <code>{cfg.base_url}</code></p>
<p>Token: <code>{cfg.token}</code></p>
<p>In der Android-App eintragen. Das Token liegt in <code>{cfg.data_dir / 'bridge_token.txt'}</code>.</p>
"""
        )

    # -- authenticated API -------------------------------------------------
    api_deps = [Depends(require_token)]

    @app.get("/api/live", dependencies=api_deps)
    def live(request: Request) -> Response:
        # Reuse the WebSocket's per-frame serialization instead of building
        # (and validating) the same snapshot again for the REST fallback.
        return Response(
            request.app.state.recorder.live_json(),
            media_type="application/json",
        )

    @app.get("/api/sessions", response_model=list[SessionSummary], dependencies=api_deps)
    def sessions(request: Request) -> list[SessionSummary]:
        result = []
        for session in request.app.state.store.list_sessions():
            copy = session.model_copy(deep=True)
            copy.laps = []
            result.append(copy)
        return result

    @app.get("/api/sessions/{session_id}", response_model=SessionSummary, dependencies=api_deps)
    def session_detail(session_id: str, request: Request) -> SessionSummary:
        session = request.app.state.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        return session

    @app.get("/api/sessions/{session_id}/analysis", dependencies=api_deps)
    def session_analysis(session_id: str, request: Request) -> dict:
        session = request.app.state.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        return {
            "session_id": session.id,
            "consistency": consistency(session.laps),
            "theoretical_best": theoretical_best(session.laps),
        }

    @app.get("/api/laps/{lap_id}", response_model=LapSummary, dependencies=api_deps)
    def lap_detail(lap_id: str, request: Request) -> LapSummary:
        lap = request.app.state.store.get_lap(lap_id)
        if lap is None:
            raise HTTPException(status_code=404, detail="lap not found")
        return lap

    @app.get(
        "/api/laps/{lap_id}/samples",
        response_model=LapSamples,
        dependencies=api_deps,
    )
    def lap_samples(lap_id: str, request: Request) -> LapSamples:
        samples = request.app.state.store.get_samples(lap_id)
        if samples is None:
            raise HTTPException(status_code=404, detail="samples not found")
        return samples

    @app.get("/api/laps/{lap_id}/delta", dependencies=api_deps)
    def lap_delta(lap_id: str, reference: str, request: Request) -> dict:
        store: Store = request.app.state.store
        target_samples = store.get_samples(lap_id)
        reference_samples = store.get_samples(reference)
        if target_samples is None or reference_samples is None:
            raise HTTPException(status_code=404, detail="samples not found")
        return {
            "lap_id": lap_id,
            "reference_id": reference,
            "points": delta_trace(reference_samples, target_samples),
        }

    @app.post("/api/sessions/{session_id}/ack", dependencies=api_deps)
    def ack_session(session_id: str, request: Request) -> dict:
        session = request.app.state.store.ack_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        request.app.state.store.cleanup(
            request.app.state.config.retention_days,
            request.app.state.config.max_spool_gb,
        )
        return {"ok": True, "session_id": session.id, "synced": session.synced}

    @app.get("/api/storage", response_model=StorageInfo, dependencies=api_deps)
    def storage(request: Request) -> StorageInfo:
        cfg: Config = request.app.state.config
        usage = request.app.state.store.usage()
        return StorageInfo(
            total_bytes=usage["total_bytes"],
            samples_bytes=usage["samples_bytes"],
            sessions=usage["sessions"],
            laps=usage["laps"],
            retention_days=cfg.retention_days,
            max_spool_gb=cfg.max_spool_gb,
            session_bytes=usage["session_bytes"],
        )

    @app.post("/api/sessions/{session_id}/purge-samples", dependencies=api_deps)
    def purge_samples(session_id: str, request: Request) -> dict:
        session = request.app.state.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        if not session.synced:
            raise HTTPException(status_code=409, detail="session is not acknowledged yet")
        request.app.state.store.purge_samples(session_id)
        return {"ok": True, "session_id": session_id}

    @app.post("/api/sessions/{session_id}/purge", dependencies=api_deps)
    def purge_session(session_id: str, request: Request) -> dict:
        session = request.app.state.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        if not session.synced:
            raise HTTPException(status_code=409, detail="session is not acknowledged yet")
        request.app.state.store.purge_session(session_id)
        return {"ok": True, "session_id": session_id}

    # -- Hue ---------------------------------------------------------------
    @app.get("/api/hue", dependencies=api_deps)
    def hue_status(request: Request) -> dict:
        return request.app.state.hue.status()

    @app.post("/api/hue", dependencies=api_deps)
    def hue_configure(payload: dict, request: Request) -> dict:
        return request.app.state.hue.configure(
            bridge_ip=str(payload.get("bridge_ip", "")),
            username=str(payload.get("username", "")),
            light=str(payload.get("light", "1")),
            enabled=bool(payload.get("enabled", False)),
        )

    @app.post("/api/hue/test", dependencies=api_deps)
    def hue_test(request: Request) -> dict:
        ok = request.app.state.hue.test()
        return {"ok": ok, "error": request.app.state.hue.last_error}

    @app.get("/api/strategy/learned", dependencies=api_deps)
    def strategy_learned(request: Request, car: str = "", track: str = "") -> dict:
        store: Store = request.app.state.store
        laps: list[LapSummary] = []
        for session in store.list_sessions():
            if car and car.lower() not in session.car.lower():
                continue
            if track and track.lower() not in session.track.lower():
                continue
            laps.extend(
                lap for lap in session.laps if lap.valid and not lap.out_lap and lap.fuel_used_l > 0
            )
        if not laps:
            return {"sample_count": 0, "fuel_per_lap_l": None, "ve_per_lap": None}
        fuel = [lap.fuel_used_l for lap in laps]
        ve = [lap.ve_used for lap in laps if lap.ve_used > 0]
        return {
            "sample_count": len(laps),
            "fuel_per_lap_l": round(sum(fuel) / len(fuel), 3),
            "fuel_per_lap_l_max": round(max(fuel), 3),
            "ve_per_lap": round(sum(ve) / len(ve), 4) if ve else None,
            "ve_per_lap_max": round(max(ve), 4) if ve else None,
        }

    # -- setups ------------------------------------------------------------
    @app.get("/api/setups", response_model=SetupArchive, dependencies=api_deps)
    def setup_list(request: Request) -> SetupArchive:
        archive: SetupStore = request.app.state.setups
        return SetupArchive(setups=archive.list_setups(), links=archive.links())

    @app.post("/api/setups", response_model=Setup, dependencies=api_deps)
    def setup_create(payload: SetupInput, request: Request) -> Setup:
        if not payload.name.strip():
            raise HTTPException(status_code=400, detail="name is required")
        setup = request.app.state.setups.save(payload)
        if setup is None:  # pragma: no cover - create cannot miss an id
            raise HTTPException(status_code=500, detail="setup not saved")
        return setup

    @app.put("/api/setups/{setup_id}", response_model=Setup, dependencies=api_deps)
    def setup_update(setup_id: str, payload: SetupInput, request: Request) -> Setup:
        if not payload.name.strip():
            raise HTTPException(status_code=400, detail="name is required")
        setup = request.app.state.setups.save(payload, setup_id)
        if setup is None:
            raise HTTPException(status_code=404, detail="setup not found")
        return setup

    @app.delete("/api/setups/link", dependencies=api_deps)
    def setup_unlink(session_id: str, stint_number: int, request: Request) -> dict:
        removed = request.app.state.setups.unlink(session_id, stint_number)
        if not removed:
            raise HTTPException(status_code=404, detail="link not found")
        return {"ok": True, "session_id": session_id, "stint_number": stint_number}

    @app.delete("/api/setups/{setup_id}", dependencies=api_deps)
    def setup_delete(setup_id: str, request: Request) -> dict:
        if not request.app.state.setups.delete(setup_id):
            raise HTTPException(status_code=404, detail="setup not found")
        return {"ok": True, "setup_id": setup_id}

    @app.post("/api/setups/{setup_id}/link", dependencies=api_deps)
    def setup_link(setup_id: str, payload: LinkInput, request: Request) -> dict:
        archive: SetupStore = request.app.state.setups
        if archive.get_setup(setup_id) is None:
            raise HTTPException(status_code=404, detail="setup not found")
        session = request.app.state.store.get_session(payload.session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        if not any(lap.stint_number == payload.stint_number for lap in session.laps):
            raise HTTPException(status_code=400, detail="stint not found in session")
        archive.link(setup_id, payload.session_id, payload.stint_number)
        return {
            "ok": True,
            "setup_id": setup_id,
            "session_id": payload.session_id,
            "stint_number": payload.stint_number,
        }

    @app.get("/api/setups/compare", response_model=SetupComparison, dependencies=api_deps)
    def setup_compare(
        request: Request,
        left: str,
        right: str,
        mode: str = "stint",
        car: str = "",
        track: str = "",
        conditions: str = "",
        min_laps: int = 0,
        since_days: int = 0,
    ) -> SetupComparison:
        if mode not in ("lap", "stint"):
            raise HTTPException(status_code=400, detail="mode must be lap or stint")
        if left == right:
            raise HTTPException(status_code=400, detail="choose two different setups")
        if conditions not in ("", "dry", "wet"):
            raise HTTPException(status_code=400, detail="conditions must be dry or wet")
        archive: SetupStore = request.app.state.setups
        left_setup = archive.get_setup(left)
        right_setup = archive.get_setup(right)
        if left_setup is None or right_setup is None:
            raise HTTPException(status_code=404, detail="setup not found")
        filters = (
            SetupFilters(
                car=car,
                track=track,
                conditions=conditions,
                min_laps=max(0, min_laps),
                since_days=max(0, since_days),
            )
            if car or track or conditions or min_laps or since_days
            else None
        )
        return compare_setups(
            left_setup,
            right_setup,
            request.app.state.store.list_sessions(),
            archive.links(),
            mode=mode,
            sample_loader=request.app.state.store.get_samples,
            filters=filters,
        )

    @app.get("/api/setups/{setup_id}/export", response_class=PlainTextResponse, dependencies=api_deps)
    def setup_export(setup_id: str, request: Request) -> PlainTextResponse:
        setup = request.app.state.setups.get_setup(setup_id)
        if setup is None:
            raise HTTPException(status_code=404, detail="setup not found")
        return PlainTextResponse(export_setup_text(setup), media_type="text/plain; charset=utf-8")

    @app.post("/api/setups/import", response_model=Setup, dependencies=api_deps)
    def setup_import(payload: SetupImportInput, request: Request) -> Setup:
        if not payload.text.strip():
            raise HTTPException(status_code=400, detail="text is required")
        setup_input = import_setup_text(
            payload.text,
            name=payload.name,
            car=payload.car,
            track=payload.track,
            filename=payload.filename,
        )
        setup = request.app.state.setups.save(setup_input)
        if setup is None:  # pragma: no cover - create cannot miss an id
            raise HTTPException(status_code=500, detail="setup not saved")
        return setup

    @app.post("/api/setups/sync", dependencies=api_deps)
    def setup_sync(payload: SetupSyncInput, request: Request) -> dict:
        archive: SetupStore = request.app.state.setups
        created = 0
        updated = 0
        unchanged = 0
        saved: list[Setup] = []
        for item in payload.setups:
            existing = archive.external(item.external_id)
            setup = archive.upsert_external(item)
            saved.append(setup)
            if existing is None:
                created += 1
            elif setup is existing:  # save() returns the stored object on a no-op
                unchanged += 1
            else:
                updated += 1
        return {
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "setups": saved,
            "total": len(archive.list_setups()),
        }

    @app.post("/api/setups/auto-link", response_model=AutoLinkResult, dependencies=api_deps)
    def setup_auto_link(
        request: Request, dry_run: bool = False
    ) -> AutoLinkResult:
        return auto_link(
            request.app.state.setups,
            request.app.state.store.list_sessions(),
            dry_run=dry_run,
        )

    # -- analysis ----------------------------------------------------------
    @app.get("/api/laps/{lap_id}/coaching", dependencies=api_deps)
    def lap_coaching(lap_id: str, request: Request, reference: str = "") -> dict:
        store: Store = request.app.state.store
        target = store.get_lap(lap_id)
        if target is None:
            raise HTTPException(status_code=404, detail="lap not found")
        if not reference:
            session = store.get_session(target.session_id)
            candidates = [
                lap
                for lap in (session.laps if session else [])
                if lap.id != lap_id and lap.valid and not lap.out_lap and lap.lap_time_ms > 0
            ]
            if not candidates:
                raise HTTPException(status_code=404, detail="no reference lap in session")
            reference = min(candidates, key=lambda lap: lap.lap_time_ms).id
        target_samples = store.get_samples(lap_id)
        reference_samples = store.get_samples(reference)
        if target_samples is None or reference_samples is None:
            raise HTTPException(status_code=404, detail="samples not found")
        return coach(reference_samples, target_samples, lap_id=lap_id, reference_id=reference).model_dump()

    @app.get("/api/engineer/advice", dependencies=api_deps)
    def engineer_hints(
        request: Request, target_laps: int | None = None
    ) -> list[dict]:
        live: LiveSnapshot = request.app.state.recorder.live()
        sessions = request.app.state.store.list_sessions()
        laps = sessions[0].laps if sessions else []
        advice = engineer_advice(
            live,
            laps,
            fuel_per_lap=live.fuel_per_lap_stint or None,
            target_laps=target_laps,
        )
        return [item.model_dump() for item in advice]

    @app.get(
        "/api/sessions/{session_id}/forecast",
        response_model=StintForecast,
        dependencies=api_deps,
    )
    def session_forecast(
        session_id: str,
        request: Request,
        target_laps: int | None = None,
        fuel_l: float | None = None,
        fuel_capacity_l: float | None = None,
        virtual_energy: float | None = None,
    ) -> StintForecast:
        session = request.app.state.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        live: LiveSnapshot = request.app.state.recorder.live()
        same_track = bool(live.track) and live.track.casefold() == session.track.casefold()
        usable = [lap for lap in session.laps if not lap.out_lap and lap.lap_time_ms > 0]
        last = usable[-1] if usable else None
        if fuel_l is None:
            fuel_l = live.fuel_l if same_track and live.connected else (last.fuel_end_l if last else 0.0)
        if fuel_capacity_l is None:
            fuel_capacity_l = live.fuel_capacity_l if same_track and live.connected else 0.0
        if virtual_energy is None:
            virtual_energy = (
                live.virtual_energy if same_track and live.connected else (last.ve_end if last else 0.0)
            )
        return forecast_stint(
            session.laps,
            request.app.state.store.get_samples,
            fuel_l=fuel_l,
            fuel_capacity_l=fuel_capacity_l,
            virtual_energy=virtual_energy,
            target_laps=target_laps,
        )

    @app.get(
        "/api/sessions/{session_id}/report",
        response_model=SessionReport,
        dependencies=api_deps,
    )
    def session_report(session_id: str, request: Request) -> SessionReport:
        session = request.app.state.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        archive: SetupStore = request.app.state.setups
        return build_report(session, archive.list_setups(), archive.links())

    @app.get(
        "/api/sessions/{session_id}/report.md",
        response_class=PlainTextResponse,
        dependencies=api_deps,
    )
    def session_report_markdown(session_id: str, request: Request) -> PlainTextResponse:
        session = request.app.state.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        archive: SetupStore = request.app.state.setups
        report = build_report(session, archive.list_setups(), archive.links())
        return PlainTextResponse(report.markdown, media_type="text/markdown; charset=utf-8")

    @app.post("/api/sessions/{session_id}/report", dependencies=api_deps)
    def session_report_save(session_id: str, request: Request) -> dict:
        session = request.app.state.store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        archive: SetupStore = request.app.state.setups
        report = build_report(session, archive.list_setups(), archive.links())
        folder = request.app.state.config.data_dir / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{session_id}.md"
        path.write_text(report.markdown, encoding="utf-8")
        return {"ok": True, "path": str(path), "markdown": report.markdown}

    @app.get("/api/weather/plan", response_model=WeatherPlan, dependencies=api_deps)
    def weather_plan(
        request: Request,
        session_id: str = "",
        rain: float | None = None,
        wetness: float | None = None,
        track: str = "",
        car: str = "",
    ) -> WeatherPlan:
        store: Store = request.app.state.store
        live: LiveSnapshot = request.app.state.recorder.live()
        session = store.get_session(session_id) if session_id else None
        if session_id and session is None:
            raise HTTPException(status_code=404, detail="session not found")
        sessions = [session] if session else store.list_sessions()
        laps = [lap for item in sessions for lap in item.laps]
        planned_track = track or (session.track if session else "") or live.track
        planned_car = car or (session.car if session else "") or live.car
        return plan_weather(
            laps,
            rain=live.conditions.rain if rain is None else rain,
            wetness=live.conditions.wetness if wetness is None else wetness,
            track=planned_track,
            car=planned_car,
        )

    @app.get("/api/progress", response_model=ProgressHistory, dependencies=api_deps)
    def progress(
        request: Request, track: str = "", car: str = "", wet: bool | None = None
    ) -> ProgressHistory:
        return progress_history(
            request.app.state.store.list_sessions(), track=track, car=car, wet=wet
        )

    @app.get("/api/diagnostics", response_model=Diagnostics, dependencies=api_deps)
    def diagnostics(request: Request) -> Diagnostics:
        cfg: Config = request.app.state.config
        stats = request.app.state.recorder.stats()
        live: LiveSnapshot = request.app.state.recorder.live()
        rest_info = request.app.state.rest.probe()
        source_info = dict(request.app.state.source_info)
        source_info["rest"] = rest_info
        return Diagnostics(
            version=__version__,
            source=request.app.state.source_name,
            source_detail=request.app.state.source_detail,
            game_running=live.connected,
            frames_received=stats["frames_received"],
            laps_captured=stats["laps_captured"],
            sessions_captured=stats["sessions_captured"],
            shared_memory=source_info,
            errors=stats["errors"],
            data_dir=str(cfg.data_dir),
            last_frame_age_s=stats.get("last_frame_age_s"),
            capture_file=stats.get("capture_file", ""),
        )

    # -- websocket ---------------------------------------------------------
    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        cfg: Config = websocket.app.state.config
        if cfg.require_token:
            host = websocket.client.host if websocket.client else ""
            token = websocket.query_params.get("token", "")
            if host not in LOOPBACK and not secrets.compare_digest(token, cfg.token):
                await websocket.close(code=4401)
                return
        await websocket.accept()
        stream_hz = max(1.0, min(60.0, cfg.stream_hz))
        fast_hz = max(1.0, min(60.0, cfg.sample_hz))
        send_fast = fast_hz > stream_hz
        full_interval = 1.0 / stream_hz
        fast_interval = 1.0 / fast_hz if send_fast else full_interval
        loop = asyncio.get_running_loop()
        now = loop.time()
        next_full = now
        next_fast = now if send_fast else float("inf")
        try:
            last_payload = None
            last_fast = None
            while True:
                now = loop.time()
                if now >= next_full:
                    # The recorder caches one serialized snapshot per frame, so
                    # multiple clients do not duplicate CPU work.
                    payload = websocket.app.state.recorder.live_json()
                    if payload != last_payload:
                        await websocket.send_text(payload)
                        last_payload = payload
                    next_full += full_interval
                    if next_full <= now:
                        next_full = now + full_interval
                if send_fast and now >= next_fast:
                    fast = websocket.app.state.recorder.live_fast_json()
                    if fast is not None and fast != last_fast:
                        await websocket.send_text(fast)
                        last_fast = fast
                    next_fast += fast_interval
                    if next_fast <= now:
                        next_fast = now + fast_interval
                # Schedule against an absolute clock. Sleeping a fixed
                # interval after sending would otherwise turn a 2 ms send into
                # a 35 ms frame and silently lower the stream rate.
                delay = min(next_full, next_fast) - loop.time()
                if delay > 0:
                    await asyncio.sleep(delay)
        except (WebSocketDisconnect, RuntimeError):
            return

    return app


def run() -> None:  # pragma: no cover - console entry point
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(description="LMU Laptimer desktop bridge")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--source", choices=["auto", "shmem", "demo", "replay"], default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--no-auth", action="store_true")
    parser.add_argument("--capture", dest="capture", action="store_true", default=None)
    parser.add_argument("--no-capture", dest="capture", action="store_false")
    parser.add_argument("--replay", default=None)
    parser.add_argument("--replay-loop", action="store_true")
    parser.add_argument(
        "--ui", dest="ui", action="store_true", default=None, help="Desktop-Fenster oeffnen (Standard)"
    )
    parser.add_argument("--no-ui", dest="ui", action="store_false", help="ohne Fenster starten")
    parser.add_argument(
        "--voice", dest="voice", action="store_true", default=None, help="Sprachansagen einschalten"
    )
    parser.add_argument("--no-voice", dest="voice", action="store_false", help="ohne Sprachansagen")
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args()

    _enable_precise_timers()
    config = Config.from_env()
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port
    if args.source:
        config.source = args.source
    if args.data_dir:
        config.data_dir = Path(args.data_dir).resolve()
    if args.no_auth:
        config.require_token = False
    if args.capture is not None:
        config.capture = args.capture
    if args.replay:
        config.replay_file = args.replay
        config.source = "replay"
    if args.replay_loop:
        config.replay_loop = True
    if args.ui is not None:
        config.ui = args.ui
    if args.voice is not None:
        config.voice = args.voice

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    config.ensure()
    print()
    print("  " + "=" * 58)
    print(f"   LMU Laptimer Bridge {__version__}")
    print(f"   URL:      {config.base_url}")
    print(f"   Pairing:  http://127.0.0.1:{config.port}/pair")
    print(f"   Engineer: http://127.0.0.1:{config.port}/engineer")
    if config.ui:
        print("   Fenster:  Bridge-Cockpit (Schliessen beendet die Bridge, --no-ui ohne Fenster)")
    if sys.platform == "win32":
        print(f"   Sprache:  {'an' if config.voice else 'aus'} (Flaggen, Tank, Zeiten; --no-voice aus)")
    print(f"   Token:    {config.token}")
    print(f"   Quelle:   {config.source}")
    print(f"   Takt:     {config.sample_hz:.0f} Hz Samples · {config.stream_hz:.0f} Hz Live-Stream")
    if config.source == "demo":
        print("   Demo-Modus: synthetische Runden, LMU nicht noetig")
    print("  " + "=" * 58)
    print()
    app = create_app(config)
    from .ui import run_with_ui, ui_supported

    if config.ui and ui_supported():
        raise SystemExit(run_with_ui(config, app, args.log_level))
    uvicorn.run(app, host=config.host, port=config.port, log_level=args.log_level)
