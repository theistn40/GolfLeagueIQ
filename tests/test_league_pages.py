"""Info, Sign Up, Substitutes, Messages, Photos, Scores, Prizes, Statistics and email sign-in."""

import io
from datetime import datetime, timedelta

import pytest
from PIL import Image

from golfleagueiq.models import Golfer
from helpers import make_league


@pytest.fixture()
def league(client, admin, course_payload):
    oid = make_league(client, admin, "Test League", "golf_group")
    for i in range(7):
        client.post(f"/api/organizations/{oid}/members", headers=admin, json={
            "first_name": f"P{i}", "last_name": "Layer", "email": f"p{i}@example.com", "handicap_index": i + 5.0})
    course = client.post("/api/courses", headers=admin, json=course_payload).json()
    members = client.get(f"/api/organizations/{oid}/members", headers=admin).json()
    players = [m["golfer_id"] for m in members if str(m["golfer_id"]) != admin["X-User-Id"]]
    return {"oid": oid, "course": course, "ids": [m["golfer_id"] for m in members], "players": players}


def as_user(gid):
    return {"X-User-Id": str(gid)}


def new_event(client, admin, league, start, name="Day"):
    c = league["course"]
    return client.post(f"/api/organizations/{league['oid']}/events", headers=admin, json={
        "name": name, "course_id": c["id"], "tee_id": c["tees"][0]["id"], "start_at": start}).json()["id"]


def play(client, admin, league, start, extra, name="Day", upto="close"):
    """A finished round: golfer number k scores par + extra[k] on every hole."""
    e = new_event(client, admin, league, start, name)
    client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": league["ids"]})
    for step, body in (("lock", None), ("pairings", {"mode": "random", "seed": 1}), ("start", None)):
        assert client.post(f"/api/events/{e}/{step}", headers=admin, json=body).status_code == 200
    from tests.conftest import PARS
    scores = [{"golfer_id": g, "hole": h + 1, "gross": PARS[h] + extra[k]} for k, g in enumerate(league["ids"]) for h in range(18)]
    assert client.put(f"/api/events/{e}/scores", headers=admin, json={"scores": scores}).status_code == 200
    steps = {"live": [], "calculate": ["calculate"], "close": ["calculate", "approve", "close"]}[upto]
    for step in steps:
        r = client.post(f"/api/events/{e}/{step}", headers=admin)
        assert r.status_code == 200, (step, r.text)
    return e


def test_info_latest_round_low_scores_and_dougie(client, admin, league):
    play(client, admin, league, "2030-05-04T08:00:00", [0, 1, 2, 3, 4, 5, 6, 7], "Week 1")
    play(client, admin, league, "2030-05-11T08:00:00", [1, 0, 3, 2, 9, 5, 9, 0], "Week 2")
    info = client.get(f"/api/organizations/{league['oid']}/info", headers=as_user(league["players"][0])).json()
    assert info["latest"]["event"]["name"] == "Week 2" and info["latest"]["rows"][0]["gross"] == 72
    lows = [(r["golfer_id"], r["gross"]) for r in info["low_scores"]]
    ids = league["ids"]
    assert lows[:3] == [(ids[0], 72), (ids[1], 72), (ids[7], 72)] and [g for _, g in lows] == sorted(g for _, g in lows)
    assert len(lows) == 8  # one line per player: their best round
    assert info["dougie"]["gross"] == 72 + 9 * 18 and len(info["dougie"]["names"]) == 2 and info["dougie"]["event"]["name"] == "Week 2"
    # a round still being played shows as the latest, but the Dougie stays with the last finished round
    play(client, admin, league, "2030-05-18T08:00:00", [0] * 8, "Week 3", upto="live")
    info = client.get(f"/api/organizations/{league['oid']}/info", headers=admin).json()
    assert info["latest"]["event"]["name"] == "Week 3" and info["dougie"]["event"]["name"] == "Week 2"


def test_scores_prizes_and_statistics(client, admin, league):
    e = play(client, admin, league, "2030-05-04T08:00:00", [0, 1, 2, 3, 4, 5, 6, 7])
    s = client.get(f"/api/events/{e}/scores", headers=as_user(league["players"][0])).json()
    assert len(s["holes"]) == 18 and len(s["rows"]) == 8 and s["rows"][0]["holes"][0] == 4
    stats = client.get(f"/api/organizations/{league['oid']}/statistics", headers=admin).json()
    assert len(stats) == 8 and stats[0]["low_gross"] == 72 and stats[0]["pars"] == 18 and stats[-1]["doubles"] == 18
    prizes = client.get(f"/api/organizations/{league['oid']}/prizes", headers=admin).json()
    assert set(prizes) == {"dates", "totals"}


