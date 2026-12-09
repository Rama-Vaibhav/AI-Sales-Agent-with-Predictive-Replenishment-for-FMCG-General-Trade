"""Engine and session factory.

SQLite is configured per the SQLAlchemy-recommended recipe: the driver's implicit
transaction handling is disabled and BEGIN is emitted explicitly, so the begin mode can be
chosen per engine. Write-critical paths (order confirmation) bind to
`engine.execution_options(sqlite_begin_mode="IMMEDIATE")`, taking the write lock up front.
"""
from __future__ import annotations

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker


def make_engine(url: str, echo: bool = False) -> Engine:
    is_sqlite = url.startswith("sqlite")
    engine = create_engine(
        url,
        echo=echo,
        connect_args={"check_same_thread": False, "timeout": 10} if is_sqlite else {},
    )
    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _sqlite_connect(dbapi_conn, _record):  # pragma: no cover - driver hook
            dbapi_conn.isolation_level = None
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=10000")
            cur.close()

        @event.listens_for(engine, "begin")
        def _sqlite_begin(conn):  # pragma: no cover - driver hook
            mode = conn.get_execution_options().get("sqlite_begin_mode", "DEFERRED")
            if mode not in {"DEFERRED", "IMMEDIATE", "EXCLUSIVE"}:
                raise ValueError(f"bad sqlite_begin_mode {mode}")
            conn.exec_driver_sql(f"BEGIN {mode}")

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
