from __future__ import annotations

from collections.abc import Iterator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.config import IntelligenceConfig, Settings
from app.core.clock import BusinessClock, ClockState


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_cfg(request: Request) -> IntelligenceConfig:
    return request.app.state.intelligence_config


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def get_clock_state(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> ClockState:
    return BusinessClock(settings, db).state()
