"""Phone scoring links, course corrections and weekly schedule limits."""

import pytest
from fastapi.testclient import TestClient

from golfleagueiq.api import play as play_api


@pytest.fixture()
def league(client, admin, course_payload):
    """A league with eight golfers, a course and one playing date."""
    oid = client.post("/api/organizations", headers=admin, json={"name": "Test League", "plan": "golf_group"}).json()["id"]
    for i in range(7):
        client.post(f"/api/organizations/{oid}/members", headers=admin, json={"first_name": f"P{i}", "last_name": "Layer", "handicap_index": i + 5.0})
    course_payload["tees"].append({"name": "Gold", "course_rating": 69.0, "slope": 110, "par": 72})
    course = client.post("/api/courses", headers=admin, json=course_payload).json()
    ids = [m["golfer_id"] for m in client.get(f"/api/organizations/{oid}/members", headers=admin).json()]
    return {"oid": oid, "course": course, "ids": ids}


def new_event(client, admin, league, upto="live", start="2030-05-04T08:00:00"):
    c = league["course"]
    e = client.post(f"/api/organizations/{league['oid']}/events", headers=admin, json={
        "name": "Day", "course_id": c["id"], "tee_id": c["tees"][0]["id"], "start_at": start}).json()["id"]
    if upto != "open":
        client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": league["ids"]})
        assert client.post(f"/api/events/{e}/lock", headers=admin).status_code == 200
        assert client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "random", "seed": 1}).status_code == 200
    if upto == "live":
        assert client.post(f"/api/events/{e}/start", headers=admin).status_code == 200
    return e


def links(client, admin, e, renew=False):
    r = client.post(f"/api/events/{e}/scoring-links", headers=admin, json={"renew": renew})
    assert r.status_code == 200, r.text
    return [{"X-Score-Link": g["path"].split("/")[-1]} for g in r.json()["groups"]]


def test_a_link_scores_its_own_group_only(client, admin, league):
    e = new_event(client, admin, league)
    one, two = links(client, admin, e)
    assert links(client, admin, e) == [one, two]  # showing the codes again does not change them
    mine = [c["golfer_id"] for c in client.get("/api/play", headers=one).json()["cards"]]
    theirs = [c["golfer_id"] for c in client.get("/api/play", headers=two).json()["cards"]]
    assert not set(mine) & set(theirs)

    def put(link, scorer, golfer):
        return client.put("/api/play/scores", headers={**link, "X-Scorer": str(scorer)}, json={"scores": [{"golfer_id": golfer, "hole": 1, "gross": 4}]})
    assert put(one, mine[0], mine[1]).json()["applied"] == 1
    assert put(one, mine[0], theirs[0]).status_code == 403  # someone else's group
    assert put(one, theirs[0], mine[1]).status_code == 403  # scorer is not in this group
    cards = {c["golfer_id"]: c for c in client.get("/api/play", headers=one).json()["cards"]}
    assert cards[mine[1]]["holes"][0]["gross"] == 4
    assert client.get("/api/play/leaderboard", headers=one).status_code == 200


def test_links_end_with_new_codes_or_new_pairings(client, admin, league):
    e = new_event(client, admin, league, upto="locked")
    old = links(client, admin, e)[0]
    assert client.get("/api/play", headers=old).json()["event"]["status"] == "locked"
    scorer = str(client.get("/api/play", headers=old).json()["cards"][0]["golfer_id"])
    early = client.put("/api/play/scores", headers={**old, "X-Scorer": scorer}, json={"scores": [{"golfer_id": int(scorer), "hole": 1, "gross": 4}]})
    assert early.status_code == 409  # play has not started
    renewed = links(client, admin, e, renew=True)[0]
    assert client.get("/api/play", headers=old).status_code == 410
    client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "random", "seed": 2})
    assert client.get("/api/play", headers=renewed).status_code == 410
    assert client.get("/api/play", headers={"X-Score-Link": "guess"}).status_code == 410


def test_a_link_gives_no_other_access_and_players_cannot_make_links(client, admin, league):
    e = new_event(client, admin, league)
    link = links(client, admin, e)[0]
    for path in (f"/api/organizations/{league['oid']}/members", f"/api/events/{e}", "/api/me"):
        assert client.get(path, headers=link).status_code == 401
    player = next(str(i) for i in league["ids"] if str(i) != admin["X-User-Id"])
    assert client.post(f"/api/events/{e}/scoring-links", headers={"X-User-Id": player}, json={}).status_code == 403


