"""Golf course directory from OpenGolfAPI (https://opengolfapi.org, ODbL 1.0).

Two sources are combined:
* The GitHub release (github.com/opengolfapi/data) is loaded into ``course_directory``. It lists about
  15,700 US courses with pars and hole handicaps, so searching is instant and has no daily limit.
* The live API adds tees, course ratings, slopes and yardages for the one course being added.

Nothing is guessed: missing or impossible values are left blank and reported in ``issues``, because a
wrong rating, slope or hole handicap would silently give every golfer a wrong course handicap.
Only course data is read; no golfer or league data is ever sent.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request

from fastapi import HTTPException
from sqlalchemy import case, delete, func, insert, or_, select
from sqlalchemy.orm import Session

from ..models import CourseDirectoryEntry, CourseSource, utcnow

SOURCE = "opengolfapi"
ATTRIBUTION = "© OpenStreetMap contributors (ODbL 1.0) via OpenGolfAPI"
API = "https://api.opengolfapi.org"
LATEST_RELEASE = "https://api.github.com/repos/opengolfapi/data/releases/latest"
RELEASE_FILE = "opengolfapi-us.ndjson.gz"


def _download(url: str, timeout: int = 15) -> bytes:
    # urllib verifies certificates against the operating system's trust store
    req = urllib.request.Request(url, headers={"User-Agent": "course-directory-client/1.0", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.read()


def _api(path: str) -> dict:
    try:
        return json.loads(_download(API + path))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise HTTPException(404, "OpenGolfAPI does not have that course") from e
        if e.code == 429:
            raise HTTPException(503, "The daily OpenGolfAPI limit has been reached. Try again tomorrow.") from e
        raise HTTPException(502, f"OpenGolfAPI returned an error ({e.code})") from e
    except (OSError, ValueError) as e:
        raise HTTPException(502, "OpenGolfAPI could not be reached") from e


# ---------------- loading the GitHub release ----------------

def fetch_release() -> tuple[bytes, str]:
    """Download the newest release and check it against the checksum GitHub publishes."""
    release = json.loads(_download(LATEST_RELEASE))
    asset = next((a for a in release.get("assets", []) if a["name"] == RELEASE_FILE), None)
    if asset is None:
        raise ValueError(f"Release {release.get('tag_name')} has no file named {RELEASE_FILE}")
    data = _download(asset["browser_download_url"], timeout=120)
    expected = (asset.get("digest") or "").removeprefix("sha256:")
    if expected and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("The downloaded course file does not match its published checksum")
    return data, release["tag_name"]


def _text(value, limit: int) -> str | None:
    value = str(value).strip() if value is not None else ""
    return value[:limit] or None


def _summary(p: dict) -> dict:
    """Fields shared by a release record and a live search result."""
    return {"source_id": str(p["id"]), "name": _text(p.get("name") or p.get("course_name"), 160) or "Unnamed course",
            "city": _text(p.get("city"), 80), "state": _text(p.get("state"), 10), "kind": _text(p.get("type"), 40),
            "holes_count": p.get("holes"), "par": p.get("par")}


def load_directory(session: Session, data: bytes, release: str) -> int:
    """Replace the directory with a release file (.ndjson or .ndjson.gz). Courses already added are not touched."""
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    rows: dict[str, dict] = {}
    for line in data.decode("utf-8").splitlines():
        if not line.strip():
            continue
        p = json.loads(line)
        p = p.get("properties", p)
        rows[str(p["id"])] = {
            **_summary(p), "address": _text(p.get("address"), 200), "phone": _text(p.get("phone"), 40),
            "website": _text(p.get("website"), 200), "scorecard": p.get("scorecard") or [],
            "release": release, "loaded_at": utcnow()}
    if not rows:
        raise ValueError("The course file is empty")
    session.execute(delete(CourseDirectoryEntry))
    session.execute(insert(CourseDirectoryEntry), list(rows.values()))
    return len(rows)


def status(session: Session) -> dict:
    n, release = session.execute(select(func.count(CourseDirectoryEntry.id), func.max(CourseDirectoryEntry.release))).one()
    return {"courses": n, "release": release, "attribution": ATTRIBUTION}


# ---------------- searching ----------------

def _with_added(session: Session, courses: list[dict]) -> list[dict]:
    ids = [c["source_id"] for c in courses]
    added = dict(session.execute(select(CourseSource.source_id, CourseSource.course_id).where(
        CourseSource.source == SOURCE, CourseSource.source_id.in_(ids))).all())
    return [{**c, "added_course_id": added.get(c["source_id"])} for c in courses]


def search(session: Session, q: str, state: str | None, limit: int, offset: int) -> dict:
    """Every word must appear in the course name or city; names starting with the search come first."""
    e = CourseDirectoryEntry
    name, city = func.lower(e.name), func.lower(func.coalesce(e.city, ""))
    stmt = select(e)
    for word in q.lower().split():
        stmt = stmt.where(or_(name.contains(word, autoescape=True), city.contains(word, autoescape=True)))
    if state:
        stmt = stmt.where(e.state == state.upper())
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    first = case((name.startswith(q.lower().strip(), autoescape=True), 0), else_=1)
    found = session.scalars(stmt.order_by(first, e.name, e.id).limit(limit).offset(offset))
    return {"total": total, "courses": _with_added(session, [
        {k: getattr(c, k) for k in ("source_id", "name", "city", "state", "kind", "holes_count", "par")} for c in found])}


def search_live(session: Session, q: str, state: str | None, limit: int, offset: int) -> dict:
    """Search OpenGolfAPI itself, for courses newer than the loaded release."""
    params = {"q": q, "limit": limit, "offset": offset, **({"state": state.upper()} if state else {})}
    found = _api("/api/v1/courses/search?" + urllib.parse.urlencode(params))
    return {"total": found.get("total", 0), "courses": _with_added(session, [_summary(c) for c in found.get("courses", [])])}


# ---------------- one course, ready for review ----------------

def _number(value, low: float, high: float):
    return value if isinstance(value, (int, float)) and low <= value <= high else None


def build_draft(d: dict) -> dict:
    """Turn a course record into the add-course form, listing everything a person must check or fill in."""
    issues: list[str] = []
    raw = {h.get("number") or h.get("hole"): h for h in (d.get("holes_data") or d.get("scorecard") or [])}
    size = d.get("holes") if d.get("holes") in (9, 18) else (9 if 0 < max(raw, default=0) <= 9 else 18)
    if set(raw) - set(range(1, size + 1)):
        issues.append(f"The source lists {len(raw)} holes; only holes 1 to {size} are used. "
                      "Check that this is the right layout.")
    holes = [{"number": n, "par": _number(raw.get(n, {}).get("par"), 3, 6),
              "stroke_index": _number(raw.get(n, {}).get("handicap_index"), 1, 18)} for n in range(1, size + 1)]
    if any(h["par"] is None for h in holes):
        issues.append("Some hole pars are missing.")
    given = [h["stroke_index"] for h in holes if h["stroke_index"] is not None]
    if len(given) < size:
        issues.append("Some hole handicaps are missing.")
    if len(set(given)) < len(given):
        issues.append("Some hole handicaps are repeated. Each hole needs a different number.")
    par = sum(h["par"] for h in holes) if all(h["par"] for h in holes) else None

    tees, unrated = [], []
    for t in d.get("tees") or []:
        tee_name = _text(t.get("tee_name"), 40) or "Tees"
        tee_par = t.get("par") or par
        if par and tee_par and abs(tee_par - par) > 2:  # e.g. an 18-hole rating on a 9-hole record
            issues.append(f"{tee_name} tees were left out: their par {tee_par} does not match these holes (par {par}).")
            continue
        rating, slope = _number(t.get("course_rating"), 20, 85), _number(t.get("slope"), 55, 155)
        if rating is None or slope is None:
            unrated.append(tee_name)
        wanted = {tee_name.lower(), str(t.get("tee_color") or "").lower()} - {""}
        yards = {}
        for n in range(1, size + 1):
            for key, value in (raw.get(n, {}).get("yardages") or {}).items():
                if key.lower() in wanted and _number(value, 30, 900):
                    yards[str(n)] = int(value)
        tees.append({"name": tee_name, "color": _text(t.get("tee_color"), 20),
                     "gender": "F" if str(t.get("gender")).lower().startswith("f") else "M",
                     "course_rating": rating, "slope": slope, "par": tee_par, "yardages": yards})
    if unrated:
        issues.append("Course rating or slope is missing for: " + ", ".join(dict.fromkeys(unrated)) + ".")
    if not tees:
        issues.append("No tees are listed. Add at least one from the scorecard.")
    return {"source_id": str(d["id"]), "attribution": ATTRIBUTION, "issues": issues,
            "facility_name": _text(d.get("course_name") or d.get("name"), 160), "course_name": f"{size} holes",
            "city": _text(d.get("city"), 80), "region_code": _text(d.get("state"), 10),
            "address": _text(d.get("address"), 200), "phone": _text(d.get("phone"), 40),
            "website": _text(d.get("website"), 200), "holes": holes, "tees": tees}


def draft(session: Session, source_id: str) -> dict:
    try:
        return build_draft(_api(f"/api/v1/courses/{source_id}"))
    except HTTPException as e:
        entry = session.scalar(select(CourseDirectoryEntry).where(CourseDirectoryEntry.source_id == source_id))
        if entry is None:
            raise
        out = build_draft({"id": entry.source_id, "name": entry.name, "city": entry.city, "state": entry.state,
                           "address": entry.address, "phone": entry.phone, "website": entry.website,
                           "holes": entry.holes_count, "scorecard": entry.scorecard})
        out["issues"].insert(0, f"{e.detail}, so tees, ratings and slopes could not be filled in.")
        return out
