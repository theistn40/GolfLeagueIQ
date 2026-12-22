"""Correcting approved scores, signing up as a twosome to foursome, assigning players to groups, and shotgun
starting holes chosen on the schedule."""

from datetime import datetime, timedelta

import pytest

from golfleagueiq.engine.pairings import shotgun_from_plan
from golfleagueiq.models import AuditLog, Event, EventRegistration, Notification
from helpers import make_league


def user(gid):
    return {"X-User-Id": str(gid)}


@pytest.fixture()
def league(client, admin, course_payload):
    oid = make_league(client, admin, "Round League")
    course = client.post("/api/courses", headers=admin, json=course_payload).json()
    ids = [client.post(f"/api/organizations/{oid}/members", headers=admin, json={
        "first_name": f"P{i}", "last_name": "Golfer", "email": f"p{i}@example.com", "handicap_index": 5.0 + i * 2}).json()["golfer_id"]
        for i in range(9)]
    start = (datetime.now() + timedelta(days=3)).replace(hour=8, minute=0, second=0, microsecond=0)

    def event(**extra):
        r = client.post(f"/api/organizations/{oid}/events", headers=admin, json={
            "name": "Day", "course_id": course["id"], "tee_id": course["tees"][0]["id"], "start_at": start.isoformat(), **extra})
        assert r.status_code == 200, r.text
        return r.json()["id"]
    return {"oid": oid, "ids": ids, "event": event, "course": course, "pars": [h["par"] for h in course["holes"]]}


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def groups_of(client, admin, e):
    by = {}
    for r in ok(client.get(f"/api/events/{e}", headers=admin))["registrations"]:
        if r["status"] == "confirmed" and r["play_with"]:
            by.setdefault(r["play_with"], set()).add(r["golfer_id"])
    return by


# ---------------- signing up as a group ----------------

@pytest.mark.parametrize("size", [2, 3, 4])
def test_sign_up_as_twosome_threesome_foursome(client, admin, league, db, size):
    e, ids = league["event"](), league["ids"]
    r = ok(client.post(f"/api/events/{e}/group-signup", headers=user(ids[0]), json={"golfer_ids": ids[1:size]}))
    assert r["added"] == ids[1:size]
    assert list(groups_of(client, admin, e).values()) == [set(ids[:size])]
    with db() as s:  # the others are told
        told = {n.golfer_id for n in s.query(Notification).filter(Notification.subject.like("You're signed up%"))}
    assert told == set(ids[1:size])


def test_group_sign_up_limits(client, admin, league):
    e, (a, b, c, d, f, *_), = league["event"](max_players=5), league["ids"]
    post = lambda who, others: client.post(f"/api/events/{e}/group-signup", headers=user(who), json={"golfer_ids": others})  # noqa: E731
    assert post(a, [b, c, d, f]).status_code == 422 and post(a, []).status_code == 422 and post(a, [a]).status_code == 400
    ok(client.post(f"/api/events/{e}/registrations", headers=user(b), json={"in_skins": False}))
    assert ok(post(a, [b, c]))["added"] == [c]  # b was already signed up and keeps his own choices
    regs = {r["golfer_id"]: r for r in ok(client.get(f"/api/events/{e}", headers=admin))["registrations"]}
    assert not regs[b]["in_skins"]
    r = post(d, [c])
    assert r.status_code == 409 and "already in a group" in r.json()["detail"]
    r = post(d, [f, league["ids"][5]])  # two places left for three players: nobody is signed up
    assert r.status_code == 409 and "Only 2 places left" in r.json()["detail"]
    assert len([r for r in ok(client.get(f"/api/events/{e}", headers=admin))["registrations"] if r["status"] == "confirmed"]) == 3
    ok(post(d, [f]))
    # an outsider can't be signed up
    other = league["event"]()
    assert client.post(f"/api/events/{other}/group-signup", headers=user(a), json={"golfer_ids": [99999]}).status_code == 400


