"""Invitation emails for new League Administrators and players (sent by Supabase; faked here)."""

import json
import urllib.error
import urllib.parse

import pytest

from golfleagueiq.models import AuditLog, Golfer
from golfleagueiq.services import invitations


class EmailOn:
    auth_mode, supabase_url, supabase_anon_key, public_url = "supabase", "https://example.supabase.co", "sb_publishable_test", None


@pytest.fixture()
def outbox(monkeypatch):
    """Every request GolfLeagueIQ makes to the Supabase email-link endpoint."""
    sent, behaviour = [], {"fail": None}

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_open(req, timeout):
        url = urllib.parse.urlparse(req.full_url)
        if behaviour["fail"]:
            code, body = behaviour["fail"]
            raise urllib.error.HTTPError(req.full_url, code, "err", {}, __import__("io").BytesIO(json.dumps(body).encode()))
        sent.append({"path": url.path, "redirect_to": urllib.parse.parse_qs(url.query)["redirect_to"][0],
                     "body": json.loads(req.data), "apikey": req.headers["Apikey"]})
        return Reply()

    monkeypatch.setattr(invitations, "settings", EmailOn)
    monkeypatch.setattr(invitations.urllib.request, "urlopen", fake_open)
    return sent, behaviour


@pytest.fixture()
def boss(db):
    s = db()
    g = Golfer(first_name="Super", last_name="Admin", email="boss@example.com", is_superadmin=True, auth_user_id="uuid-boss")
    s.add(g)
    s.commit()
    return {"X-User-Id": str(g.id)}


def test_new_league_emails_its_administrator(client, boss, outbox, db):
    sent, _ = outbox
    r = client.post("/api/admin/organizations", headers=boss, json={
        "name": "Tuesday League", "administrator": {"email": "Lee@Example.com", "first_name": "Lee", "last_name": "Admin"}}).json()
    assert r["invitation"]["sent"] is True and r["administrator"]["signed_up"] is False
    assert sent == [{"path": "/auth/v1/otp", "redirect_to": "http://127.0.0.1:8000/?invited=1",
                     "body": {"email": "lee@example.com", "create_user": True}, "apikey": "sb_publishable_test"}]
    assert db().query(AuditLog).filter_by(action="invite").count() == 1
    # appointing a second administrator emails them too
    oid = r["id"]
    r2 = client.post(f"/api/admin/organizations/{oid}/administrators", headers=boss,
                     json={"email": "pat@example.com", "first_name": "Pat", "last_name": "Two"}).json()
    assert r2["invitation"]["sent"] and len(sent) == 2


def test_players_added_one_by_one_are_invited_and_can_be_invited_again(client, boss, outbox):
    sent, _ = outbox
    oid = client.post("/api/admin/organizations", headers=boss, json={"name": "Club"}).json()["id"]
    p = client.post(f"/api/organizations/{oid}/members", headers=boss, json={"first_name": "Al", "last_name": "P", "email": "al@example.com"}).json()
    assert p["invitation"]["sent"] and p["signed_up"] is False and len(sent) == 1
    no_email = client.post(f"/api/organizations/{oid}/members", headers=boss, json={"first_name": "No", "last_name": "Mail"}).json()
    assert no_email["invitation"] is None and len(sent) == 1
    again = client.post(f"/api/organizations/{oid}/members/{p['golfer_id']}/invite", headers=boss).json()
    assert again["sent"] and len(sent) == 2
    nope = client.post(f"/api/organizations/{oid}/members/{no_email['golfer_id']}/invite", headers=boss).json()
    assert not nope["sent"] and "no email" in nope["reason"]


def test_signed_up_golfers_are_not_emailed(client, boss, outbox, db):
    sent, _ = outbox
    oid = client.post("/api/admin/organizations", headers=boss, json={"name": "Club"}).json()["id"]
    s = db()
    s.add(Golfer(first_name="Old", last_name="Hand", email="old@example.com", auth_user_id="uuid-old"))
    s.commit()
    r = client.post(f"/api/organizations/{oid}/members", headers=boss, json={"first_name": "Old", "last_name": "Hand", "email": "old@example.com"}).json()
    assert r["signed_up"] is True and not r["invitation"]["sent"] and "already signed in" in r["invitation"]["reason"] and sent == []


def test_email_trouble_never_undoes_the_appointment(client, boss, outbox, db):
    sent, behaviour = outbox
    behaviour["fail"] = (429, {"msg": "email rate limit exceeded"})
    r = client.post("/api/admin/organizations", headers=boss, json={"name": "Busy League", "administrator": {"email": "x@example.com", "first_name": "X", "last_name": "Admin"}})
    assert r.status_code == 200 and not r.json()["invitation"]["sent"] and "Too many emails" in r.json()["invitation"]["reason"]
    assert r.json()["administrator"]["email"] == "x@example.com"
    behaviour["fail"] = (400, {"msg": "Signups not allowed for otp"})
    r = client.post(f"/api/admin/organizations/{r.json()['id']}/administrators", headers=boss, json={"email": "y@example.com", "first_name": "Y", "last_name": "Admin"}).json()
    assert "Signups not allowed" in r["invitation"]["reason"]


def test_only_this_leagues_administrators_can_send_invitations(client, boss, outbox, db):
    a = client.post("/api/admin/organizations", headers=boss, json={"name": "League A", "administrator": {"email": "a@example.com", "first_name": "A", "last_name": "Admin"}}).json()
    b = client.post("/api/admin/organizations", headers=boss, json={"name": "League B"}).json()
    player = client.post(f"/api/organizations/{b['id']}/members", headers=boss, json={"first_name": "B", "last_name": "P", "email": "bp@example.com"}).json()
    admin_a = {"X-User-Id": str(a["administrator"]["golfer_id"])}
    assert client.post(f"/api/organizations/{b['id']}/members/{player['golfer_id']}/invite", headers=admin_a).status_code in (403, 404)
    # a plain player cannot send invitations in their own league
    pl = client.post(f"/api/organizations/{a['id']}/members", headers=boss, json={"first_name": "A", "last_name": "P", "email": "ap@example.com"}).json()
    other = client.post(f"/api/organizations/{a['id']}/members", headers=boss, json={"first_name": "C", "last_name": "P", "email": "cp@example.com"}).json()
    assert client.post(f"/api/organizations/{a['id']}/members/{other['golfer_id']}/invite", headers={"X-User-Id": str(pl["golfer_id"])}).status_code == 403
    assert client.post(f"/api/organizations/{a['id']}/members/{pl['golfer_id']}/invite", headers=admin_a).json()["sent"]


def test_no_emails_with_the_test_sign_in(client, boss, monkeypatch):
    calls = []
    monkeypatch.setattr(invitations.urllib.request, "urlopen", lambda *a, **k: calls.append(a))
    r = client.post("/api/admin/organizations", headers=boss, json={"name": "Dev League", "administrator": {"email": "d@example.com", "first_name": "D", "last_name": "Admin"}}).json()
    assert not r["invitation"]["sent"] and "AUTH_MODE=supabase" in r["invitation"]["reason"] and calls == []


def test_link_opens_the_public_address(client, boss, outbox, monkeypatch):
    sent, _ = outbox

    class Hosted(EmailOn):
        public_url = "https://golf.example.com/"
    monkeypatch.setattr(invitations, "settings", Hosted)
    client.post("/api/admin/organizations", headers=boss, json={"name": "Hosted", "administrator": {"email": "h@example.com", "first_name": "H", "last_name": "Admin"}})
    assert sent[0]["redirect_to"] == "https://golf.example.com/?invited=1"
