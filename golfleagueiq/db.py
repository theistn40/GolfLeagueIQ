from __future__ import annotations

import ssl
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


SUPABASE_DIR = Path(__file__).resolve().parent.parent / "supabase"
RLS_FILE = SUPABASE_DIR / "rls_policies.sql"


def postgres_url(url: str):
    """Supabase gives postgresql://... ; use the pure-Python pg8000 driver (this PC blocks compiled drivers).
    pg8000 takes no libpq options such as ?sslmode, so those are dropped: TLS is always on (see make_engine)."""
    u = make_url(url)
    return u.set(drivername="postgresql+pg8000", query={})


def tls_context() -> ssl.SSLContext:
    """Verified TLS. Trusts the system's certificates plus Supabase's own, if downloaded into supabase/."""
    ctx = ssl.create_default_context()
    for crt in sorted(SUPABASE_DIR.glob("*.crt")):
        ctx.load_verify_locations(cafile=str(crt))
    return ctx


def make_engine(url: str):
    kwargs, target = {}, url
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    elif url.startswith(("postgres://", "postgresql")):
        target = postgres_url(url.replace("postgres://", "postgresql://", 1))
        kwargs.update(connect_args={"ssl_context": tls_context()}, pool_pre_ping=True, pool_size=5, max_overflow=5,
                      pool_recycle=1800)
    eng = create_engine(target, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _fk_on(dbapi_conn, _):  # enforce foreign keys in SQLite
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
    return eng


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db(bind=None) -> None:
    from . import models  # noqa: F401  (register tables)

    bind = bind or engine
    if bind.dialect.name != "postgresql":
        Base.metadata.create_all(bind=bind)
        return
    # Supabase. A web host may start several copies of the app at once: they take turns, or PostgreSQL
    # refuses the second one's changes ("tuple concurrently updated") and that copy fails to start.
    with bind.connect() as c:
        try:
            c.exec_driver_sql(f"select pg_advisory_lock({STARTUP_LOCK})")
            c.commit()
            Base.metadata.create_all(bind=c)
            c.commit()
            apply_security_rules(c)  # lock every table again, including any new ones
            c.exec_driver_sql(f"select pg_advisory_unlock({STARTUP_LOCK})")
            c.commit()
        except BaseException:
            c.invalidate()  # close this database connection, which also releases the turn
            raise


STARTUP_LOCK = 7240317  # any fixed number; only GolfLeagueIQ's startup uses it


def apply_security_rules(c) -> None:
    raw = c.connection.driver_connection
    raw.execute_simple(RLS_FILE.read_text(encoding="utf-8"))
    raw.commit()  # an earlier statement may have opened a transaction: save, or the rules are rolled back


def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
