import os

os.environ["GOLFLEAGUEIQ_NO_ENV_FILE"] = "1"  # tests never touch the real database or Supabase

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from golfleagueiq.app import create_app
from golfleagueiq.db import Base, get_session
from golfleagueiq.models import Golfer


@pytest.fixture()
def db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(eng, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    yield Session


@pytest.fixture()
def client(db):
    app = create_app()

    def _session():
        s = db()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_session] = _session
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as c:
        yield c


@pytest.fixture()
def admin(db):
    s = db()
    g = Golfer(first_name="League", last_name="Admin", email="admin@example.com", handicap_index=10.0)
    s.add(g)
    s.commit()
    return {"X-User-Id": str(g.id)}


PARS = [4, 4, 3, 5, 4, 4, 3, 4, 5, 4, 4, 3, 5, 4, 4, 3, 4, 5]
SI = [7, 1, 15, 11, 3, 13, 17, 5, 9, 8, 2, 16, 12, 4, 14, 18, 6, 10]


@pytest.fixture()
def course_payload():
    return {
        "facility_name": "Test Links", "region_code": "FL", "city": "Ocala", "course_name": "Main",
        "holes": [{"number": i + 1, "par": PARS[i], "stroke_index": SI[i]} for i in range(18)],
        "tees": [{"name": "White", "course_rating": 72.0, "slope": 113, "par": 72}],
    }
