"""Set up the GolfLeagueIQ tables and security rules in your Supabase project.

    .venv\\Scripts\\python.exe -m golfleagueiq.supabase_setup

Reads SUPABASE_DB_URL from the .env file, creates any missing tables, applies supabase/rls_policies.sql,
then checks that every table is locked. Safe to run again. It does not copy data and does not switch
GolfLeagueIQ over to Supabase (USE_SUPABASE in .env does that).
"""

from __future__ import annotations

import sys

from sqlalchemy import text

from .config import settings
from .db import Base, init_db, make_engine


def main() -> int:
    if not settings.supabase_db_url:
        print("SUPABASE_DB_URL is empty in the .env file. Fill it in first (see the notes in .env).")
        return 1
    engine = make_engine(settings.supabase_db_url)
    print(f"Connecting to {engine.url.host} as {engine.url.username} (password hidden) ...")
    try:
        with engine.connect() as c:
            version = c.execute(text("select version()")).scalar()
    except Exception as exc:  # noqa: BLE001  - explain the common causes in plain words
        print(f"Could not connect: {type(exc).__name__}: {str(exc).splitlines()[0][:300]}")
        if "CERTIFICATE_VERIFY_FAILED" in str(exc):
            print("The secure connection could not be verified. In Supabase open Database > Settings > SSL Configuration,\n"
                  "click 'Download certificate', and save the file in the project's supabase folder. Then run this again.")
        elif "password" in str(exc).lower():
            print("Check the password in SUPABASE_DB_URL (it must replace [YOUR-PASSWORD], with no brackets).")
        return 1
    print(f"Connected: {version.split(',')[0]}")
    init_db(engine)  # tables, then the security rules
    with engine.connect() as c:
        open_tables = c.execute(text("select tablename from pg_tables where schemaname = 'public' and not rowsecurity")).scalars().all()
        ours = c.execute(text("select count(*) from pg_tables where schemaname = 'public'")).scalar()
        policies = c.execute(text("select count(*) from pg_policies where schemaname = 'public'")).scalar()
    missing = sorted(set(Base.metadata.tables) - set(c for c in _tables(engine)))
    print(f"Tables: {ours} ({len(Base.metadata.tables)} expected){'  MISSING: ' + ', '.join(missing) if missing else ''}")
    print(f"Security rules: {policies} read rules; tables left unlocked: {len(open_tables)}")
    if open_tables or missing:
        print("PROBLEM: " + ", ".join(open_tables + missing))
        return 1
    print("Done. Supabase is ready. GolfLeagueIQ still uses this computer's data until USE_SUPABASE=yes in .env.")
    return 0


def _tables(engine) -> list[str]:
    with engine.connect() as c:
        return c.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars().all()


if __name__ == "__main__":
    sys.exit(main())
