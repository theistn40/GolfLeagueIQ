"""GolfLeagueIQ Super Administrator: leagues, League Administrators and the master golfer list.

League Administrators appointed here have full control of their assigned league: players,
handicaps, roster uploads, the playing calendar and competitions.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from ..db import Base, get_session
from ..models import (
    AuditLog, Event, EventRegistration, FinancialTransaction, Golfer, HoleScore, Notification, Organization,
    OrganizationMembership, Pairing, PlayerStatistic, Round,
)
from ..security import audit, current_user
from ..services import organizations as org_svc
from ..services.invitations import send_invitation, site_address

router = APIRouter(prefix="/api/admin", tags=["super administrator"])


def superadmin(user: Golfer = Depends(current_user)) -> Golfer:
    if not user.is_superadmin:
        raise HTTPException(403, "GolfLeagueIQ Super Administrator only")
    return user


def any_admin(user: Golfer = Depends(current_user), session: Session = Depends(get_session)) -> Golfer:
    """The Super Administrator, or a League Administrator of at least one league. Players are refused."""
    if user.is_superadmin:
        return user
    runs = any("league_admin" in (m.roles or []) and m.status != "inactive" for m in session.scalars(
        select(OrganizationMembership).where(OrganizationMembership.golfer_id == user.id)))
    if not runs:
        raise HTTPException(403, "Administrators only")
    return user


# ---------------- League Administrator training slides ----------------
# The slides are PNG exports of training/league-admin-training.pptx (PowerPoint: File > Export > PNG).
# They are served through the API, never as static files, so only administrators can open them.

TRAINING_DIR = Path(__file__).resolve().parent.parent / "training"
TRAINING_DECK = TRAINING_DIR / "league-admin-training.pptx"


def _training_slides() -> list[Path]:
    return sorted(TRAINING_DIR.glob("slide*.png"))


@router.get("/training")
def training(user: Golfer = Depends(any_admin)):
    return {"title": "GolfLeagueIQ for League Administrators", "slides": len(_training_slides()),
            "deck": TRAINING_DECK.is_file()}


@router.get("/training/slides/{number}")
def training_slide(number: int, user: Golfer = Depends(any_admin)):
    slides = _training_slides()
    if not 1 <= number <= len(slides):
        raise HTTPException(404, "No such slide")
    return FileResponse(slides[number - 1], media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/training/deck")
def training_deck(user: Golfer = Depends(any_admin)):
    if not TRAINING_DECK.is_file():
        raise HTTPException(404, "The training deck is not on the server")
    return FileResponse(TRAINING_DECK, filename="GolfLeagueIQ League Administrator Training.pptx",
                        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation")


def _admin_dict(m: OrganizationMembership) -> dict:
    return {"golfer_id": m.golfer_id, "name": m.golfer.full_name, "email": m.golfer.email, "roles": m.roles,
            "signed_up": bool(m.golfer.auth_user_id)}


@router.get("/organizations")
def all_organizations(user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """The Super Administrator sees every league; a League Administrator sees only the leagues they run."""
    orgs = select(Organization).order_by(Organization.name)
    if not user.is_superadmin:
        mine = [m.organization_id for m in session.scalars(select(OrganizationMembership).where(
            OrganizationMembership.golfer_id == user.id)) if "league_admin" in (m.roles or []) and m.status != "inactive"]
        if not mine:
            raise HTTPException(403, "Administrators only")
        orgs = orgs.where(Organization.id.in_(mine))
    out = []
    for org in session.scalars(orgs):
        out.append({"id": org.id, "name": org.name, "kind": org.kind, "plan": org.plan,
                    "members": org_svc.active_member_count(session, org.id),
                    "max_golfers": org_svc.plan_limits(session, org)["max_golfers"],
                    "playing_dates": session.scalar(select(func.count()).select_from(Event).where(Event.organization_id == org.id)),
                    "rounds": session.scalar(select(func.count()).select_from(Round).where(Round.organization_id == org.id)),
                    "administrators": [_admin_dict(m) for m in org_svc.league_admins(session, org.id)]})
    return out


@router.delete("/organizations/{org_id}")
def delete_league(org_id: int, confirm_name: str, user: Golfer = Depends(superadmin), session: Session = Depends(get_session)):
    """Permanently delete a league with its roster, schedule, scores, money records, messages and photos.
    The golfers' accounts stay, as do their memberships in other leagues."""
    org = session.get(Organization, org_id)
    if org is None:
        raise HTTPException(404, "Organization not found")
    if confirm_name.strip().lower() != org.name.strip().lower():
        raise HTTPException(400, "Type the league's name exactly to confirm")
    events = select(Event.id).where(Event.organization_id == org_id)
    rounds = select(Round.id).where(Round.organization_id == org_id)
    pairings = select(Pairing.id).where(Pairing.event_id.in_(events))
    for table in reversed(Base.metadata.sorted_tables):  # children before parents
        cols = table.c
        if "organization_id" in cols and cols.organization_id.nullable:  # history kept, unlinked from the league
            session.execute(update(table).where(cols.organization_id == org_id).values(organization_id=None))
        elif "organization_id" in cols:
            session.execute(delete(table).where(cols.organization_id == org_id))
        elif "event_id" in cols:
            session.execute(delete(table).where(cols.event_id.in_(events)))
        elif "round_id" in cols:
            session.execute(delete(table).where(cols.round_id.in_(rounds)))
        elif "pairing_id" in cols:
            session.execute(delete(table).where(cols.pairing_id.in_(pairings)))
    session.execute(delete(Organization).where(Organization.id == org_id))
    audit(session, None, user, "delete", "organization", org_id, {"name": org.name})
    session.commit()
    return {"ok": True, "deleted": org.name}


