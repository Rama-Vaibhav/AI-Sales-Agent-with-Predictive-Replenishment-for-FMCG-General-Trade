"""FastAPI application factory.

Run:  uv run uvicorn app.main:create_app --factory --reload   (from the backend/ folder)
      `uvicorn app.main:app` works too.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.db import models as _models  # noqa: F401  (registers tables; `import app.db.models` would bind `app` to the package)
from app.api.routers import (
    analytics,
    calls,
    catalog,
    dashboard,
    exceptions,
    intelligence,
    orders,
    retailers,
    system,
    voice,
)
from app.config import Settings, load_intelligence_config
from app.conversation.orchestrator import Orchestrator
from app.core.clock import BusinessClock, active_ingestion_run
from app.core.errors import install_error_handling
from app.db.base import Base
from app.db.session import make_engine, make_session_factory
from app.domain.enums import Actor
from app.ingestion.loader import ingest_workbook
from app.intelligence import manager
from app.services.catalog import sync_aliases
from app.voice.service import VoiceService

log = logging.getLogger("app")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    logging.basicConfig(level=settings.log_level.upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_intelligence_config(settings.intelligence_config_file)
    engine = make_engine(settings.resolved_database_url)
    Base.metadata.create_all(engine)
    session_factory = make_session_factory(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.startup_ingestion_error = None
        if settings.auto_ingest_on_startup:
            try:
                summary = ingest_workbook(session_factory, settings, cfg, actor=Actor.SYSTEM)
                log.info("Startup ingestion: %s", summary.message)
            except Exception as exc:  # reported on /api/health, never swallowed silently
                log.error("Startup ingestion failed: %s", exc)
                app.state.startup_ingestion_error = str(exc)
        app.state.startup_intelligence_error = None
        try:
            with session_factory() as session:
                if active_ingestion_run(session) is not None:
                    log.info("Product aliases: %s", sync_aliases(session))
                    refreshed = manager.ensure_current(session, BusinessClock(settings, session).state(), cfg)
                    if refreshed:
                        log.info("Startup intelligence refresh: %s", refreshed.get("reason"))
        except Exception as exc:  # reported on /api/health
            log.exception("Startup intelligence run failed")
            app.state.startup_intelligence_error = str(exc)
        status = settings.provider_status()
        log.info("LLM provider: %s | voice provider: %s",
                 status["llm"]["effective"], status["voice"]["effective"])
        yield
        engine.dispose()

    app = FastAPI(
        title="Marico Intelligent Sales Agent: Predictive Replenishment Platform",
        version="1.0.0",
        description="Prototype on synthetic data. Calls are simulated; no real telephony is used.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.intelligence_config = cfg
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.orchestrator = Orchestrator(settings, cfg, engine, session_factory)
    app.state.voice = VoiceService(settings)

    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=False,
                       allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Correlation-ID"])
    install_error_handling(app)
    for r in (system.router, retailers.router, catalog.router, intelligence.router, orders.router,
              exceptions.router, calls.router, voice.router, analytics.router, dashboard.router):
        app.include_router(r, prefix="/api")
    return app


def __getattr__(name: str):
    # Built on first access, so `uvicorn app.main:app` works and importing this module still builds nothing
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
