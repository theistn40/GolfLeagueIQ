"""Copy GolfLeagueIQ's data from this computer (golfleagueiq.db) to your Supabase project.

    .venv\\Scripts\\python.exe -m golfleagueiq.copy_to_supabase            (Supabase must be empty)
    .venv\\Scripts\\python.exe -m golfleagueiq.copy_to_supabase --replace  (wipe Supabase's copy first)

Everything is copied in one transaction with the same ID numbers, so it either all arrives or nothing does.
The local file is only read, never changed.
"""

from __future__ import annotations

import sys
import time

from sqlalchemy import String, func, select

from .config import ENV_FILE, settings
from .db import Base, init_db, make_engine

LOCAL_DB = ENV_FILE.parent / "golfleagueiq.db"


def copy_all(src, dst, replace: bool = False, report=print) -> dict[str, int]:
    """Copy every table from src to dst; returns the row count per table."""
    from . import models  # noqa: F401  (register tables)

    init_db(dst)
    tables = Base.metadata.sorted_tables  # parents before children
    counts: dict[str, int] = {}
    with src.connect() as s, dst.begin() as d:
        present = sum(d.execute(select(func.count()).select_from(t)).scalar() for t in tables)
        if present:
            if not replace:
                raise RuntimeError(f"Supabase already holds {present} rows. Run again with --replace to overwrite them.")
            if dst.dialect.name == "postgresql":
                d.exec_driver_sql("truncate " + ", ".join(f'public."{t.name}"' for t in tables) + " restart identity cascade")
            else:
                for t in reversed(tables):
                    d.execute(t.delete())
        for t in tables:
            started = time.time()
            rows = [dict(r._mapping) for r in s.execute(select(t))]
            for r in rows:  # PostgreSQL enforces text lengths that SQLite ignores
                for c in t.columns:
                    v = r.get(c.name)
                    if isinstance(c.type, String) and c.type.length and isinstance(v, str) and len(v) > c.type.length:
                        raise RuntimeError(f"{t.name}.{c.name} has a value longer than {c.type.length} characters: {v[:40]}...")
            per = max(1, min(1000, 30000 // max(1, len(t.columns))))  # stay under the driver's parameter limit
            for i in range(0, len(rows), per):
                d.execute(t.insert().values(rows[i:i + per]))
            counts[t.name] = len(rows)
            if rows:
                report(f"  {t.name}: {len(rows)} rows ({time.time() - started:.1f} s)")
        if dst.dialect.name == "postgresql":  # new rows must get numbers after the copied ones
            for t in tables:
                if "id" in t.c and t.c.id.primary_key:
                    d.exec_driver_sql(f"select setval(pg_get_serial_sequence('public.\"{t.name}\"', 'id'), "
                                      f"coalesce(max(id), 1), max(id) is not null) from public.\"{t.name}\"")
    with dst.connect() as d:
        wrong = {t.name: (counts[t.name], n) for t in tables
                 if (n := d.execute(select(func.count()).select_from(t)).scalar()) != counts[t.name]}
    if wrong:
        raise RuntimeError(f"Row counts differ after copying: {wrong}")
    return counts


def main() -> int:
    if not settings.supabase_db_url:
        print("SUPABASE_DB_URL is empty in .env")
        return 1
    if not LOCAL_DB.is_file():
        print(f"No local database at {LOCAL_DB}")
        return 1
    src, dst = make_engine(f"sqlite:///{LOCAL_DB}"), make_engine(settings.supabase_db_url)
    print(f"Copying {LOCAL_DB.name} to {dst.url.host} ...")
    try:
        counts = copy_all(src, dst, replace="--replace" in sys.argv)
    except RuntimeError as exc:
        print(f"Nothing was copied: {exc}")
        return 1
    print(f"Done: {sum(counts.values())} rows in {sum(1 for n in counts.values() if n)} tables, and the counts match.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