def test_group_sign_up_closes_with_sign_up(client, admin, league, db):
    e, (a, b, *_) = league["event"](), league["ids"]
    with db() as s:
        s.get(Event, e).registration_deadline = datetime.now() - timedelta(hours=1)
        s.commit()
    assert client.post(f"/api/events/{e}/group-signup", headers=user(a), json={"golfer_ids": [b]}).status_code == 409


def test_leaving_a_group_keeps_the_others_together(client, admin, league):
    e, (a, b, c, d, f, *_) = league["event"](), league["ids"]
    ok(client.post(f"/api/events/{e}/group-signup", headers=user(a), json={"golfer_ids": [b, c]}))
    ok(client.put(f"/api/events/{e}/my-playing-group", headers=user(a), json={"golfer_ids": []}))
    assert list(groups_of(client, admin, e).values()) == [{b, c}]
    # the player who left starts another group: it never mixes with the first one
    for g in (d, f):
        ok(client.post(f"/api/events/{e}/registrations", headers=user(g), json={}))
    ok(client.put(f"/api/events/{e}/my-playing-group", headers=user(a), json={"golfer_ids": [d, f]}))
    assert sorted(groups_of(client, admin, e).values(), key=len) == [{b, c}, {a, d, f}]


# ---------------- the administrator assigns groups ----------------

def test_admin_builds_groups_before_pairings(client, admin, league):
    e, (a, b, c, d, f, *_) = league["event"](), league["ids"]
    ok(client.post(f"/api/events/{e}/group-signup", headers=user(a), json={"golfer_ids": [b]}))
    ok(client.post(f"/api/events/{e}/group-signup", headers=user(c), json={"golfer_ids": [d]}))
    ok(client.post(f"/api/events/{e}/registrations", headers=user(f), json={}))
    move = lambda ids, to, who=admin: client.put(f"/api/events/{e}/assign-group", headers=who, json={"golfer_ids": ids, "to": to})  # noqa: E731
    key = next(k for k, g in groups_of(client, admin, e).items() if a in g)
    assert move([f], key, user(a)).status_code == 403
    assert move([f], "new").status_code == 400 and move([f], "nope").status_code == 404
    ok(move([c, d], key))  # a twosome into a twosome
    assert groups_of(client, admin, e) == {key: {a, b, c, d}}
    assert move([f], key).status_code == 409  # full
    ok(move([d], "none"))
    ok(move([f], key))  # an individual
    ok(client.post(f"/api/events/{e}/lock", headers=admin))
    ps = ok(client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "random"}))
    assert any({a, b, c, f} <= set(p["golfer_ids"]) for p in ps)


def test_admin_moves_players_between_pairings(client, admin, league):
    e, ids = league["event"](start_type="shotgun"), league["ids"]
    ok(client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": ids}))
    ok(client.post(f"/api/events/{e}/lock", headers=admin))
    ok(client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "similar"}))  # three groups of 3
    move = lambda who, to: client.put(f"/api/events/{e}/assign-group", headers=admin, json={"golfer_ids": who, "to": to})  # noqa: E731
    ev = ok(move([ids[0]], "2"))
    assert [set(p["golfer_ids"]) for p in ev["pairings"]] == [set(ids[1:3]), {ids[0], *ids[3:6]}, set(ids[6:])]
    assert ev["pairings"][0]["scorekeeper_id"] in ids[1:3]
    assert move(ids[1:3], "2").status_code == 409 and move([ids[0]], "none").status_code == 404
    ev = ok(move(ids[1:3], "new"))  # the emptied group goes; a new one gets the first open hole
    assert [(p["group"], p["starting_hole"], len(p["golfer_ids"])) for p in ev["pairings"]] == [(2, 2, 4), (3, 3, 3), (4, 1, 2)]
    everyone = sorted(g for p in ev["pairings"] for g in p["golfer_ids"])
    assert everyone == sorted(ids)
    ok(client.post(f"/api/events/{e}/start", headers=admin))
    assert move([ids[0]], "3").status_code == 409  # play has started


# ---------------- schedule: shotgun holes and game ----------------

