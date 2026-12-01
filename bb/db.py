"""Engine/session management. SQLite uses BEGIN IMMEDIATE so writers are serialised (no lost updates)."""
from __future__ import annotations
from contextlib import contextmanager
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.pool import StaticPool
from .config import get_settings

_engine: Engine | None = None
_factory: sessionmaker | None = None


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        kwargs: dict = {"connect_args": {"check_same_thread": False, "timeout": 30}}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
        eng = create_engine(url, **kwargs)

        @event.listens_for(eng, "connect")
        def _on_connect(dbapi_conn, _):
            dbapi_conn.isolation_level = None  # we control BEGIN ourselves
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            try:
                cur.execute("PRAGMA journal_mode=WAL")
            except Exception:
                pass
            cur.close()

        @event.listens_for(eng, "begin")
        def _on_begin(conn):
            conn.exec_driver_sql("BEGIN IMMEDIATE")

        return eng
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def init_db(url: str | None = None, create_schema: bool | None = None) -> Engine:
    global _engine, _factory
    s = get_settings()
    _engine = make_engine(url or s.database_url)
    _factory = sessionmaker(_engine, expire_on_commit=False, future=True)
    if create_schema if create_schema is not None else s.auto_create_schema:
        from .models import Base
        Base.metadata.create_all(_engine)
    return _engine


def get_factory() -> sessionmaker:
    if _factory is None:
        init_db()
    return _factory  # type: ignore[return-value]


@contextmanager
def session_scope():
    sess: Session = get_factory()()
    try:
        yield sess
        sess.commit()
    except Exception:
        sess.rollback()
        raise
    finally:
        sess.close()
