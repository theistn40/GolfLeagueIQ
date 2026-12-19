"""Supabase sign-in: matching a Supabase account to a roster entry, safely."""

import pytest

from golfleagueiq import security
from golfleagueiq.api import golfers as golfers_api
from golfleagueiq.api import league as league_api
from golfleagueiq.models import Golfer


class SupabaseSettings:
    auth_mode, supabase_url, supabase_anon_key = "supabase", "https://example.supabase.co", "sb_publishable_test"


ACCOUNTS = {  # token -> what Supabase says about it
    "pat": {"id": "uuid-pat", "email": "Pat@Example.com", "email_confirmed_at": "2026-12-19T10:00:00Z"},
    "unconfirmed": {"id": "uuid-u", "email": "pat@example.com", "email_confirmed_at": None},
    "stranger": {"id": "uuid-s", "email": "nobody@example.com", "email_confirmed_at": "2026-12-19T10:00:00Z"},
    "imposter": {"id": "uuid-i", "email": "pat@example.com", "email_confirmed_at": "2026-12-19T10:00:00Z"},
}


@pytest.fixture()
def supa(monkeypatch, db):
    def fake_user(token):
        if token not in ACCOUNTS:
            raise security.HTTPException(401, "Your sign-in has expired. Please sign in again.")
        return ACCOUNTS[token]
    monkeypatch.setattr(security, "settings", SupabaseSettings)
    monkeypatch.setattr(golfers_api, "settings", SupabaseSettings)
    monkeypatch.setattr(league_api, "settings", SupabaseSettings)
    monkeypatch.setattr(security, "supabase_user", fake_user)
    s = db()
    g = Golfer(first_name="Pat", last_name="Player", email="pat@example.com")
    s.add(g)
    s.commit()
    return g.id


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_first_sign_in_links_by_confirmed_email(client, supa, db):
    assert client.get("/api/me", headers=bearer("unconfirmed")).status_code == 403
    r = client.get("/api/me", headers=bearer("pat"))
    assert r.status_code == 200 and r.json()["id"] == supa
    assert db().get(Golfer, supa).auth_user_id == "uuid-pat"
    # someone else who later confirms the same address cannot take over the linked roster entry
    assert "already linked" in client.get("/api/me", headers=bearer("imposter")).json()["detail"]


def test_strangers_expired_tokens_and_ids_are_refused(client, supa):
    assert "not on a GolfLeagueIQ league roster" in client.get("/api/me", headers=bearer("stranger")).json()["detail"]
    assert client.get("/api/me", headers=bearer("expired")).status_code == 401
    assert client.get("/api/me", headers={"X-User-Id": str(supa)}).status_code == 401  # no ID sign-in in Supabase mode
    assert client.post("/api/dev/sign-in", json={"who": str(supa)}).status_code == 404


def test_sign_in_page_settings(client, supa):
    assert client.get("/api/auth/config").json() == {"mode": "supabase", "supabase_url": "https://example.supabase.co", "anon_key": "sb_publishable_test"}


def test_dev_mode_page_settings(client):
    assert client.get("/api/auth/config").json() == {"mode": "dev"}


def test_token_check_is_remembered_briefly(monkeypatch):
    import json, time, base64
    monkeypatch.setattr(security, "settings", SupabaseSettings)
    calls = []

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(ACCOUNTS["pat"]).encode()

    def fake_open(req, timeout):
        calls.append(req.full_url)
        assert req.headers["Authorization"].startswith("Bearer ") and req.headers["Apikey"] == "sb_publishable_test"
        return Reply()
    monkeypatch.setattr(security.urllib.request, "urlopen", fake_open)
    payload = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + 3600}).encode()).decode().rstrip("=")
    token = f"x.{payload}.y"
    security._checked.clear()
    assert security.supabase_user(token)["id"] == "uuid-pat" and security.supabase_user(token)["id"] == "uuid-pat"
    assert calls == ["https://example.supabase.co/auth/v1/user"]
