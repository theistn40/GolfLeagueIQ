"""Course directory (OpenGolfAPI) tests. The network is always faked."""

import gzip
import hashlib
import io
import json
import urllib.error

import pytest

from golfleagueiq.models import Golfer
from golfleagueiq.services import course_directory as cd

PARS = [4, 4, 3, 5, 4, 4, 3, 4, 5, 4, 4, 3, 5, 4, 4, 3, 4, 5]
SI = [7, 1, 15, 11, 3, 13, 17, 5, 9, 8, 2, 16, 12, 4, 14, 18, 6, 10]
OAK = "11111111-1111-4111-8111-111111111111"
ELM = "22222222-2222-4222-8222-222222222222"


def live(**over):
    d = {"id": OAK, "course_name": "Oak Hollow Golf Club", "city": "Ocala", "state": "FL", "par": 72, "holes": 18,
         "tees": [{"tee_name": "White", "tee_color": "white", "gender": "Male", "course_rating": 70.1, "slope": 124, "par": 72},
                  {"tee_name": "White", "tee_color": "white", "gender": "Female", "course_rating": 74.9, "slope": 131, "par": 72}],
         "holes_data": [{"number": i + 1, "par": PARS[i], "handicap_index": SI[i], "yardages": {"white": 300 + i, "web": 999}} for i in range(18)]}
    return {**d, **over}


def release(*props):
    return gzip.compress("\n".join(json.dumps({"type": "Feature", "properties": p}) for p in props).encode())


DATA = release(
    {"id": OAK, "name": "Oak Hollow Golf Club", "city": "Ocala", "state": "FL", "holes": 18, "par": 72,
     "scorecard": [{"hole": i + 1, "par": PARS[i], "handicap_index": SI[i]} for i in range(18)]},
    {"id": ELM, "name": "Elm 100% Links", "city": "Oakdale", "state": "CA", "holes": 9, "par": None, "scorecard": []})


@pytest.fixture()
def loaded(db):
    s = db()
    assert cd.load_directory(s, DATA, "v1") == 2
    s.commit()


@pytest.fixture()
def league(client, admin):
    client.post("/api/organizations", headers=admin, json={"name": "Test League", "plan": "golf_group"})


def test_draft_is_complete_for_a_good_record():
    d = cd.build_draft(live())
    assert d["issues"] == []
    assert [t["gender"] for t in d["tees"]] == ["M", "F"]
    assert d["tees"][0]["yardages"]["1"] == 300  # matched by tee, not the generic "web" column


def test_draft_reports_gaps_and_never_guesses():
    holes = live()["holes_data"] + [{"number": 19, "par": 4, "handicap_index": None}]
    holes[2] = {**holes[2], "handicap_index": None}
    holes[3] = {**holes[3], "handicap_index": 1}  # repeats hole 2
    tees = [{"tee_name": "Blue", "course_rating": None, "slope": 120, "par": 72}, {"tee_name": "Combo", "course_rating": 35, "slope": 120, "par": 36}]
    d = cd.build_draft(live(holes_data=holes, tees=tees))
    assert len(d["holes"]) == 18 and d["holes"][2]["stroke_index"] is None
    assert [t["name"] for t in d["tees"]] == ["Blue"] and d["tees"][0]["course_rating"] is None
    text = " ".join(d["issues"])
    for part in ("19 holes", "handicaps are missing", "repeated", "missing for: Blue", "Combo tees were left out"):
        assert part in text
    assert "No tees" in " ".join(cd.build_draft(live(tees=[], holes_data=[]))["issues"])


def test_search_matches_every_word_and_treats_symbols_literally(client, admin, league, loaded):
    def find(q, state=""):
        return [c["name"] for c in client.get("/api/courses/directory", headers=admin, params={"q": q, "state": state}).json()["results"]]
    assert find("oak") == ["Oak Hollow Golf Club", "Elm 100% Links"]  # name first, then city match
    assert find("ocala hollow") == ["Oak Hollow Golf Club"]
    assert find("oak", "ca") == ["Elm 100% Links"]
    assert find("100%") == ["Elm 100% Links"] and find("%%%") == []


def test_add_course_from_directory_once(client, admin, league, loaded, monkeypatch):
    monkeypatch.setattr(cd, "_download", lambda url, timeout=15: json.dumps(live()).encode())
    d = client.get(f"/api/courses/directory/{OAK}", headers=admin).json()
    body = {k: v for k, v in d.items() if k not in ("issues", "attribution")}
    r = client.post("/api/courses", headers=admin, json=body)
    assert r.status_code == 200, r.text
    assert len(r.json()["tees"]) == 2
    assert client.post("/api/courses", headers=admin, json=body).status_code == 409
    found = client.get("/api/courses/directory", headers=admin, params={"q": "hollow"}).json()["results"][0]
    assert found["added_course_id"] == r.json()["id"]


def test_falls_back_to_the_release_when_the_service_is_down(client, admin, league, loaded, monkeypatch):
    def down(url, timeout=15):
        raise urllib.error.URLError("no network")
    monkeypatch.setattr(cd, "_download", down)
    d = client.get(f"/api/courses/directory/{OAK}", headers=admin).json()
    assert [h["par"] for h in d["holes"]] == PARS and d["tees"] == []
    assert "could not be reached" in d["issues"][0]
    assert client.get("/api/courses/directory", headers=admin, params={"q": "x", "online": True}).status_code == 502


def test_only_the_right_people_can_use_it(client, db, admin, loaded):
    s = db()
    s.add_all([Golfer(first_name="P", last_name="Layer"), Golfer(first_name="S", last_name="Uper", is_superadmin=True)])
    s.commit()
    player, boss = ({"X-User-Id": str(g.id)} for g in s.query(Golfer).filter(Golfer.last_name.in_(["Layer", "Uper"])).order_by(Golfer.id))
    assert client.get("/api/courses/directory?q=oak", headers=player).status_code == 403
    assert client.post("/api/courses/directory/load", headers=player).status_code == 403
    assert client.get("/api/courses/directory?q=oak", headers=boss).status_code == 200


def test_load_checks_the_published_checksum(client, db, monkeypatch):
    s = db()
    boss = Golfer(first_name="S", last_name="Uper", is_superadmin=True)
    s.add(boss)
    s.commit()
    h = {"X-User-Id": str(boss.id)}
    digest = hashlib.sha256(DATA).hexdigest()

    def fake(url, timeout=15):
        if url == cd.LATEST_RELEASE:
            return json.dumps({"tag_name": "v9", "assets": [{"name": cd.RELEASE_FILE, "browser_download_url": "x", "digest": "sha256:" + digest}]}).encode()
        return DATA
    monkeypatch.setattr(cd, "_download", fake)
    r = client.post("/api/courses/directory/load", headers=h).json()
    assert (r["courses"], r["release"]) == (2, "v9")
    digest = "0" * 64  # a damaged download leaves the loaded list alone
    assert client.post("/api/courses/directory/load", headers=h).status_code == 502
    assert client.get("/api/courses/directory", headers=h).json()["courses"] == 2


def test_http_errors_are_explained(monkeypatch):
    def limit(url, timeout=15):
        raise urllib.error.HTTPError(url, 429, "slow down", {}, io.BytesIO())
    monkeypatch.setattr(cd, "_download", limit)
    with pytest.raises(cd.HTTPException) as e:
        cd._api("/x")
    assert e.value.status_code == 503 and "limit" in e.value.detail