def test_id_sign_in_is_refused_from_other_devices(client, admin, league):
    e = new_event(client, admin, league)
    link = links(client, admin, e)[0]
    phone = TestClient(client.app, base_url="http://192.168.1.20:8000", client=("192.168.1.77", 5000))
    assert phone.get("/api/me", headers=admin).status_code == 403
    assert phone.post("/api/golfers", json={"first_name": "A", "last_name": "B", "email": "a@example.com"}).status_code == 403
    assert phone.get("/api/play", headers=link).status_code == 200
    other_name = TestClient(client.app, base_url="http://evil.example:8000", client=("127.0.0.1", 5000))
    assert other_name.get("/api/me", headers=admin).status_code == 403
    # another website open in the same browser gets no permission to read the API
    r = client.get("/api/me", headers={**admin, "Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_codes_need_an_address_phones_can_reach(client, admin, league, monkeypatch):
    e = new_event(client, admin, league)
    local = client.post(f"/api/events/{e}/scoring-links", headers=admin, json={}).json()
    assert local["address"] is None and local["groups"][0]["qr"] is None
    monkeypatch.setattr(play_api, "settings", type("S", (), {"public_url": "http://192.168.1.20:8000/"}))
    g = client.post(f"/api/events/{e}/scoring-links", headers=admin, json={}).json()["groups"][0]
    assert g["url"].startswith("http://192.168.1.20:8000/play/") and g["qr"]["path"].startswith("M")
    m = client.get(g["path"] + "/app.webmanifest").json()
    assert m["start_url"] == g["path"]


# ---------------- course editing ----------------

def put_course(client, who, course, **changes):
    body = {"facility_name": course["facility"], "course_name": course["name"], "city": course["city"], "region_code": course["region_code"],
            "holes": [dict(h) for h in course["holes"]], "tees": [dict(t) for t in course["tees"]]}
    body.update(changes)
    return client.put(f"/api/courses/{course['id']}", headers=who, json=body)


def slope(course, value):
    return [{**course["tees"][0], "slope": value}, *course["tees"][1:]]


def test_edit_before_play_changes_the_course_in_place(client, admin, league):
    c = league["course"]
    e = new_event(client, admin, league, upto="locked")
    r = put_course(client, admin, c, facility_name="Renamed Links", tees=slope(c, 140)).json()
    assert (r["id"], r["facility"], r["tees"][0]["slope"], r["new_revision"]) == (c["id"], "Renamed Links", 140, False)
    assert r["dates_reopened"] == 1  # handicaps were based on the old slope
    d = client.get(f"/api/events/{e}", headers=admin).json()
    assert d["status"] == "registration_open" and d["pairings"] == []


def test_edit_after_play_keeps_the_old_round(client, admin, league):
    c = league["course"]
    played = new_event(client, admin, league)
    upcoming = new_event(client, admin, league, upto="locked", start="2030-06-01T08:00:00")
    holes = [dict(h) for h in c["holes"]]
    holes[0]["par"] = 5
    r = put_course(client, admin, c, holes=holes, tees=slope(c, 140)).json()
    assert r["new_revision"] and r["revision"] == 2 and r["id"] != c["id"]
    old, new = (client.get(f"/api/events/{x}", headers=admin).json() for x in (played, upcoming))
    assert (old["course"]["id"], old["tee"]["slope"], old["status"]) == (c["id"], 113, "live")
    assert (new["course"]["id"], new["tee"]["slope"], new["status"]) == (r["id"], 140, "registration_open")
    assert client.get(f"/api/events/{played}/my-group", headers=admin).json()["cards"][0]["holes"][0]["par"] == 4
    assert [x["id"] for x in client.get("/api/courses", headers=admin).json()] == [r["id"]]  # the old one is not offered
    assert put_course(client, admin, c).status_code == 409


def test_edit_names_or_add_a_tee_after_play_needs_no_new_version(client, admin, league):
    c = league["course"]
    new_event(client, admin, league)
    r = put_course(client, admin, c, course_name="Old Course", tees=[*c["tees"], {"name": "Blue", "course_rating": 73.0, "slope": 130, "par": 72}]).json()
    assert r["id"] == c["id"] and r["name"] == "Old Course" and len(r["tees"]) == 3


def test_edit_limits(client, admin, league, db):
    c = league["course"]
    new_event(client, admin, league, upto="open")
    assert put_course(client, admin, c, tees=c["tees"][1:]).status_code == 409  # tee is in use
    assert put_course(client, admin, c, tees=c["tees"][:1]).status_code == 200  # unused tee can go
    bad = [dict(h) for h in c["holes"]]
    bad[0]["stroke_index"] = bad[1]["stroke_index"]
    assert put_course(client, admin, c, holes=bad).status_code == 422
    # an administrator of another league cannot change a course this league plays
    from golfleagueiq.models import Golfer
    s = db()
    g = Golfer(first_name="O", last_name="Ther")
    s.add(g)
    s.commit()
    other = {"X-User-Id": str(g.id)}
    assert put_course(client, other, c).status_code == 403
    client.post("/api/organizations", headers=other, json={"name": "Other League", "plan": "golf_group"})
    assert put_course(client, other, c).status_code == 403


# ---------------- weekly schedule ----------------

def test_moving_the_weekday_stays_inside_the_season(client, admin, league):
    oid, c = league["oid"], league["course"]
    season = client.post(f"/api/organizations/{oid}/seasons", headers=admin, json={"name": "June", "start_date": "2032-06-01", "end_date": "2032-06-30"}).json()["id"]
    sid = client.post(f"/api/organizations/{oid}/schedules", headers=admin, json={"name": "Weekly", "season_id": season, "weekday": 2,
                      "start_time": "08:00", "course_id": c["id"], "tee_id": c["tees"][0]["id"]}).json()["schedule_id"]

    def dates():
        return [e["start_at"][5:10] for e in client.get(f"/api/organizations/{oid}/events", headers=admin).json()]
    assert dates() == ["06-02", "06-09", "06-16", "06-23", "06-30"]
    r = client.patch(f"/api/schedules/{sid}", headers=admin, json={"weekday": 3})
    assert r.status_code == 409 and r.json()["detail"]["confirm"] == "remove_outside_season" and "Jun 30" in r.json()["detail"]["message"]
    assert dates()[-1] == "06-30"  # nothing changes until it is confirmed
    assert client.get(f"/api/organizations/{oid}/schedules", headers=admin).json()[0]["weekday"] == 2
    r = client.patch(f"/api/schedules/{sid}", headers=admin, json={"weekday": 3, "remove_outside_season": True}).json()
    assert (r["dates_updated"], r["dates_removed"]) == (4, 1)
    assert dates() == ["06-03", "06-10", "06-17", "06-24"]
    assert client.patch(f"/api/schedules/{sid}", headers=admin, json={"start_time": "09:00"}).json()["dates_updated"] == 4
