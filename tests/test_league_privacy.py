"""One league never sees another league's players."""

from golfleagueiq.models import Golfer


def two_leagues(client, db):
    s = db()
    a_admin, b_admin = Golfer(first_name="A", last_name="Admin", email="a@example.com"), Golfer(first_name="B", last_name="Admin", email="b@example.com")
    s.add_all([a_admin, b_admin])
    s.commit()
    A, B = {"X-User-Id": str(a_admin.id)}, {"X-User-Id": str(b_admin.id)}
    a = client.post("/api/organizations", headers=A, json={"name": "League A", "plan": "golf_group"}).json()["id"]
    b = client.post("/api/organizations", headers=B, json={"name": "League B", "plan": "golf_group"}).json()["id"]
    secret = client.post(f"/api/organizations/{b}/members", headers=B, json={
        "first_name": "Only", "last_name": "InB", "email": "onlyb@example.com", "phone": "555-0100"}).json()["golfer_id"]
    return A, B, a, b, secret


def test_another_league_cannot_see_or_take_players(client, db):
    A, B, a, b, secret = two_leagues(client, db)
    for path in (f"/api/organizations/{b}/members", f"/api/organizations/{b}/roster/export", f"/api/organizations/{b}/info",
                 f"/api/organizations/{b}/substitutes", f"/api/organizations/{b}/messages", f"/api/organizations/{b}/photos",
                 f"/api/organizations/{b}/statistics", "/api/admin/golfers"):
        assert client.get(path, headers=A).status_code == 403, path
    assert [o["name"] for o in client.get("/api/admin/organizations", headers=A).json()] == ["League A"]
    assert client.get("/api/organizations", headers=A).json()[0]["name"] == "League A" and len(client.get("/api/organizations", headers=A).json()) == 1
    # guessing an account number does not bring another league's player (and their email and phone) into your roster
    assert client.post(f"/api/organizations/{a}/members", headers=A, json={"golfer_id": secret, "first_name": "x", "last_name": "y"}).status_code == 403
    assert all(m["golfer_id"] != secret for m in client.get(f"/api/organizations/{a}/members", headers=A).json())
    assert client.post(f"/api/organizations/{a}/email", headers=A, json={"subject": "s", "body": "b", "golfer_ids": [secret]}).status_code == 400
    assert client.post(f"/api/organizations/{a}/transactions", headers=A, json={"category": "dues", "amount_cents": 100, "golfer_id": secret}).status_code == 400
    assert client.patch(f"/api/organizations/{a}/members/{secret}", headers=A, json={"phone": "1"}).status_code == 404


def test_my_page_shows_the_chosen_league(client, db, course_payload):
    A, B, a, b, _ = two_leagues(client, db)
    both = client.post(f"/api/organizations/{a}/members", headers=A, json={"first_name": "Two", "last_name": "Leagues", "email": "two@example.com"}).json()["golfer_id"]
    client.post(f"/api/organizations/{b}/members", headers=B, json={"first_name": "Two", "last_name": "Leagues", "email": "two@example.com"})
    me = {"X-User-Id": str(both)}
    assert {o["name"] for o in client.get("/api/organizations", headers=me).json()} == {"League A", "League B"}
    c = client.post("/api/courses", headers=A, json=course_payload).json()
    for org, who, when in ((a, A, "2030-05-04T08:00:00"), (b, B, "2030-05-04T08:30:00")):
        e = client.post(f"/api/organizations/{org}/events", headers=who, json={"name": f"Day {org}", "course_id": c["id"], "tee_id": c["tees"][0]["id"], "start_at": when}).json()["id"]
        client.post(f"/api/events/{e}/registrations", headers=me, json={})
    cal_a = client.get(f"/api/me/calendar?org_id={a}", headers=me).json()
    assert [x["title"].split(" ")[1] for x in cal_a["entries"]] == [str(a)] and cal_a["conflicts"]  # the clash is still flagged
    assert len(client.get("/api/me/calendar", headers=me).json()["entries"]) == 2
    assert client.get(f"/api/me/stats?org_id={a}", headers=me).json()["rounds"] == 0
