"""Super Administrator, League Administrator powers, email privacy and schedule maintenance."""

import pytest

from golfleagueiq.models import Golfer
from helpers import make_league


@pytest.fixture()
def superadmin(db):
    s = db()
    g = Golfer(first_name="Super", last_name="Admin", email="super@example.com", is_superadmin=True)
    s.add(g)
    s.commit()
    return {"X-User-Id": str(g.id)}


def _league_with_admin(client, superadmin):
    r = client.post("/api/admin/organizations", headers=superadmin, json={
        "name": "Monday Seniors", "plan": "golf_league",
        "administrator": {"email": "Pat@Example.com", "first_name": "Pat", "last_name": "Admin"}})
    assert r.status_code == 200, r.text
    org = r.json()
    return org["id"], {"X-User-Id": str(org["administrator"]["golfer_id"])}


def test_superadmin_appoints_league_admin(client, superadmin, admin):
    oid, pat = _league_with_admin(client, superadmin)
    orgs = client.get("/api/admin/organizations", headers=superadmin).json()
    assert orgs[0]["administrators"][0]["email"] == "pat@example.com"
    # the super admin did not join the league, but can open it
    assert any(o["id"] == oid for o in client.get("/api/organizations", headers=superadmin).json())
    # an existing golfer (matched by email) becomes a second administrator
    r = client.post(f"/api/admin/organizations/{oid}/administrators", headers=superadmin, json={"email": "admin@example.com"})
    assert r.status_code == 200 and "league_admin" in r.json()["roles"]
    # a League Administrator sees only their own league, and cannot grant/revoke League Administrator themselves
    assert [o["id"] for o in client.get("/api/admin/organizations", headers=pat).json()] == [oid]
    m = client.post(f"/api/organizations/{oid}/members", headers=pat, json={"first_name": "A", "last_name": "B"}).json()
    r = client.patch(f"/api/organizations/{oid}/members/{m['golfer_id']}", headers=pat, json={"roles": ["golfer", "league_admin"]})
    assert r.status_code == 403
    assert client.post(f"/api/organizations/{oid}/members", headers=pat,
                       json={"first_name": "C", "last_name": "D", "roles": ["league_admin"]}).status_code == 403
    # revoke
    assert client.delete(f"/api/admin/organizations/{oid}/administrators/{admin['X-User-Id']}", headers=superadmin).status_code == 200
    assert client.get(f"/api/organizations/{oid}/transactions", headers=admin).status_code == 403


def test_league_admin_manages_players_and_email_privacy(client, superadmin):
    oid, pat = _league_with_admin(client, superadmin)
    r = client.post(f"/api/organizations/{oid}/members", headers=pat, json={
        "first_name": "Jo", "last_name": "Player", "email": "jo@example.com", "phone": "555", "handicap_index": 12.3})
    jo = r.json()
    r = client.post(f"/api/organizations/{oid}/members", headers=pat, json={
        "first_name": "Al", "last_name": "Other", "email": "al@example.com"})
    al = r.json()
    jo_h = {"X-User-Id": str(jo["golfer_id"])}
    # players see only their own email; administrators see everyone's
    seen = {m["golfer_id"]: m["email"] for m in client.get(f"/api/organizations/{oid}/members", headers=jo_h).json()}
    assert seen[jo["golfer_id"]] == "jo@example.com" and seen[al["golfer_id"]] is None
    for who in (pat, superadmin):
        seen = {m["golfer_id"]: m["email"] for m in client.get(f"/api/organizations/{oid}/members", headers=who).json()}
        assert seen[al["golfer_id"]] == "al@example.com"
    # players cannot email the league; admins can (no SMTP configured -> address list returned)
    assert client.post(f"/api/organizations/{oid}/email", headers=jo_h, json={"subject": "x", "body": "y"}).status_code == 403
    out = client.post(f"/api/organizations/{oid}/email", headers=pat, json={"subject": "Tee times", "body": "8am"}).json()
    assert out["recipients"] == 3 and "jo@example.com" in out["addresses"] and not out["sent"]
    # assign handicap, edit email, then delete the player
    r = client.patch(f"/api/organizations/{oid}/members/{jo['golfer_id']}", headers=pat,
                     json={"handicap_index": 9.1, "email": "jo2@example.com"})
    assert r.json()["handicap_index"] == 9.1 and r.json()["email"] == "jo2@example.com"
    assert client.patch(f"/api/organizations/{oid}/members/{jo['golfer_id']}", headers=pat,
                        json={"email": "al@example.com"}).status_code == 409
    assert client.delete(f"/api/organizations/{oid}/members/{jo['golfer_id']}", headers=pat).status_code == 200
    ids = [m["golfer_id"] for m in client.get(f"/api/organizations/{oid}/members", headers=pat).json()]
    assert jo["golfer_id"] not in ids
    # super admin can delete a golfer with no history from the whole system
    assert client.delete(f"/api/admin/golfers/{jo['golfer_id']}", headers=superadmin).status_code == 200
    assert client.delete(f"/api/admin/golfers/{al['golfer_id']}", headers=pat).status_code == 403


