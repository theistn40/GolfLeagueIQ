"""Dogfight with points to make: 108 minus the score, birdie and eagle bonuses, flights by tees and points to make."""

from datetime import datetime, timedelta

import pytest

from golfleagueiq.engine.dogfight import DogfightConfig, score_round
from golfleagueiq.engine.types import HoleInfo, PlayerRound
from helpers import make_league
from test_round_changes import CARDS, PAR, ok

CFG = DogfightConfig.from_dict({"method": "make_points"})
CARDS_POINTS = [36, 28, 28, 30]  # Blakely 75, Moore 82, Morris 80, Theis 81: 108 - score + bonuses


def holes(pars):
    return [HoleInfo(i + 1, p, i + 1) for i, p in enumerate(pars)]


def earned(card, pars=PAR):
    return score_round(PlayerRound(1, "P", gross={i + 1: s for i, s in enumerate(card)}), holes(pars), CFG).earned


def test_points_are_108_minus_score_plus_bonuses():
    assert earned(PAR) == 36
    birdie, eagle = list(PAR), list(PAR)
    birdie[0] -= 1
    eagle[2] -= 2
    assert earned(birdie) == 108 - 71 + 1
    assert earned(eagle) == 108 - 70 + 2
    blowup = list(PAR)
    blowup[0] += 6
    assert earned(blowup) == 108 - 78  # no floor on a bad hole
    par70 = [*PAR[:2], 4, *PAR[3:5], 4, *PAR[6:]]
    assert sum(par70) == 70 and earned(par70, par70) == 108 - 70
    for card in CARDS:  # the real cards of 12/21/26
        bonus = sum(1 if s - p == -1 else 2 if s - p <= -2 else 0 for s, p in zip(card, PAR))
        assert earned(card) == 108 - sum(card) + bonus


def test_flights_by_tees_and_points_to_make():
    assert [CFG.flight("White", 28), CFG.flight("blue ", 27)] == ["White/Blue A", "White/Blue B"]
    assert [CFG.flight("Silver", 35), CFG.flight("Silver", 10), CFG.flight("Red", 28)] == ["Silver A", "Silver B", "Red A"]


def test_old_rules_keep_scoring_per_hole():
    old = DogfightConfig.from_dict({"points": {"par": 1, "birdie": 2}})
    assert score_round(PlayerRound(1, "P", gross={i + 1: s for i, s in enumerate(PAR)}), holes(PAR), old).earned == 18


