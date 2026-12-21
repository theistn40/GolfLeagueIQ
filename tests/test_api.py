import io

from openpyxl import load_workbook

from conftest import PARS
from helpers import make_league


def _setup_league(client, admin, course_payload, n_players=12):
    oid = make_league(client, admin, "Wed Dogfight", "golf_league")
    course = client.post("/api/courses", json=course_payload, headers=admin).json()
    # roster via CSV import (handicaps + quotas)
    lines = ["First Name,Last Name,GHIN #,Handicap Index,Quota"]
    for i in range(n_players):
        lines.append(f"P{i},Golfer{i},{1000000 + i},{i * 2}.0,{30 - i}")
    csv_bytes = ("\n".join(lines)).encode()
    r = client.post(f"/api/organizations/{oid}/roster/import?dry_run=false",
                    files={"file": ("roster.csv", csv_bytes, "text/csv")}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["create"] == n_players
    members = client.get(f"/api/organizations/{oid}/members", headers=admin).json()
    return oid, course, members


def test_full_league_day(client, admin, course_payload):
    oid, course, members = _setup_league(client, admin, course_payload)
    client.put(f"/api/organizations/{oid}/rules", headers=admin, json={
        "divisions": [{"name": "A", "minimum": None, "maximum": 9.9}, {"name": "B", "minimum": 10.0, "maximum": 54}],
        "game_fee_cents": 1000, "skins_fee_cents": 500})
    ev = client.post(f"/api/organizations/{oid}/events", headers=admin, json={
        "name": "Wednesday Dogfight", "course_id": course["id"], "tee_id": course["tees"][0]["id"],
        "start_at": "2027-05-05T08:00:00",
        "competitions": [{"competition_type": "dogfight", "is_money_game": True},
                         {"competition_type": "gross_stroke", "by_division": False}]}).json()
    eid = ev["id"]
    players = [m for m in members if m["name"].startswith("P")]
    r = client.post(f"/api/events/{eid}/registrations", headers=admin, json={"golfer_ids": [m["golfer_id"] for m in players]})
    assert r.status_code == 200, r.text
    assert client.post(f"/api/events/{eid}/lock", headers=admin).json()["locked"] == 12
    detail = client.get(f"/api/events/{eid}", headers=admin).json()
    divs = {r["division"] for r in detail["registrations"]}
    assert divs == {"A", "B"}
    pairings = client.post(f"/api/events/{eid}/pairings", headers=admin, json={"mode": "balanced"}).json()
    assert len(pairings) == 3
    assert client.post(f"/api/events/{eid}/start", headers=admin).json()["status"] == "live"

    # every player pars every hole, except player 0 birdies hole 1 (unique skin)
    scores = []
    for m in players:
        for h in range(18):
            gross = PARS[h] - (1 if (m["golfer_id"] == players[0]["golfer_id"] and h == 0) else 0)
            scores.append({"golfer_id": m["golfer_id"], "hole": h + 1, "gross": gross})
    r = client.put(f"/api/events/{eid}/scores", headers=admin, json={"scores": scores})
    assert r.json()["applied"] == 12 * 18
    # offline replay of the same batch: no duplicates
    r = client.put(f"/api/events/{eid}/scores", headers=admin, json={"scores": scores})
    assert r.status_code == 200

    board = client.get(f"/api/events/{eid}/leaderboard", headers=admin).json()
    skins = board["skins"][0]
    assert skins["total_skins"] == 1 and skins["payouts"][0]["amount_cents"] == 12 * 500

    calc = client.post(f"/api/events/{eid}/calculate", headers=admin).json()
    assert calc["reconciliation"]["balanced"]
    assert calc["reconciliation"]["collected_cents"] == 12 * 1500
    assert client.post(f"/api/events/{eid}/approve", headers=admin).status_code == 200
    closed = client.post(f"/api/events/{eid}/close", headers=admin).json()
    assert closed["closed"]

    rep = client.get(f"/api/organizations/{oid}/treasurer-report", headers=admin).json()
    assert rep["receipts_cents"] == 12 * 1500
    # every dollar is either paid out or remains as the league's (unawarded/deduction) balance
    assert rep["closing_balance_cents"] >= 0

    for fmt in ("pdf", "xlsx", "csv", "txt"):
        r = client.get(f"/api/events/{eid}/reports/payouts?format={fmt}", headers=admin)
        assert r.status_code == 200 and len(r.content) > 50

    # golfer's private stats
    p0 = {"X-User-Id": str(players[0]["golfer_id"])}
    stats = client.get("/api/me/stats", headers=p0).json()
    assert stats["rounds"] == 1 and stats["birdies"] == 1 and stats["skins_won"] == 1


def test_security_isolation(client, admin, course_payload):
    oid, course, members = _setup_league(client, admin, course_payload, 4)
    golfer = {"X-User-Id": str(members[1]["golfer_id"])}
    # an ordinary golfer cannot see finances or edit rules
    assert client.get(f"/api/organizations/{oid}/transactions", headers=golfer).status_code == 403
    assert client.put(f"/api/organizations/{oid}/rules", headers=golfer, json={"game_fee_cents": 1}).status_code == 403
    # only the Super Administrator creates leagues: no self-service league for a golfer or a League Administrator
    for who in (golfer, admin):
        assert client.post("/api/organizations", json={"name": "Friday Group", "plan": "golf_group"}, headers=who).status_code == 405
        assert client.post("/api/admin/organizations", json={"name": "Friday Group", "plan": "golf_group"}, headers=who).status_code == 403
    assert len(client.get("/api/organizations", headers=golfer).json()) == 1
    # the golfer runs another league; being its admin gives nothing in the first league
    other = make_league(client, golfer, "Friday Group", "golf_group", "group")
    assert client.get(f"/api/organizations/{other}/transactions", headers=golfer).status_code == 200
    assert client.get(f"/api/organizations/{oid}/treasurer-report", headers=golfer).status_code == 403
    # contact details hidden from ordinary golfers
    assert all(m["email"] is None for m in client.get(f"/api/organizations/{oid}/members", headers=golfer).json()
               if m["golfer_id"] != members[1]["golfer_id"])
    assert client.get("/api/me", headers={}).status_code == 401


def test_roster_export_import_roundtrip_all_formats(client, admin, course_payload):
    oid, _, members = _setup_league(client, admin, course_payload, 5)
    for fmt in ("csv", "xlsx", "txt", "pdf"):
        r = client.get(f"/api/organizations/{oid}/roster/export?format={fmt}", headers=admin)
        assert r.status_code == 200, (fmt, r.text)
        if fmt == "xlsx":
            ws = load_workbook(io.BytesIO(r.content)).active
            assert ws.cell(1, 5).value == "GHIN Number"
        # re-importing our own export should match every existing golfer (no new players)
        imp = client.post(f"/api/organizations/{oid}/roster/import?dry_run=true",
                          files={"file": (f"roster.{fmt}", r.content)}, headers=admin).json()
        assert imp["summary"]["create"] == 0, (fmt, imp)
        assert imp["summary"]["error"] == 0, (fmt, imp)
        assert imp["rows"] == 6, (fmt, imp)  # 5 players + admin


def test_handicap_maintenance_import(client, admin, course_payload):
    oid, _, members = _setup_league(client, admin, course_payload, 3)
    txt = "GHIN\tHandicap Index\n1000000\t+1.5\n1000001\t15.2\n9999999\t8.0\n".encode()
    r = client.post(f"/api/organizations/{oid}/roster/import?dry_run=false&handicaps_only=true",
                    files={"file": ("hcp.txt", txt)}, headers=admin).json()
    assert r["summary"] == {"create": 0, "add_membership": 0, "update": 2, "skip": 0, "error": 0, "not_found": 1}
    m = {x["ghin_number"]: x for x in client.get(f"/api/organizations/{oid}/members", headers=admin).json()}
    assert m["1000000"]["handicap_index"] == -1.5 and m["1000001"]["handicap_index"] == 15.2


def test_plan_roster_limit(client, admin, course_payload):
    org = {"id": make_league(client, admin, "Tiny", "golf_group")}
    lines = ["Name,Handicap"] + [f"Player {i},10" for i in range(30)]
    r = client.post(f"/api/organizations/{org['id']}/roster/import?dry_run=false",
                    files={"file": ("r.csv", "\n".join(lines).encode())}, headers=admin)
    assert r.status_code == 402
    assert len(client.get(f"/api/organizations/{org['id']}/members", headers=admin).json()) == 1