def test_schedule_create_change_delete(client, superadmin, course_payload):
    oid, pat = _league_with_admin(client, superadmin)
    course = client.post("/api/courses", headers=pat, json=course_payload).json()
    tee = course["tees"][0]["id"]
    season = client.post(f"/api/organizations/{oid}/seasons", headers=pat,
                         json={"name": "2030", "start_date": "2030-04-01", "end_date": "2030-05-31"}).json()
    r = client.post(f"/api/organizations/{oid}/schedules", headers=pat, json={
        "name": "Monday Seniors", "season_id": season["id"], "weekday": 0, "start_time": "08:00",
        "course_id": course["id"], "tee_id": tee, "skip_dates": ["2030-05-27"]}).json()
    assert r["events_created"] == 8  # 9 Mondays in Apr-May 2030 minus Memorial Day
    sid = r["schedule_id"]
    # move the whole schedule to Tuesday 9:30
    out = client.patch(f"/api/schedules/{sid}", headers=pat, json={"weekday": 1, "start_time": "09:30"}).json()
    assert out["dates_updated"] == 8
    evs = client.get(f"/api/organizations/{oid}/events", headers=pat).json()
    assert all(e["start_at"].endswith("09:30:00") for e in evs)
    from datetime import datetime
    assert all(datetime.fromisoformat(e["start_at"]).weekday() == 1 for e in evs)
    # change one date, delete another
    one = evs[0]["id"]
    r = client.patch(f"/api/events/{one}", headers=pat, json={"start_at": "2030-04-03T07:00:00"})
    assert r.status_code == 200 and r.json()["start_at"].startswith("2030-04-03T07:00")
    assert client.delete(f"/api/events/{evs[1]['id']}", headers=pat).status_code == 200
    assert len(client.get(f"/api/organizations/{oid}/events", headers=pat).json()) == 7
    # players cannot change the schedule
    p = client.post(f"/api/organizations/{oid}/members", headers=pat, json={"first_name": "Z", "last_name": "Z"}).json()
    ph = {"X-User-Id": str(p["golfer_id"])}
    assert client.delete(f"/api/events/{one}", headers=ph).status_code == 403
    assert client.patch(f"/api/schedules/{sid}", headers=ph, json={"start_time": "10:00"}).status_code == 403
    # delete the recurring schedule and its remaining future dates
    out = client.delete(f"/api/schedules/{sid}", headers=pat).json()
    assert out["dates_deleted"] == 7
    assert client.get(f"/api/organizations/{oid}/events", headers=pat).json() == []


def test_cannot_delete_played_date(client, admin, course_payload):
    org = {"id": make_league(client, admin, "Lg")}
    course = client.post("/api/courses", json=course_payload, headers=admin).json()
    ev = client.post(f"/api/organizations/{org['id']}/events", headers=admin, json={
        "name": "D", "course_id": course["id"], "tee_id": course["tees"][0]["id"], "start_at": "2030-05-05T08:00:00"}).json()
    client.post(f"/api/events/{ev['id']}/registrations", headers=admin, json={})
    client.post(f"/api/events/{ev['id']}/lock", headers=admin)
    client.post(f"/api/events/{ev['id']}/pairings", headers=admin, json={})
    client.post(f"/api/events/{ev['id']}/start", headers=admin)
    assert client.delete(f"/api/events/{ev['id']}", headers=admin).status_code == 409
    assert client.patch(f"/api/events/{ev['id']}", headers=admin, json={"name": "x"}).status_code == 409


def test_training_slides_for_administrators_only(client, superadmin):
    oid, pat = _league_with_admin(client, superadmin)
    jo = client.post(f"/api/organizations/{oid}/members", headers=pat, json={"first_name": "Jo", "last_name": "Player"}).json()
    player = {"X-User-Id": str(jo["golfer_id"])}
    for who in (pat, superadmin):
        info = client.get("/api/admin/training", headers=who).json()
        assert info["slides"] == 23 and info["deck"] is True
        r = client.get("/api/admin/training/slides/1", headers=who)
        assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
        assert client.get("/api/admin/training/slides/24", headers=who).status_code == 404
        r = client.get("/api/admin/training/deck", headers=who)
        assert r.status_code == 200 and r.content[:2] == b"PK" and "attachment" in r.headers["content-disposition"]
    # players, and anyone not signed in, get nothing
    for path in ("/api/admin/training", "/api/admin/training/slides/1", "/api/admin/training/deck"):
        assert client.get(path, headers=player).status_code == 403
        assert client.get(path).status_code == 401
    # the files are not reachable as static web files either
    assert client.get("/static/../training/slide01.png").status_code == 404
    assert client.get("/static/training/slide01.png").status_code == 404