class AdminPerson(BaseModel):
    golfer_id: int | None = None
    email: str | None = None
    first_name: str | None = None
    last_name: str | None = None


class NewLeague(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    kind: str = Field("league", pattern="^(league|group|association)$")
    plan: str = "golf_association"
    plays_for_money: bool = True
    administrator: AdminPerson | None = None


def _appoint(session: Session, org: Organization, actor: Golfer, person: AdminPerson) -> OrganizationMembership:
    golfer = org_svc.find_or_create_golfer(session, person.email, person.first_name, person.last_name, person.golfer_id)
    m = session.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org.id, OrganizationMembership.golfer_id == golfer.id))
    if m and "league_admin" in (m.roles or []):
        raise HTTPException(409, f"{golfer.full_name} is already a League Administrator of {org.name}")
    org_svc.check_admin_capacity(session, org, ["league_admin"], m.id if m else None)
    if m is None:
        org_svc.check_roster_capacity(session, org, 1)
        m = OrganizationMembership(organization_id=org.id, golfer_id=golfer.id, roles=["league_admin", "golfer"])
        session.add(m)
    else:
        m.roles = sorted(set(m.roles or []) | {"league_admin"})
        m.status = "active"
    session.flush()
    audit(session, org.id, actor, "appoint", "league_admin", golfer.id, {"email": golfer.email})
    return m


@router.post("/organizations")
def create_league(body: NewLeague, request: Request, user: Golfer = Depends(superadmin),
                  session: Session = Depends(get_session)):
    org = org_svc.create_organization(session, user, body.name, body.kind, body.plan, body.plays_for_money,
                                      owner_membership=False)
    admin = _appoint(session, org, user, body.administrator) if body.administrator else None
    session.commit()
    invitation = send_invitation(session, user, admin.golfer, org.id, site_address(request)) if admin else None
    return {"id": org.id, "name": org.name, "administrator": _admin_dict(admin) if admin else None, "invitation": invitation}


@router.post("/organizations/{org_id}/administrators")
def add_league_admin(org_id: int, body: AdminPerson, request: Request, user: Golfer = Depends(superadmin),
                     session: Session = Depends(get_session)):
    org = session.get(Organization, org_id)
    if org is None:
        raise HTTPException(404, "Organization not found")
    m = _appoint(session, org, user, body)
    session.commit()
    return {**_admin_dict(m), "invitation": send_invitation(session, user, m.golfer, org.id, site_address(request))}


@router.delete("/organizations/{org_id}/administrators/{golfer_id}")
def remove_league_admin(org_id: int, golfer_id: int, user: Golfer = Depends(superadmin),
                        session: Session = Depends(get_session)):
    """Revokes League Administrator rights; the golfer stays on the roster."""
    m = session.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.golfer_id == golfer_id))
    if m is None or "league_admin" not in (m.roles or []):
        raise HTTPException(404, "Not a League Administrator of this organization")
    m.roles = [r for r in m.roles if r != "league_admin"] or ["golfer"]
    audit(session, org_id, user, "revoke", "league_admin", golfer_id)
    session.commit()
    return {"ok": True}


@router.get("/golfers")
def search_golfers(q: str = "", user: Golfer = Depends(superadmin), session: Session = Depends(get_session)):
    stmt = select(Golfer).order_by(Golfer.last_name, Golfer.first_name).limit(200)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(Golfer.first_name).like(like), func.lower(Golfer.last_name).like(like),
                              func.lower(Golfer.email).like(like)))
    return [{"id": g.id, "name": g.full_name, "email": g.email, "phone": g.phone, "handicap_index": g.handicap_index,
             "is_superadmin": g.is_superadmin,
             "leagues": [{"id": m.organization_id, "name": m.organization.name, "roles": m.roles} for m in g.memberships]}
            for g in session.scalars(stmt)]


@router.delete("/golfers/{golfer_id}")
def delete_golfer(golfer_id: int, user: Golfer = Depends(superadmin), session: Session = Depends(get_session)):
    """Permanently delete a golfer account. Refused when the golfer has played rounds or has
    financial records: historical results must be retained (remove them from leagues instead)."""
    g = session.get(Golfer, golfer_id)
    if g is None:
        raise HTTPException(404, "Golfer not found")
    if g.id == user.id:
        raise HTTPException(400, "You cannot delete your own account")
    history = (session.scalar(select(func.count()).select_from(Round).where(Round.golfer_id == g.id))
               or session.scalar(select(func.count()).select_from(FinancialTransaction).where(FinancialTransaction.golfer_id == g.id))
               or session.scalar(select(func.count()).select_from(PlayerStatistic).where(PlayerStatistic.golfer_id == g.id))
               or session.scalar(select(func.count()).select_from(HoleScore).where(HoleScore.entered_by == g.id)))
    if history:
        raise HTTPException(409, f"{g.full_name} has playing or financial history. Remove them from their leagues instead.")
    for m in list(g.memberships):
        session.delete(m)
    for r in session.scalars(select(EventRegistration).where(EventRegistration.golfer_id == g.id)):
        session.delete(r)
    for n in session.scalars(select(Notification).where(Notification.golfer_id == g.id)):
        session.delete(n)
    for a in session.scalars(select(AuditLog).where(AuditLog.actor_id == g.id)):
        a.actor_id = None
    for p in session.scalars(select(Pairing)):
        if g.id in (p.golfer_ids or []) or p.scorekeeper_id == g.id:
            p.golfer_ids = [x for x in p.golfer_ids if x != g.id]
            p.scorekeeper_id = None if p.scorekeeper_id == g.id else p.scorekeeper_id
    audit(session, None, user, "delete", "golfer", g.id, {"name": g.full_name})
    session.delete(g)
    session.commit()
    return {"ok": True}
