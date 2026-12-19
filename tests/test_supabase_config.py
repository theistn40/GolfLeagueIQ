"""Settings file, database address and security-rules coverage (no network)."""

import os
import re
from pathlib import Path

from golfleagueiq import config
from golfleagueiq.db import Base, RLS_FILE, make_engine, postgres_url


def test_env_file(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# note\nA_ONE=1\nA_EMPTY=\nA_QUOTED=\"x y\"\nA_SET=file\n", encoding="utf-8")
    for k in ("A_ONE", "A_EMPTY", "A_QUOTED"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("A_SET", "shell")
    monkeypatch.delenv("GOLFLEAGUEIQ_NO_ENV_FILE")
    config.load_env_file(f)
    assert (os.getenv("A_ONE"), os.getenv("A_EMPTY"), os.getenv("A_QUOTED"), os.getenv("A_SET")) == ("1", None, "x y", "shell")
    for k in ("A_ONE", "A_QUOTED"):
        monkeypatch.delenv(k)


def test_supabase_address_uses_pg8000_with_tls():
    raw = "postgresql://postgres.abcdefgh:p%40ss@aws-0-us-east-1.pooler.supabase.com:5432/postgres?sslmode=require"
    u = postgres_url(raw)
    assert (u.drivername, u.host, u.username, u.password, u.port, dict(u.query)) == (
        "postgresql+pg8000", "aws-0-us-east-1.pooler.supabase.com", "postgres.abcdefgh", "p@ss", 5432, {})
    eng = make_engine(raw.replace("postgresql://", "postgres://"))
    assert eng.dialect.driver == "pg8000" and "p@ss" not in repr(eng.url)


def test_every_table_is_locked_by_the_rules_file():
    sql = RLS_FILE.read_text(encoding="utf-8")
    assert "for t in select tablename from pg_tables where schemaname = 'public'" in sql  # all tables, present and future
    lists = re.findall(r"foreach t in array array\[(.*?)\]", sql, re.S)
    named = {n.strip(" '\n") for chunk in lists for n in chunk.split(",")} | set(re.findall(r" on public\.([a-z_]+)", sql))
    assert named and named <= set(Base.metadata.tables), named - set(Base.metadata.tables)  # no stale table names
    assert "to anon" not in sql and "for insert" not in sql and "for update" not in sql
