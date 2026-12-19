"""The individual golfer: profile, personal statistics, calendar, season standings."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import PLANS, settings
from ..db import get_session
from ..engine.calendar import to_ics
from ..engine.statistics import STANDING_BASES
from ..fileio.tables import export_table
from ..models import Event, Golfer, Season
from ..security import current_user, require, require_this_computer, supabase_user
from ..services import reporting
from ..services.organizations import set_ghin, set_handicap_index
from .common import file_response

router = APIRouter(prefix="/api", tags=["golfers"])


class SignupIn(BaseModel):
    first_name: str = Field(min_length=1)
    last_name: str = Field(min_length=1)
    email: str
    auth_user_id: str | None = None
    ghin_number: str | None = None
    handicap_index: float | None = Field(None, ge=-10, le=54)


@router.post("/golfers", tags=["golfers"])
def signup(body: SignupIn, request: Request, session: Session = Depends(get_session),
           authorization: str | None = Header(default=None)):
    """Create a universal golfer account (called after Supabase sign-up)."""
    auth_uid = body.auth_user_id
    if settings.auth_mode != "supabase":
        require_this_computer(request)
    if settings.auth_mode == "supabase":  # identity comes from the verified token, never the body
        if not authorization:
            raise HTTPException(401, "Sign in first")
        auth_uid = supabase_user(authorization.split(" ", 1)[-1].strip())["id"]
    if session.scalar(select(Golfer).where(Golfer.email == body.email.lower())):
        raise HTTPException(409, "An account with this email already exists")
    g = Golfer(first_name=body.first_name, last_name=body.last_name, email=body.email.lower(),
               auth_user_id=auth_uid)
    session.add(g)
    session.flush()
    set_ghin(session, g, body.ghin_number)
    set_handicap_index(session, g, body.handicap_index, "manual")
    session.commit()
    return {"id": g.id, "name": g.full_name}


@router.get("/auth/config", tags=["golfers"])
def auth_config():
    """How the sign-in page should work. The Supabase address and publishable key are public by design."""
    if settings.auth_mode != "supabase":
        return {"mode": settings.auth_mode}
    return {"mode": "supabase", "supabase_url": settings.supabase_url, "anon_key": settings.supabase_anon_key}


@router.get("/me")
def me(user: Golfer = Depends(current_user)):
    return {"id": user.id, "name": user.full_name, "email": user.email, "handicap_index": user.handicap_index,
            "ghin_number": user.ghin.ghin_number if user.ghin else None, "is_superadmin": user.is_superadmin,
            "memberships": [{"organization_id": m.organization_id, "organization": m.organization.name,
                             "roles": m.roles, "points_quota": m.points_quota, "division": m.division,
                             "league_handicap": m.league_handicap} for m in user.memberships]}


@router.get("/me/stats")
def my_stats(year: int | None = None, org_id: int | None = None, user: Golfer = Depends(current_user),
             session: Session = Depends(get_session)):
    return reporting.personal_stats(session, user, year, org_id)


def _league_entries(session: Session, entries: list, org_id: int | None) -> list:
    """Only the dates of the league being viewed. Clashes are still found across all of the golfer's own leagues."""
    if not org_id:
        return entries
    ids = {f"event-{i}" for i in session.scalars(select(Event.id).where(Event.organization_id == org_id))}
    return [e for e in entries if e.uid in ids]


@router.get("/me/calendar")
def my_calendar(org_id: int | None = None, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    entries, conflicts = reporting.golfer_calendar(session, user)
    return {"entries": [{"uid": e.uid, "title": e.title, "start": e.start, "end": e.end, "location": e.location}
                        for e in _league_entries(session, entries, org_id)],
            "conflicts": [[a.uid, b.uid] for a, b in conflicts]}


@router.get("/me/calendar.ics")
def my_calendar_ics(org_id: int | None = None, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Import into Apple Calendar, Google Calendar or Microsoft Outlook."""
    entries = _league_entries(session, reporting.golfer_calendar(session, user)[0], org_id)
    return Response(to_ics(entries, f"GolfLeagueIQ — {user.full_name}"), media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="golfleagueiq.ics"'})


@router.get("/seasons/{season_id}/standings")
def season_standings(season_id: int, basis: str = "dogfight_cumulative", division: str | None = None,
                     format: str | None = Query(None, pattern="^(csv|xlsx|txt|pdf)$"),
                     user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    season = session.get(Season, season_id)
    if season is None:
        raise HTTPException(404, "Season not found")
    require(session, user, season.organization_id, "view_league")
    try:
        rows = reporting.standings(session, season, basis, division)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not format:
        return {"basis": basis, "label": STANDING_BASES[basis][0], "rows": rows}
    data, media = export_table(format, f"{season.name} — {STANDING_BASES[basis][0]}",
                               ["Pos", "Golfer", "Value", "Rounds", "Qualified"],
                               [[(("T" if r["tied"] else "") + str(r["position"])) if r["qualified"] else "-",
                                 r["name"], r["value"], r["rounds"], "Yes" if r["qualified"] else "No"] for r in rows])
    return file_response(data, media, f"standings-{basis}.{format}")


@router.get("/standings/bases")
def standing_bases():
    return {k: v[0] for k, v in STANDING_BASES.items()}


@router.get("/plans")
def plans():
    return PLANS
