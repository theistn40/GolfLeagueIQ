"""Copying the local database: everything arrives with the same ID numbers, or nothing does."""

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.pool import StaticPool

from golfleagueiq.copy_to_supabase import copy_all
from golfleagueiq.db import Base


def engine():
    return create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


def test_copy_everything(client, admin, course_payload, db):
    oid = client.post("/api/organizations", headers=admin, json={"name": "Copy League", "plan": "golf_group"}).json()["id"]
    for i in range(3):
        client.post(f"/api/organizations/{oid}/members", headers=admin, json={"first_name": f"P{i}", "last_name": "X", "email": f"p{i}@example.com"})
    client.post("/api/courses", headers=admin, json=course_payload)
    client.post(f"/api/organizations/{oid}/messages", headers=admin, json={"body": "hello"})
    src = db.kw["bind"]
    dst = engine()
    counts = copy_all(src, dst, report=lambda *_: None)
    assert counts["organizations"] == 1 and counts["golfers"] == 4 and counts["course_holes"] == 18
    with src.connect() as a, dst.connect() as b:
        for t in Base.metadata.sorted_tables:
            assert a.execute(select(func.count()).select_from(t)).scalar() == b.execute(select(func.count()).select_from(t)).scalar(), t.name
        assert sorted(a.execute(select(Base.metadata.tables["golfers"].c.id)).scalars()) == sorted(b.execute(select(Base.metadata.tables["golfers"].c.id)).scalars())
    with pytest.raises(RuntimeError, match="--replace"):
        copy_all(src, dst, report=lambda *_: None)
    assert copy_all(src, dst, replace=True, report=lambda *_: None) == counts
