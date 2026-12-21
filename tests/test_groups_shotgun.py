"""Players form groups of up to four at sign-up; shotgun starting holes; the leaderboard's field to par."""

from datetime import datetime, timedelta

import pytest

from golfleagueiq.engine.pairings import make_groups, shotgun_labels
from helpers import make_league


def user(gid):
    return {"X-User-Id": str(gid)}


@pytest.fixture()
def league(client, admin, course_payload):
    oid = make_league(client, admin, "Group League")
    course = client.post("/api/courses", headers=admin, json=course_payload).json()
    ids = []
    for i in range(9):
        m = client.post(f"/api/organizations/{oid}/members", headers=admin, json={
            "first_name": f"P{i}", "last_name": "Golfer", "email": f"p{i}@example.com", "handicap_index": 5.0 + i * 2}).json()
        ids.append(m["golfer_id"])
    start = (datetime.now() + timedelta(days=3)).replace(hour=8, minute=0, second=0, microsecond=0)
    e = client.post(f"/api/organizations/{oid}/events", headers=admin, json={
        "name": "Day", "course_id": course["id"], "tee_id": course["tees"][0]["id"], "start_at": start.isoformat()}).json()["id"]
    for g in ids:
        assert client.post(f"/api/events/{e}/registrations", headers=user(g), json={}).status_code == 200
    return {"oid": oid, "ids": ids, "event": e, "holes": len(course["holes"])}


def group_of(client, oid, e, gid):
    page = next(d for d in client.get(f"/api/organizations/{oid}/signup", headers=user(gid)).json()["dates"] if d["id"] == e)
    key = page["my_group"]
    return page, sorted(x["golfer_id"] for x in page["field"] if key and x["group"] == key)


def test_requested_groups_stay_together_in_pairings():
    players = {i: float(i) for i in range(1, 11)}
    for mode in ("random", "similar", "balanced"):
        for seed in range(5):
            groups = make_groups(players, mode, 4, seed, together=[[1, 10, 5], [2, 9]])
            assert sorted(p for g in groups for p in g) == list(range(1, 11)) and all(len(g) <= 4 for g in groups)
            assert any({1, 10, 5} <= set(g) for g in groups) and any({2, 9} <= set(g) for g in groups)
    # without requests nothing changes
    assert make_groups(players, "similar", 4) == [[1, 2, 3, 4], [5, 6, 7], [8, 9, 10]]
    assert shotgun_labels({1: 1, 2: 1, 3: 10}) == {1: "1A", 2: "1B", 3: "10"}


def test_players_form_groups_of_up_to_four(client, admin, league):
    oid, e, (a, b, c, d, f, *_rest) = league["oid"], league["event"], league["ids"]
    assert client.put(f"/api/events/{e}/my-playing-group", headers=user(a), json={"golfer_ids": [b, c]}).status_code == 200
    page, members = group_of(client, oid, e, b)
    assert members == sorted([a, b, c]) and page["can_group"]
    # someone already in a group can't be taken into another; a group is at most four
    r = client.put(f"/api/events/{e}/my-playing-group", headers=user(d), json={"golfer_ids": [b]})
    assert r.status_code == 409 and "already in another group" in r.json()["detail"]
    assert client.put(f"/api/events/{e}/my-playing-group", headers=user(d), json={"golfer_ids": [f, *_rest[:3]]}).status_code == 422
    # anyone in the group can change it: b swaps c for d
    assert client.put(f"/api/events/{e}/my-playing-group", headers=user(b), json={"golfer_ids": [a, d]}).status_code == 200
    assert group_of(client, oid, e, a)[1] == sorted([a, b, d]) and group_of(client, oid, e, c)[1] == []
    # leaving, and cancelling: a player left alone is no longer in a group
    client.put(f"/api/events/{e}/my-playing-group", headers=user(d), json={"golfer_ids": []})
    client.delete(f"/api/events/{e}/registrations/{b}", headers=user(b))
    assert group_of(client, oid, e, a)[1] == []


