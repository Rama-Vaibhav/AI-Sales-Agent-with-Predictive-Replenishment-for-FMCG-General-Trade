"""Business clock: the single source of "now" for intelligence, calling windows and stock freshness.

Modes
  snapshot : date = workbook snapshot date (from the active ingestion run), time = real time of day
  today    : real date and time
  fixed    : operator-set date-time (demo clock); changes are audited
The operator override (PUT /api/system/clock) is stored in `system_settings` and takes
precedence over the .env default. The clock never affects DNC.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.audit import audit
from app.core.errors import ValidationFailed
from app.db.models import IngestionRun, SystemSetting
from app.domain.enums import Actor

CLOCK_SETTING_KEY = "business_clock"
VALID_MODES = ("snapshot", "today", "fixed")


@dataclass(frozen=True)
class ClockState:
    mode: str
    source: str  # "env" | "operator_override"
    now: datetime  # timezone-aware, in app timezone
    business_date: date
    snapshot_date: date | None
    timezone: str
    note: str | None = None

    def as_dict(self) -> dict:
        d = asdict(self)
        d["now"] = self.now.isoformat()
        d["business_date"] = self.business_date.isoformat()
        d["snapshot_date"] = self.snapshot_date.isoformat() if self.snapshot_date else None
        return d


def active_ingestion_run(session: Session) -> IngestionRun | None:
    return session.scalars(
        select(IngestionRun).where(IngestionRun.is_active.is_(True)).order_by(IngestionRun.id.desc())
    ).first()


def _parse_fixed(value: str, tz: ZoneInfo) -> datetime:
    try:
        dt = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValidationFailed(f"Invalid fixed datetime '{value}'; use ISO format e.g. 2026-11-20T12:30:00") from exc
    return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)


class BusinessClock:
    def __init__(self, settings: Settings, session: Session, real_now: Callable[[], datetime] | None = None):
        self.settings = settings
        self.session = session
        self.tz = ZoneInfo(settings.app_timezone)
        self._real_now = real_now or (lambda: datetime.now(self.tz))

    def _config(self) -> tuple[str, str | None, str]:
        row = self.session.get(SystemSetting, CLOCK_SETTING_KEY)
        if row is not None and row.value.get("mode"):
            return row.value["mode"], row.value.get("fixed_datetime"), "operator_override"
        return self.settings.business_clock_mode, self.settings.business_clock_fixed_datetime, "env"

    def state(self) -> ClockState:
        mode, fixed, source = self._config()
        real = self._real_now().astimezone(self.tz)
        run = active_ingestion_run(self.session)
        snapshot = run.snapshot_date if run else None
        note = None
        if mode == "fixed":
            if not fixed:
                raise ValidationFailed("Clock mode 'fixed' requires a fixed datetime")
            now = _parse_fixed(fixed, self.tz)
        elif mode == "snapshot":
            if snapshot is None:
                now, note = real, "No workbook ingested yet; using the real date"
            else:
                now = datetime.combine(snapshot, real.timetz())
        elif mode == "today":
            now = real
        else:  # pragma: no cover - guarded by validation
            raise ValidationFailed(f"Unknown clock mode {mode}")
        return ClockState(mode=mode, source=source, now=now, business_date=now.date(),
                          snapshot_date=snapshot, timezone=self.settings.app_timezone, note=note)

    def now(self) -> datetime:
        return self.state().now

    def business_date(self) -> date:
        return self.state().business_date


def set_clock(session: Session, settings: Settings, *, mode: str | None, fixed_datetime: str | None,
              actor: Actor = Actor.OPERATOR) -> bool:
    """Set (or with mode=None, clear) the operator override. Audited. Returns True if it changed."""
    previous = session.get(SystemSetting, CLOCK_SETTING_KEY)
    before = dict(previous.value) if previous else None
    if mode is None:
        if previous is not None:
            session.delete(previous)
        after = None
    else:
        if mode not in VALID_MODES:
            raise ValidationFailed(f"mode must be one of {VALID_MODES}")
        if mode == "fixed":
            if not fixed_datetime:
                raise ValidationFailed("mode 'fixed' requires fixed_datetime")
            _parse_fixed(fixed_datetime, ZoneInfo(settings.app_timezone))
        after = {"mode": mode, "fixed_datetime": fixed_datetime if mode == "fixed" else None}
        if previous is None:
            session.add(SystemSetting(key=CLOCK_SETTING_KEY, value=after))
        else:
            previous.value = after
    audit(session, actor=actor, action="CLOCK_CHANGED", entity_type="system_setting",
          entity_id=CLOCK_SETTING_KEY, payload={"before": before, "after": after})
    return before != after
