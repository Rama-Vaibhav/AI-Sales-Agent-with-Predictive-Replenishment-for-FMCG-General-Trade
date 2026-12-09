"""Intelligence run manager: decides when predictions and next best actions must be recomputed and runs
them in order (replenishment first, then NBA, which depends on it). Triggers: startup, manual, clock change,
order confirmed, call events, and auto-refresh when stored results no longer match the clock or config
(for example, a calling window opened since the last run).
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.config import IntelligenceConfig
from app.core.clock import ClockState
from app.domain.enums import Actor, RunTrigger
from app.intelligence.nba_runs import nba_is_stale, run_nba
from app.intelligence.replenishment_runs import replenishment_is_stale, run_replenishment

__all__ = ["refresh", "refresh_nba", "ensure_current", "replenishment_is_stale", "nba_is_stale"]

log = logging.getLogger("app.intelligence")


def refresh(session: Session, clock: ClockState, cfg: IntelligenceConfig, *, trigger: RunTrigger,
            retailer_id: str | None = None, actor: Actor = Actor.SYSTEM) -> dict:
    """Replenishment first, then the next-best-action run that depends on it."""
    rep = run_replenishment(session, clock, cfg, trigger=trigger, retailer_id=retailer_id, actor=actor)
    nba = run_nba(session, clock, cfg, trigger=trigger, retailer_id=retailer_id, actor=actor)
    return {"replenishment_run_id": rep.run.run_id, "replenishment_counts": rep.run.counts,
            "nba_run_id": nba.run.run_id, "nba_counts": nba.run.counts}


def refresh_nba(session: Session, clock: ClockState, cfg: IntelligenceConfig, *, trigger: RunTrigger,
                retailer_id: str | None = None, actor: Actor = Actor.SYSTEM) -> dict:
    """Contact events (callback, complaint, decline, DNC) change actions but not predictions."""
    nba = run_nba(session, clock, cfg, trigger=trigger, retailer_id=retailer_id, actor=actor)
    return {"nba_run_id": nba.run.run_id, "nba_counts": nba.run.counts}


def ensure_current(session: Session, clock: ClockState, cfg: IntelligenceConfig) -> dict | None:
    """Recompute whatever no longer matches the business clock or the rule set."""
    reason = replenishment_is_stale(session, clock, cfg)
    if reason is not None:
        log.info("Intelligence refresh: %s", reason)
        out = refresh(session, clock, cfg, trigger=RunTrigger.AUTO_REFRESH)
        out["reason"] = reason
        return out
    reason = nba_is_stale(session, clock, cfg)
    if reason is not None:
        log.info("NBA refresh: %s", reason)
        out = refresh_nba(session, clock, cfg, trigger=RunTrigger.AUTO_REFRESH)
        out["reason"] = reason
        return out
    return None