def test_pairings_keep_groups_together_and_lock_them(client, admin, league):
    oid, e, (a, b, c, d, *_rest) = league["oid"], league["event"], league["ids"]
    client.put(f"/api/events/{e}/my-playing-group", headers=user(a), json={"golfer_ids": [b, c, d]})
    client.post(f"/api/events/{e}/lock", headers=admin)
    r = client.put(f"/api/events/{e}/my-playing-group", headers=user(a), json={"golfer_ids": []})
    assert r.status_code == 409  # groups are fixed once the field is locked
    for mode in ("random", "balanced", "similar"):
        groups = client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": mode}).json()
        assert any(set(g["golfer_ids"]) == {a, b, c, d} for g in groups)
    # the Sign Up pop-up shows the pairings once they are made
    page, _ = group_of(client, oid, e, a)
    assert len(page["pairings"]) == 3 and not page["can_group"]


def test_shotgun_starting_holes(client, admin, league):
    e = league["event"]
    client.post(f"/api/events/{e}/lock", headers=admin)
    client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "similar"})
    assert client.put(f"/api/events/{e}/pairings/2/start", headers=admin, json={"hole": 5}).status_code == 409  # tee times
    ev = client.put(f"/api/events/{e}/start-type", headers=admin, json={"start_type": "shotgun"}).json()
    assert ev["start_type"] == "shotgun" and [p["starting_hole"] for p in ev["pairings"]] == [1, 2, 3]
    assert client.put(f"/api/events/{e}/pairings/2/start", headers=admin, json={"hole": league["holes"] + 1}).status_code == 400
    ev = client.put(f"/api/events/{e}/pairings/2/start", headers=admin, json={"hole": 10}).json()
    assert [(p["starting_hole"], p["label"]) for p in ev["pairings"]] == [(1, "1"), (10, "10"), (3, "3")]
    ev = client.put(f"/api/events/{e}/pairings/3/start", headers=admin, json={"hole": 10}).json()
    assert [p["label"] for p in ev["pairings"]] == ["1", "10A", "10B"]
    # players can't move groups; Live Scoring gets the group's starting hole
    player = ev["pairings"][1]["golfer_ids"][0]
    assert client.put(f"/api/events/{e}/pairings/2/start", headers=user(player), json={"hole": 4}).status_code == 403
    client.post(f"/api/events/{e}/start", headers=admin)
    card = client.get(f"/api/events/{e}/my-group", headers=user(player)).json()
    assert (card["group"], card["starting_hole"], card["label"], card["shotgun"]) == (2, 10, "10A", True)
    # back to tee times: everyone starts on hole 1
    ev = client.put(f"/api/events/{e}/start-type", headers=admin, json={"start_type": "tee_times"}).json()
    assert {p["starting_hole"] for p in ev["pairings"]} == {1}


def test_leaderboard_lists_the_field_to_par(client, admin, league):
    e, ids = league["event"], league["ids"]
    client.post(f"/api/events/{e}/lock", headers=admin)
    client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "similar"})
    client.post(f"/api/events/{e}/start", headers=admin)
    card = client.get(f"/api/events/{e}/scorecard/{ids[0]}", headers=admin).json()
    par = [h["par"] for h in card["holes"]]
    scores = [{"golfer_id": ids[0], "hole": 1, "gross": par[0] - 1}, {"golfer_id": ids[0], "hole": 2, "gross": par[1]},
              {"golfer_id": ids[1], "hole": 1, "gross": par[0] + 2}]
    assert client.put(f"/api/events/{e}/scores", headers=admin, json={"scores": scores}).status_code == 200
    field = client.get(f"/api/events/{e}/leaderboard", headers=user(ids[5])).json()["field"]
    assert len(field) == 9
    assert [(r["golfer_id"], r["thru"], r["to_par"]) for r in field[:2]] == [(ids[0], 2, -1), (ids[1], 1, 2)]
    assert all(r["to_par"] is None and r["thru"] == 0 and r["group"] for r in field[2:])