def test_sign_up_closes_at_noon_the_day_before(client, admin, league):
    player = as_user(league["players"][0])
    later = new_event(client, admin, league, "2030-05-04T08:00:00")
    soon = new_event(client, admin, league, (datetime.now() + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:00"))
    assert client.post(f"/api/events/{later}/registrations", headers=player, json={}).status_code == 200
    assert client.delete(f"/api/events/{later}/registrations/{league['players'][0]}", headers=player).status_code == 200
    r = client.post(f"/api/events/{soon}/registrations", headers=player, json={})
    assert r.status_code == 409 and "12:00 PM" in r.text
    assert client.post(f"/api/events/{soon}/registrations", headers=admin, json={"golfer_ids": [league["players"][0]]}).status_code == 200
    assert client.delete(f"/api/events/{soon}/registrations/{league['players'][0]}", headers=player).status_code == 409
    page = client.get(f"/api/organizations/{league['oid']}/signup", headers=player).json()
    assert [d["id"] for d in page["dates"]] == [soon] and page["later"] == 1
    assert page["dates"][0]["open"] is False and page["dates"][0]["mine"] == "confirmed"
    deadline = datetime.fromisoformat(page["dates"][0]["deadline"])
    assert (deadline.hour, deadline.minute) == (12, 0)


def test_administrators_sign_up_roster_players_after_sign_up_closes(client, admin, league, db):
    oid, players = league["oid"], league["players"]
    player = as_user(players[0])
    soon = new_event(client, admin, league, (datetime.now() + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:00"))
    # the Sign Up page gives administrators the roster and the field; players get neither
    page = client.get(f"/api/organizations/{oid}/signup", headers=player).json()
    assert page["admin"] is False and "roster" not in page and "entries" not in page["dates"][0]
    page = client.get(f"/api/organizations/{oid}/signup", headers=admin).json()
    assert page["admin"] is True and len(page["roster"]) == 8 and page["dates"][0]["open"] is False
    # a player cannot sign up someone else
    assert client.post(f"/api/events/{soon}/registrations", headers=player, json={"golfer_ids": [players[1]]}).status_code == 403
    # sign-up is closed, but the administrator signs up four players, locks and makes pairings: one group of four
    assert client.post(f"/api/events/{soon}/registrations", headers=admin, json={"golfer_ids": players[:4]}).status_code == 200
    assert client.post(f"/api/events/{soon}/lock", headers=admin).status_code == 200
    assert client.post(f"/api/events/{soon}/pairings", headers=admin, json={"mode": "random", "seed": 1}).status_code == 200
    # after locking, a late player gets a handicap and quota and a new group with the next tee time
    r = client.post(f"/api/events/{soon}/registrations", headers=admin, json={"golfer_ids": [players[4]]})
    assert r.status_code == 200 and r.json()[0]["status"] == "confirmed"
    d = client.get(f"/api/events/{soon}", headers=admin).json()
    late = next(x for x in d["registrations"] if x["golfer_id"] == players[4])
    assert late["playing_handicap"] is not None and late["quota"] is not None and d["status"] == "locked"
    groups = sorted(d["pairings"], key=lambda p: p["group"])
    assert [len(p["golfer_ids"]) for p in groups] == [4, 1] and groups[1]["golfer_ids"] == [players[4]]
    # the next late player fills the smallest group
    client.post(f"/api/events/{soon}/registrations", headers=admin, json={"golfer_ids": [players[5]]})
    groups = sorted(client.get(f"/api/events/{soon}", headers=admin).json()["pairings"], key=lambda p: p["group"])
    assert groups[1]["golfer_ids"] == [players[4], players[5]]
    # the Super Administrator can too, without being a member of the league
    s = db()
    boss = Golfer(first_name="Super", last_name="Admin", email="boss@example.com", is_superadmin=True)
    s.add(boss)
    s.commit()
    assert client.post(f"/api/events/{soon}/registrations", headers=as_user(boss.id), json={"golfer_ids": [players[6]]}).status_code == 200
    # removing a player after locking takes them out of their group
    assert client.delete(f"/api/events/{soon}/registrations/{players[4]}", headers=admin).status_code == 200
    d = client.get(f"/api/events/{soon}", headers=admin).json()
    grouped = [g for p in d["pairings"] for g in p["golfer_ids"]]
    assert players[4] not in grouped and players[6] in grouped and len(grouped) == 6
    # once play starts the field is fixed
    assert client.post(f"/api/events/{soon}/start", headers=admin).status_code == 200
    assert client.post(f"/api/events/{soon}/registrations", headers=admin, json={"golfer_ids": [players[4]]}).status_code == 409
    assert client.delete(f"/api/events/{soon}/registrations/{players[5]}", headers=admin).status_code == 409


@pytest.mark.parametrize("locked", [False, True])
def test_substitute_takes_the_spot(client, admin, league, locked):
    oid, (a, b, sub_id) = league["oid"], league["players"][:3]
    client.patch(f"/api/organizations/{oid}/members/{sub_id}", headers=admin, json={"status": "guest"})
    e = new_event(client, admin, league, "2030-05-04T08:00:00")
    client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": [g for g in league["ids"] if g != sub_id]})
    if locked:
        client.post(f"/api/events/{e}/lock", headers=admin)
        client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "random", "seed": 1})
    assert client.post(f"/api/events/{e}/substitute-request", headers=as_user(sub_id), json={}).status_code == 400  # not signed up
    assert client.post(f"/api/events/{e}/substitute-request", headers=as_user(a), json={"note": "Away"}).status_code == 200
    assert client.post(f"/api/events/{e}/substitute-request", headers=as_user(a), json={}).status_code == 409
    page = client.get(f"/api/organizations/{oid}/substitutes", headers=as_user(sub_id)).json()
    assert [s["golfer_id"] for s in page["substitutes"]] == [sub_id] and page["substitutes"][0]["phone"] is None
    req = page["requests"][0]
    assert (req["status"], req["note"]) == ("open", "Away")
    assert client.post(f"/api/substitute-requests/{req['id']}/fill", headers=as_user(b), json={}).status_code == 409  # already playing
    assert client.post(f"/api/substitute-requests/{req['id']}/fill", headers=as_user(sub_id), json={}).json()["ok"]
    assert client.post(f"/api/substitute-requests/{req['id']}/fill", headers=as_user(sub_id), json={}).status_code == 409
    d = client.get(f"/api/events/{e}", headers=admin).json()
    status = {r["golfer_id"]: r["status"] for r in d["registrations"]}
    assert status[sub_id] == "confirmed" and status[a] in ("cancelled", "withdrawn")
    if locked:
        grouped = [g for p in d["pairings"] for g in p["golfer_ids"]]
        assert sub_id in grouped and a not in grouped and d["status"] == "locked"
        assert next(r for r in d["registrations"] if r["golfer_id"] == sub_id)["playing_handicap"] is not None
    notes = client.get(f"/api/organizations/{oid}/messages", headers=as_user(a)).json()["notices"]
    assert any("Substitute found" in n["subject"] for n in notes)


def test_messages(client, admin, league):
    oid, (a, b) = league["oid"], league["players"][:2]
    assert client.post(f"/api/organizations/{oid}/messages", headers=as_user(a), json={"body": "Who has a ride?"}).status_code == 200
    assert client.post(f"/api/organizations/{oid}/messages", headers=as_user(a), json={"body": ""}).status_code == 422
    posts = client.get(f"/api/organizations/{oid}/messages", headers=as_user(b)).json()["posts"]
    assert posts[0]["body"] == "Who has a ride?" and posts[0]["can_delete"] is False
    assert client.delete(f"/api/messages/{posts[0]['id']}", headers=as_user(b)).status_code == 403
    assert client.delete(f"/api/messages/{posts[0]['id']}", headers=admin).status_code == 200


def test_photos(client, admin, league, db):
    oid, a = league["oid"], league["players"][0]
    png = io.BytesIO()
    Image.new("RGB", (2400, 1200), "green").save(png, "PNG")
    r = client.post(f"/api/organizations/{oid}/photos", headers=as_user(a), files={"file": ("hole.png", png.getvalue(), "image/png")},
                    data={"caption": "Hole 7"})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert client.post(f"/api/organizations/{oid}/photos", headers=as_user(a), files={"file": ("x.txt", b"hello", "text/plain")}).status_code == 400
    photos = client.get(f"/api/organizations/{oid}/photos", headers=as_user(league["players"][1])).json()
    assert photos[0]["caption"] == "Hole 7" and photos[0]["can_delete"] is False
    full = client.get(f"/api/photos/{pid}", headers=as_user(a))
    assert full.headers["content-type"] == "image/jpeg" and Image.open(io.BytesIO(full.content)).size == (1600, 800)
    assert Image.open(io.BytesIO(client.get(f"/api/photos/{pid}?thumb=1", headers=as_user(a)).content)).size == (480, 240)
    s = db()
    outsider = Golfer(first_name="Out", last_name="Sider")
    s.add(outsider)
    s.commit()
    assert client.get(f"/api/photos/{pid}", headers=as_user(outsider.id)).status_code == 403
    assert client.delete(f"/api/photos/{pid}", headers=as_user(a)).status_code == 200


def test_sign_in_by_email(client, admin, league):
    r = client.post("/api/dev/sign-in", json={"who": "P0@Example.com"}).json()
    assert r["name"] == "P0 Layer"
    assert client.post("/api/dev/sign-in", json={"who": admin["X-User-Id"]}).json()["id"] == int(admin["X-User-Id"])
    assert client.post("/api/dev/sign-in", json={"who": "nobody@example.com"}).status_code == 404
