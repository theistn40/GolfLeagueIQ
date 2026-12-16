"""GolfLeagueIQ Super Administrator: leagues, League Administrators and the master golfer list.

League Administrators appointed here have full control of their assigned league: players,
handicaps, roster uploads, the playing calendar and competitions.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import (
    AuditLog, EventRegistration, FinancialTransaction, Golfer, HoleScore, Notification, Organization,
    OrganizationMembership, Pairing, PlayerStatistic, Round,
)
from ..security import audit, current_user
from ..services import organizations as org_svc

router = APIRouter(prefix="/api/admin", tags=["super administrator"])


def superadmin(user: Golfer = Depends(current_user)) -> Golfer:
    if not user.is_superadmin:
        raise HTTPException(403, "GolfLeagueIQ Super Administrator only")
    return user


def _admin_dict(m: OrganizationMembership) -> dict:
    return {"golfer_id": m.golfer_id, "name": m.golfer.full_name, "email": m.golfer.email, "roles": m.roles}


@router.get("/organizations")
def all_organizations(user: Golfer = Depends(superadmin), session: Session = Depends(get_session)):
    out = []
    for org in session.scalars(select(Organization).order_by(Organization.name)):
        out.append({"id": org.id, "name": org.name, "kind": org.kind, "plan": org.plan,
                    "members": org_svc.active_member_count(session, org.id),
                    "max_golfers": org_svc.plan_limits(session, org)["max_golfers"],
                    "administrators": [_admin_dict(m) for m in org_svc.league_admins(session, org.id)]})
    return out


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
def create_league(body: NewLeague, user: Golfer = Depends(superadmin), session: Session = Depends(get_session)):
    org = org_svc.create_organization(session, user, body.name, body.kind, body.plan, body.plays_for_money,
                                      owner_membership=False)
    admin = _appoint(session, org, user, body.administrator) if body.administrator else None
    session.commit()
    return {"id": org.id, "name": org.name, "administrator": _admin_dict(admin) if admin else None}


@router.post("/organizations/{org_id}/administrators")
def add_league_admin(org_id: int, body: AdminPerson, user: Golfer = Depends(superadmin),
                     session: Session = Depends(get_session)):
    org = session.get(Organization, org_id)
    if org is None:
        raise HTTPException(404, "Organization not found")
    m = _appoint(session, org, user, body)
    session.commit()
    return _admin_dict(m)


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