@pytest.fixture()
def day(client, admin, course_payload):
    for h, p in zip(course_payload["holes"], PAR):
        h["par"] = p
    course_payload["tees"] = [{"name": n, "course_rating": 72.0, "slope": 113, "par": 72} for n in ("White", "Blue", "Silver")]
    oid = make_league(client, admin, "Dogfight League", dogfight="make_points")
    ok(client.put(f"/api/organizations/{oid}/rules", headers=admin, json={
        "game_fee_cents": 1000, "game_payout_basis": "field", "game_payout": {"mode": "percent", "places": [100]}}))
    course = ok(client.post("/api/courses", headers=admin, json=course_payload))
    ids = [ok(client.post(f"/api/organizations/{oid}/members", headers=admin, json={
        "first_name": n, "last_name": "G", "email": f"{n}@example.com", "handicap_index": 9.0}))["golfer_id"] for n in "ABCD"]
    e = ok(client.post(f"/api/organizations/{oid}/events", headers=admin, json={
        "name": "Dogfight", "course_id": course["id"], "tee_id": course["tees"][0]["id"],
        "start_at": (datetime.now() + timedelta(days=3)).isoformat()}))["id"]
    ok(client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": ids}))
    return oid, e, ids, {t["name"]: t["id"] for t in course["tees"]}


def make(client, admin, oid, numbers):
    for g, n in numbers.items():
        ok(client.patch(f"/api/organizations/{oid}/members/{g}", headers=admin, json={"points_quota": n}))


def regs(client, admin, e):
    return {r["golfer_id"]: r for r in ok(client.get(f"/api/events/{e}", headers=admin))["registrations"]}


def test_missing_points_to_make_stops_the_lock(client, admin, day):
    oid, e, ids, _ = day
    make(client, admin, oid, dict.fromkeys(ids, 28))
    make(client, admin, oid, {ids[3]: None})  # clearing the box
    r = client.post(f"/api/events/{e}/lock", headers=admin)
    assert r.status_code == 409 and "D G" in r.json()["detail"] and "A G" not in r.json()["detail"]
    make(client, admin, oid, {ids[3]: 27})
    ok(client.post(f"/api/events/{e}/lock", headers=admin))
    assert [regs(client, admin, e)[g]["division"] for g in ids] == ["White/Blue A"] * 3 + ["White/Blue B"]


def test_dogfight_day(client, admin, day):
    oid, e, (blakely, moore, morris, theis), tees = day
    make(client, admin, oid, {blakely: 38, moore: 28, morris: 27, theis: 27})
    ok(client.post(f"/api/events/{e}/lock", headers=admin))
    # flights follow a change of tees or of points to make
    tee = lambda g, n: ok(client.put(f"/api/events/{e}/registrations/{g}/tee", headers=admin, json={"tee_id": tees[n]}))  # noqa: E731
    tee(moore, "Silver")
    assert regs(client, admin, e)[moore]["division"] == "Silver A"
    tee(moore, "Blue")
    ok(client.patch(f"/api/events/{e}/registrations/{theis}", headers=admin, json={"quota": 28}))
    r = regs(client, admin, e)
    assert [r[g]["division"] for g in (blakely, moore, morris, theis)] == ["White/Blue A", "White/Blue A", "White/Blue B", "White/Blue A"]
    ok(client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "similar"}))
    ok(client.post(f"/api/events/{e}/start", headers=admin))
    four = (blakely, moore, morris, theis)
    ok(client.put(f"/api/events/{e}/scores", headers=admin, json={"scores": [
        {"golfer_id": g, "hole": i + 1, "gross": x} for g, card in zip(four, CARDS) for i, x in enumerate(card)]}))
    points = [ok(client.get(f"/api/events/{e}/scorecard/{g}", headers=admin))["total_points"] for g in four]
    assert points == [earned(c) for c in CARDS] == CARDS_POINTS
    board = ok(client.get(f"/api/events/{e}/leaderboard", headers=admin))["competitions"][0]["divisions"]
    assert {d["division"]: [(x["golfer_id"], x["score"]) for x in d["rows"]] for d in board} == {
        "White/Blue A": [(theis, points[3] - 28), (moore, points[1] - 28), (blakely, points[0] - 38)],
        "White/Blue B": [(morris, points[2] - 27)]}
    r = ok(client.post(f"/api/events/{e}/calculate", headers=admin))
    assert r["reconciliation"]["balanced"]
    pay = {x["golfer_id"]: x["game_cents"] for x in ok(client.get(f"/api/events/{e}/payouts", headers=admin)) if x["game_cents"]}
    assert pay == {theis: 3000, morris: 1000}  # one pool per flight, although the league pays the entire field


def test_nobody_makes_their_points(client, admin, day, db):
    oid, e, ids, _ = day
    make(client, admin, oid, dict.fromkeys(ids, 45))
    ok(client.post(f"/api/events/{e}/lock", headers=admin))
    ok(client.post(f"/api/events/{e}/pairings", headers=admin, json={"mode": "similar"}))
    ok(client.post(f"/api/events/{e}/start", headers=admin))
    ok(client.put(f"/api/events/{e}/scores", headers=admin, json={"scores": [
        {"golfer_id": g, "hole": i + 1, "gross": x} for g, card in zip(ids, CARDS) for i, x in enumerate(card)]}))
    r = ok(client.post(f"/api/events/{e}/calculate", headers=admin))
    assert all(g["awards"] == {} for g in r["payouts"]["game"]) and sum(g["unawarded_cents"] for g in r["payouts"]["game"]) == 4000


def test_rules_page_settings(client, admin, day):
    oid = day[0]
    url = f"/api/organizations/{oid}/rules"
    put = lambda d: client.put(url, headers=admin, json={"dogfight": d})  # noqa: E731
    assert put({"method": "nonsense"}).status_code == 400
    ok(put({"flight_cutoff": 30, "flight_tees": [["Gold", ""], []]}))
    d = ok(client.get(url, headers=admin))["dogfight"]
    assert d["method"] == "make_points" and d["flight_cutoff"] == 30 and d["flight_tees"] == [["Gold"]]
    ok(put({"points": {"par": 2}}))  # an older copy of the page does not reset the method
    assert ok(client.get(url, headers=admin))["dogfight"]["method"] == "make_points"