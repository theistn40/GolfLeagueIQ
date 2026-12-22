"""Deleting leagues, and who sees which leagues on the Administration page."""

from golfleagueiq.models import Golfer


def make_superadmin(db):
    s = db()
    g = Golfer(first_name="Super", last_name="Admin", email="super@example.com", is_superadmin=True)
    s.add(g)
    s.commit()
    return {"X-User-Id": str(g.id)}


def test_league_admins_see_only_their_leagues(client, db, admin):
    boss = make_superadmin(db)
    a = client.post("/api/admin/organizations", headers=boss, json={"name": "Alpha League", "administrator": {"email": "admin@example.com"}}).json()
    client.post("/api/admin/organizations", headers=boss, json={"name": "Beta League", "administrator": {"email": "b@example.com", "first_name": "B", "last_name": "Ee"}})
    assert [o["name"] for o in client.get("/api/admin/organizations", headers=boss).json()] == ["Alpha League", "Beta League"]
    mine = client.get("/api/admin/organizations", headers=admin).json()
    assert [o["name"] for o in mine] == ["Alpha League"] and mine[0]["administrators"][0]["email"] == "admin@example.com"
    # a plain player of a league gets nothing; a League Administrator cannot delete or appoint
    client.post(f"/api/organizations/{a['id']}/members", headers=admin, json={"first_name": "P", "last_name": "Layer", "email": "p@example.com"})
    player = next(m["golfer_id"] for m in client.get(f"/api/organizations/{a['id']}/members", headers=admin).json() if m["email"] == "p@example.com")
    assert client.get("/api/admin/organizations", headers={"X-User-Id": str(player)}).status_code == 403
    assert client.delete(f"/api/admin/organizations/{a['id']}?confirm_name=Alpha League", headers=admin).status_code == 403
    assert client.post(f"/api/admin/organizations/{a['id']}/administrators", headers=admin, json={"golfer_id": player}).status_code == 403
    # the Super Administrator assigns an existing golfer to run a league
    assert client.post(f"/api/admin/organizations/{a['id']}/administrators", headers=boss, json={"golfer_id": player}).status_code == 200
    assert [o["name"] for o in client.get("/api/admin/organizations", headers={"X-User-Id": str(player)}).json()] == ["Alpha League"]


def test_delete_a_league_with_its_history(client, db, admin, course_payload):
    boss = make_superadmin(db)
    keep = client.post("/api/admin/organizations", headers=boss, json={"name": "Keep", "administrator": {"email": "admin@example.com"}}).json()["id"]
    gone = client.post("/api/admin/organizations", headers=boss, json={"name": "Gone League", "administrator": {"email": "admin@example.com"}}).json()["id"]
    for oid in (keep, gone):
        for i in range(3):
            client.post(f"/api/organizations/{oid}/members", headers=admin, json={"first_name": f"P{i}", "last_name": "X", "email": f"p{i}@example.com"})
    client.put(f"/api/organizations/{gone}/rules", headers=admin, json={"dogfight": {"method": "per_hole"}})
    c = client.post("/api/courses", headers=admin, json=course_payload).json()
    ids = [m["golfer_id"] for m in client.get(f"/api/organizations/{gone}/members", headers=admin).json()]
    e = client.post(f"/api/organizations/{gone}/events", headers=admin, json={"name": "Day", "course_id": c["id"], "tee_id": c["tees"][0]["id"], "start_at": "2030-05-04T08:00:00"}).json()["id"]
    client.post(f"/api/events/{e}/registrations", headers=admin, json={"golfer_ids": ids})
    for step, body in (("lock", None), ("pairings", {"mode": "random", "seed": 1}), ("start", None)):
        client.post(f"/api/events/{e}/{step}", headers=admin, json=body)
    client.post(f"/api/events/{e}/scoring-links", headers=admin, json={})
    from tests.conftest import PARS
    client.put(f"/api/events/{e}/scores", headers=admin, json={"scores": [{"golfer_id": g, "hole": h + 1, "gross": PARS[h]} for g in ids for h in range(18)]})
    for step in ("calculate", "approve", "close"):
        assert client.post(f"/api/events/{e}/{step}", headers=admin).status_code == 200
    client.post(f"/api/organizations/{gone}/messages", headers=admin, json={"body": "hi"})

    assert client.delete(f"/api/admin/organizations/{gone}?confirm_name=Wrong", headers=boss).status_code == 400
    assert client.delete(f"/api/admin/organizations/{gone}?confirm_name=gone league", headers=boss).json()["deleted"] == "Gone League"
    assert [o["id"] for o in client.get("/api/admin/organizations", headers=boss).json()] == [keep]
    assert client.get(f"/api/events/{e}", headers=boss).status_code == 404
    assert client.get("/api/me", headers=admin).status_code == 200  # accounts stay
    assert len(client.get(f"/api/organizations/{keep}/members", headers=admin).json()) == 4  # the other league is untouched
    from sqlalchemy import text
    s = db()
    for table in ("events", "rounds", "hole_scores", "pairings", "scoring_links", "player_statistics", "organization_memberships", "league_messages"):
        left = s.execute(text(f"select count(*) from {table}")).scalar()
        assert left == (4 if table == "organization_memberships" else 0), table