def test_shotgun_plan():
    start = datetime(2027, 1, 1, 9)
    at = lambda n, plan, holes=18: [(a.starting_hole, a.starting_label) for a in shotgun_from_plan([[i] for i in range(n)], start, plan, holes)]  # noqa: E731
    assert at(3, [10, 1, 10]) == [(10, "10A"), (1, "1"), (10, "10B")]
    assert at(4, [1, 3]) == [(1, "1"), (3, "3"), (2, "2"), (4, "4")]  # extra groups: next open holes
    assert at(2, [12, 5], 9) == [(1, "1"), (5, "5")]  # a hole the course does not have
    many = at(20, [1, 2])
    assert sorted(h for h, _ in many) == sorted([*range(1, 19), 1, 2]) and len({label for _, label in many}) == 20


def test_schedule_with_shotgun_holes_and_game(client, admin, league):
    oid, c, ids = league["oid"], league["course"], league["ids"]
    d0 = datetime.now().date() + timedelta(days=1)
    season = ok(client.post(f"/api/organizations/{oid}/seasons", headers=admin, json={
        "name": "S", "start_date": d0.isoformat(), "end_date": (d0 + timedelta(days=20)).isoformat()}))["id"]
    body = {"name": "Weekly", "season_id": season, "weekday": d0.weekday(), "start_time": "09:00", "course_id": c["id"],
            "tee_id": c["tees"][0]["id"], "start_type": "shotgun", "start_holes": [10, 1, 14],
            "competitions": [{"competition_type": "stableford", "is_money_game": True}]}
    assert client.post(f"/api/organizations/{oid}/schedules", headers=admin, json={**body, "start_holes": [19]}).status_code == 400
    r = ok(client.post(f"/api/organizations/{oid}/schedules", headers=admin, json=body))
    assert r["events_created"] == 3
    rows = ok(client.get(f"/api/organizations/{oid}/events", headers=admin))
    assert all(x["start_type"] == "shotgun" and x["games"] == ["stableford"] for x in rows)
    e = r["event_ids"][1]
    ok(client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": ids}))
    ok(client.post(f"/api/events/{e}/lock", headers=admin))
    ok(client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "similar"}))
    holes = lambda: [p["starting_hole"] for p in ok(client.get(f"/api/events/{e}", headers=admin))["pairings"]]  # noqa: E731
    assert holes() == [10, 1, 14]
    # switching to tee times and back returns to the planned holes; the admin can still change one
    ok(client.put(f"/api/events/{e}/start-type", headers=admin, json={"start_type": "tee_times"}))
    assert holes() == [1, 1, 1]
    ok(client.put(f"/api/events/{e}/start-type", headers=admin, json={"start_type": "shotgun"}))
    ok(client.put(f"/api/events/{e}/pairings/2/start", headers=admin, json={"hole": 5}))
    assert holes() == [10, 5, 14]
    # a date with tee times keeps no holes
    t = league["event"](start_holes=[4, 5])
    assert ok(client.get(f"/api/events/{t}", headers=admin))["start_holes"] is None


# ---------------- correcting approved scores: replay of the Test League 1 round of 12/21/26 ----------------

PAR = [4, 3, 5, 4, 4, 5, 4, 3, 4, 5, 4, 4, 3, 4, 3, 4, 5, 4]
CARDS = [[4, 3, 5, 3, 3, 5, 4, 2, 4, 5, 4, 4, 5, 4, 4, 6, 6, 4], [4, 3, 5, 5, 4, 6, 4, 5, 6, 6, 3, 4, 2, 4, 4, 6, 5, 6],
         [4, 3, 5, 4, 5, 5, 4, 4, 4, 6, 5, 5, 4, 4, 4, 4, 5, 5], [6, 2, 4, 5, 4, 6, 5, 3, 3, 5, 4, 5, 4, 6, 4, 4, 5, 6]]


