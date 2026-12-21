"""Each golfer plays their own tees: set on the roster, chosen at sign-up, changed in live scoring."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, inspect

from golfleagueiq.db import add_missing_columns
from golfleagueiq.models import Event
from helpers import make_league


@pytest.fixture()
def league(client, admin, course_payload):
    oid = make_league(client, admin, "Tee League", "golf_group")
    course_payload["tees"] = [
        {"name": "White", "course_rating": 70.0, "slope": 113, "par": 72},
        {"name": "Blue", "course_rating": 74.5, "slope": 131, "par": 72},
    ]
    course = client.post("/api/courses", headers=admin, json=course_payload).json()
    tees = {t["name"]: t["id"] for t in course["tees"]}
    ids = []
    for i in range(4):
        m = client.post(f"/api/organizations/{oid}/members", headers=admin, json={
            "first_name": f"T{i}", "last_name": "Golfer", "email": f"t{i}@example.com", "handicap_index": 10.0}).json()
        ids.append(m["golfer_id"])
    return {"oid": oid, "course": course, "tees": tees, "ids": ids}


def new_event(client, admin, league, start, tee="White"):
    return client.post(f"/api/organizations/{league['oid']}/events", headers=admin, json={
        "name": "Day", "course_id": league["course"]["id"], "tee_id": league["tees"][tee], "start_at": start}).json()["id"]


def user(gid):
    return {"X-User-Id": str(gid)}


def regs(client, admin, e):
    return {r["golfer_id"]: r for r in client.get(f"/api/events/{e}", headers=admin).json()["registrations"]}


def test_roster_tees_follow_the_golfer_to_each_date(client, admin, league):
    oid, (a, b, c, _) = league["oid"], league["ids"]
    e = new_event(client, admin, league, "2030-05-04T08:00:00")
    assert client.get(f"/api/organizations/{oid}/tee-names", headers=admin).json() == ["Blue", "White"]  # longest first
    # the roster's tee box: administrators set it, players cannot
    assert client.patch(f"/api/organizations/{oid}/members/{a}", headers=user(a), json={"tee_name": "Blue"}).status_code == 403
    r = client.patch(f"/api/organizations/{oid}/members/{a}", headers=admin, json={"tee_name": "Blue"})
    assert r.status_code == 200 and r.json()["tee_name"] == "Blue"
    # Sign Up shows each golfer the tees they would play: their roster tees, else the date's
    page = client.get(f"/api/organizations/{oid}/signup", headers=user(a)).json()["dates"][0]
    assert page["my_tee_id"] == league["tees"]["Blue"] and [t["name"] for t in page["tees"]] == ["Blue", "White"]
    assert client.get(f"/api/organizations/{oid}/signup", headers=user(b)).json()["dates"][0]["my_tee_id"] == league["tees"]["White"]
    # a signs up on their roster tees; b picks Blue at sign-up; c gets the date's tees
    client.post(f"/api/events/{e}/registrations", headers=user(a), json={})
    client.post(f"/api/events/{e}/registrations", headers=user(b), json={"tee_id": league["tees"]["Blue"]})
    client.post(f"/api/events/{e}/registrations", headers=user(c), json={})
    field = regs(client, admin, e)
    assert (field[a]["tee"], field[b]["tee"], field[c]["tee"]) == ("Blue", "Blue", "White")
    # tees from another course are refused
    assert client.post(f"/api/events/{e}/registrations", headers=user(league["ids"][3]), json={"tee_id": 999999}).status_code == 400
    # locking works out each golfer's course handicap on their own tees: index 10 is 10 on White, 14 on Blue
    client.post(f"/api/events/{e}/lock", headers=admin)
    field = regs(client, admin, e)
    assert (field[a]["course_handicap"], field[c]["course_handicap"]) == (14, 8)  # White rates 2 under par
    # a roster change after locking does not move the locked date (its handicaps were worked out on those tees)
    client.patch(f"/api/organizations/{oid}/members/{c}", headers=admin, json={"tee_name": "Blue"})
    assert (regs(client, admin, e)[c]["tee"], regs(client, admin, e)[c]["course_handicap"]) == ("White", 8)


def test_players_change_their_tees_while_sign_up_is_open(client, admin, league):
    a, b = league["ids"][:2]
    later = new_event(client, admin, league, "2030-05-04T08:00:00")
    soon = new_event(client, admin, league, (datetime.now() + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:00"))
    blue, white = league["tees"]["Blue"], league["tees"]["White"]
    client.post(f"/api/events/{later}/registrations", headers=user(a), json={})
    r = client.put(f"/api/events/{later}/registrations/{a}/tee", headers=user(a), json={"tee_id": blue})
    assert r.status_code == 200 and r.json()["tee"] == "Blue"
    # a player cannot change someone else's tees
    client.post(f"/api/events/{later}/registrations", headers=user(b), json={})
    assert client.put(f"/api/events/{later}/registrations/{b}/tee", headers=user(a), json={"tee_id": blue}).status_code == 403
    # after sign-up closes only an administrator can change them
    client.post(f"/api/events/{soon}/registrations", headers=admin, json={"golfer_ids": [a]})
    assert client.put(f"/api/events/{soon}/registrations/{a}/tee", headers=user(a), json={"tee_id": blue}).status_code == 409
    assert client.put(f"/api/events/{soon}/registrations/{a}/tee", headers=admin, json={"tee_id": blue}).status_code == 200
    # empty goes back to the roster tees, or the date's tees
    assert client.put(f"/api/events/{soon}/registrations/{a}/tee", headers=admin, json={"tee_id": None}).json()["tee_id"] == white


def test_administrator_changes_tees_in_live_scoring(client, admin, league, db):
    a, b = league["ids"][:2]
    e = new_event(client, admin, league, "2030-05-04T08:00:00")
    client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": [a, b]})
    for step, body in (("lock", None), ("pairings", {"mode": "random", "seed": 1}), ("start", None)):
        assert client.post(f"/api/events/{e}/{step}", headers=admin, json=body).status_code == 200
    group = client.get(f"/api/events/{e}/my-group", headers=admin).json()
    assert [t["name"] for t in group["tees"]] == ["Blue", "White"]
    card = next(c for c in group["cards"] if c["golfer_id"] == a)
    assert (card["tee"], card["playing_handicap"]) == ("White", 8)
    # moving to Blue during play works out a new handicap: more strokes on the scorecard
    r = client.put(f"/api/events/{e}/registrations/{a}/tee", headers=admin, json={"tee_id": league["tees"]["Blue"]})
    assert r.status_code == 200 and (r.json()["tee"], r.json()["playing_handicap"]) == ("Blue", 14)
    card = next(c for c in client.get(f"/api/events/{e}/my-group", headers=admin).json()["cards"] if c["golfer_id"] == a)
    assert card["tee"] == "Blue" and sum(h["strokes"] for h in card["holes"]) == 14
    assert regs(client, admin, e)[a]["quota"] is not None  # quota and division stay as locked
    # a player cannot change tees once handicaps are locked
    assert client.put(f"/api/events/{e}/registrations/{a}/tee", headers=user(a), json={"tee_id": league["tees"]["White"]}).status_code in (403, 409)
    # once results are calculated, tees are fixed
    s = db()
    s.get(Event, e).status = "calculated"
    s.commit()
    assert client.put(f"/api/events/{e}/registrations/{a}/tee", headers=admin, json={"tee_id": league["tees"]["White"]}).status_code == 409


def test_removing_a_golfers_tees_from_the_course(client, admin, league, course_payload):
    a = league["ids"][0]
    e = new_event(client, admin, league, "2030-05-04T08:00:00")
    client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": [a], "tee_id": league["tees"]["Blue"]})
    assert regs(client, admin, e)[a]["tee"] == "Blue"
    white = next(t for t in course_payload["tees"] if t["name"] == "White")
    body = {**course_payload, "tees": [{**white, "id": league["tees"]["White"]}]}
    r = client.put(f"/api/courses/{league['course']['id']}", headers=admin, json=body)
    assert r.status_code == 200, r.text
    assert regs(client, admin, e)[a]["tee"] == "White"  # back to the date's tees


def test_new_columns_are_added_to_an_existing_database(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as c:  # a roster table from before golfers had tees
        c.exec_driver_sql("CREATE TABLE organization_memberships (id INTEGER PRIMARY KEY, organization_id INTEGER, golfer_id INTEGER)")
        added = add_missing_columns(c)
    assert "organization_memberships.tee_name" in added
    assert "tee_name" in {col["name"] for col in inspect(eng).get_columns("organization_memberships")}
    with eng.begin() as c:
        assert add_missing_columns(c) == []  # safe to run again