@pytest.fixture()
def approved(client, admin, course_payload, league, db):
    for h, p in zip(course_payload["holes"], PAR):
        h["par"] = p
    course = ok(client.post("/api/courses", headers=admin, json={**course_payload, "facility_name": "Replay Links"}))
    e = league["event"](course_id=course["id"], tee_id=course["tees"][0]["id"])
    four = league["ids"][:4]
    ok(client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": four}))
    ok(client.post(f"/api/events/{e}/lock", headers=admin))
    with db() as s:
        for r in s.query(EventRegistration).filter_by(event_id=e):
            r.quota = 0
        s.commit()
    ok(client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "similar"}))
    ok(client.post(f"/api/events/{e}/start", headers=admin))
    ok(client.put(f"/api/events/{e}/scores", headers=admin, json={"scores": [
        {"golfer_id": g, "hole": i + 1, "gross": x} for g, card in zip(four, CARDS) for i, x in enumerate(card)]}))
    ok(client.post(f"/api/events/{e}/calculate", headers=admin))
    ok(client.post(f"/api/events/{e}/approve", headers=admin))
    return e, four


def money(client, admin, e):
    return {r["golfer_id"]: (r["game_cents"], r["skins_cents"]) for r in ok(client.get(f"/api/events/{e}/payouts", headers=admin))}


def test_change_approved_scores(client, admin, approved, db):
    e, (blakely, moore, morris, theis) = approved
    # the live league's approved payouts, to the cent
    assert money(client, admin, e) == {blakely: (2000, 750), theis: (1000, 750), moore: (1000, 500)}
    put = lambda scores, who=admin: client.put(f"/api/events/{e}/approved-scores", headers=who, json={"scores": scores})  # noqa: E731
    fix = [{"golfer_id": morris, "hole": 4, "gross": 3}]  # ties the birdie on 4: that skin is cut
    assert put(fix, user(morris)).status_code == 403
    assert client.put(f"/api/events/{e}/scores", headers=user(morris), json={"scores": fix}).status_code == 409  # still closed to phones
    assert put([{"golfer_id": morris, "hole": 19, "gross": 3}]).status_code == 400
    assert put([{"golfer_id": morris, "hole": 4, "gross": 30}]).status_code == 400
    assert put([{"golfer_id": 99999, "hole": 4, "gross": 3}]).status_code == 400
    assert put([{"golfer_id": morris, "hole": 4, "gross": 4}]).json()["changes"] == []  # nothing changed
    r = ok(put([*fix, {"golfer_id": moore, "hole": 1, "gross": 4}]))
    assert [(c["golfer_id"], c["hole"], c["old"], c["new"]) for c in r["changes"]] == [(morris, 4, 4, 3)]
    after = money(client, admin, e)
    assert sum(a + b for a, b in after.values()) == 6000
    assert after[blakely] == (2000, 572) or after[blakely] == (2000, 571)  # 2 of 7 skins
    assert {p["golfer_id"] for p in r["payout_changes"]} == {blakely, moore, theis}
    ev = ok(client.get(f"/api/events/{e}", headers=admin))
    assert ev["status"] == "approved"
    assert all(p["approved"] for p in ok(client.get(f"/api/events/{e}/payouts", headers=admin)))
    with db() as s:
        log = s.query(AuditLog).filter_by(action="correct_scores").one()
        assert log.details["changes"][0]["old"] == 4 and log.details["changes"][0]["new"] == 3
    # and back: exactly the first result again
    ok(put([{"golfer_id": morris, "hole": 4, "gross": 4}]))
    assert money(client, admin, e) == {blakely: (2000, 750), theis: (1000, 750), moore: (1000, 500)}
    # closing uses the corrected scores; after that they are final
    ok(put([{"golfer_id": theis, "hole": 1, "gross": 5}]))
    ok(client.post(f"/api/events/{e}/close", headers=admin))
    assert put(fix).status_code == 409
    stats = {r["name"]: r for r in ok(client.get(f"/api/organizations/{ev['organization_id']}/statistics", headers=admin))}
    assert stats["P3 Golfer"]["low_gross"] == 80