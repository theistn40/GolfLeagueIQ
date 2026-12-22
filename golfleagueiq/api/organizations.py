"""Leagues & groups, roster, rules, seasons, finances, import/export."""

from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..db import get_session
from ..engine.calendar import weekly_dates
from ..fileio.roster import template_rows
from ..fileio.tables import export_table
from ..models import (
    ROLES, AuditLog, CourseTee, Event, EventRegistration, FinancialTransaction, Golfer, HandicapHistory, Organization, OrganizationMembership,
    QuotaHistory, RecurringSchedule, Season,
)
from ..security import audit, current_user, has_capability, require
from ..services import league_day, notify, organizations as org_svc, reporting, schedule as sched_svc
from ..services.invitations import send_invitation, site_address
from ..services.roster_io import export_roster, import_roster
from .common import file_response, get_org, money

router = APIRouter(prefix="/api/organizations", tags=["organizations"])


# Leagues are created only by the Super Administrator (POST /api/admin/organizations),
# never self-service: each league is a paid subscription.


@router.get("")
def my_orgs(user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    ms = session.scalars(select(OrganizationMembership).where(OrganizationMembership.golfer_id == user.id)).all()
    out = [{"id": m.organization.id, "name": m.organization.name, "kind": m.organization.kind,
            "roles": m.roles, "plan": m.organization.plan} for m in ms]
    if user.is_superadmin:  # the Super Administrator can open every league
        mine = {o["id"] for o in out}
        out += [{"id": o.id, "name": o.name, "kind": o.kind, "roles": ["super_admin"], "plan": o.plan}
                for o in session.scalars(select(Organization).order_by(Organization.name)) if o.id not in mine]
    return out


@router.get("/{org_id}")
def org_detail(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    org = get_org(session, user, org_id)
    limits = org_svc.plan_limits(session, org)
    return {"id": org.id, "name": org.name, "kind": org.kind, "plan": org.plan, "plan_limits": limits,
            "plays_for_money": org.plays_for_money, "members": org_svc.active_member_count(session, org.id)}


# ---------------- rules ----------------

class RulesIn(BaseModel):
    handicap_allowance_pct: float | None = Field(None, ge=0, le=100)
    dogfight: dict | None = None
    quota: dict | None = None
    skins: dict | None = None
    game_payout: dict | None = None
    divisions: list[dict] | None = None
    division_basis: str | None = Field(None, pattern="^(handicap|quota|manual)$")
    game_fee_cents: int | None = Field(None, ge=0)
    skins_fee_cents: int | None = Field(None, ge=0)
    game_payout_basis: str | None = Field(None, pattern="^(division|field)$")


def _rules_dict(r) -> dict:
    return {k: getattr(r, k) for k in ("version", "handicap_allowance_pct", "dogfight", "quota", "skins",
                                       "game_payout", "divisions", "division_basis", "game_fee_cents",
                                       "skins_fee_cents", "game_payout_basis")}


@router.get("/{org_id}/rules")
def get_rules(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    return _rules_dict(get_org(session, user, org_id).rules)


@router.put("/{org_id}/rules")
def put_rules(org_id: int, body: RulesIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    org = get_org(session, user, org_id, "manage_org")
    try:
        rules, warnings = org_svc.update_rules(session, org, user, body.model_dump(exclude_none=True))
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    session.commit()
    return {**_rules_dict(rules), "warnings": warnings}


# ---------------- roster ----------------

class MemberIn(BaseModel):
    golfer_id: int | None = None  # existing universal golfer
    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None
    phone: str | None = None
    ghin_number: str | None = None
    handicap_index: float | None = Field(None, ge=-10, le=54)
    roles: list[str] = ["golfer"]
    is_guest: bool = False


class MemberPatch(BaseModel):
    first_name: str | None = Field(None, min_length=1)
    last_name: str | None = Field(None, min_length=1)
    email: str | None = None
    phone: str | None = None
    ghin_number: str | None = None
    roles: list[str] | None = None
    status: str | None = Field(None, pattern="^(active|inactive|guest)$")
    league_handicap: float | None = None
    points_quota: int | None = None
    division: str | None = None
    member_category: str | None = None
    handicap_index: float | None = Field(None, ge=-10, le=54)
    tee_name: str | None = Field(None, max_length=40)  # the tees this golfer usually plays; empty = the date's tees


@router.get("/{org_id}/tee-names")
def tee_names(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Tee names on the courses this league plays (its playing dates and schedules), for the roster's tee box."""
    get_org(session, user, org_id)
    course_ids = set(session.scalars(select(Event.course_id).where(Event.organization_id == org_id)))
    course_ids |= {c for c in session.scalars(select(RecurringSchedule.course_id).where(
        RecurringSchedule.organization_id == org_id)) if c}
    names: dict[str, int] = {}
    for t in session.scalars(select(CourseTee).where(CourseTee.course_id.in_(course_ids))):
        length = sum((t.yardages or {}).values()) or int(t.course_rating * 100)
        names[t.name] = max(names.get(t.name, 0), length)
    return sorted(names, key=lambda n: -names[n])  # longest tees first


def _member_dict(m: OrganizationMembership) -> dict:
    g = m.golfer
    return {"membership_id": m.id, "golfer_id": g.id, "first_name": g.first_name, "last_name": g.last_name,
            "name": g.full_name, "email": g.email, "phone": g.phone,
            "ghin_number": g.ghin.ghin_number if g.ghin else None, "handicap_index": g.handicap_index,
            "league_handicap": m.league_handicap, "points_quota": m.points_quota, "division": m.division,
            "member_category": m.member_category, "tee_name": m.tee_name, "roles": m.roles, "status": m.status, "signed_up": bool(g.auth_user_id)}


def _guard_admin_role(user: Golfer, old_roles: list[str], new_roles: list[str]) -> None:
    """Only the GolfLeagueIQ Super Administrator appoints or removes League Administrators."""
    if ("league_admin" in old_roles) != ("league_admin" in new_roles) and not user.is_superadmin:
        raise HTTPException(403, "Only the GolfLeagueIQ Super Administrator can appoint or remove League Administrators")


@router.get("/{org_id}/members")
def list_members(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Email and phone are visible only to administrators (Super Administrator and this
    league's administrators) and to each golfer for their own record."""
    get_org(session, user, org_id)
    ms = session.scalars(select(OrganizationMembership).join(Golfer).where(
        OrganizationMembership.organization_id == org_id).order_by(Golfer.last_name, Golfer.first_name)).all()
    show_contact = has_capability(session, user, org_id, "manage_roster")
    out = []
    for m in ms:
        d = _member_dict(m)
        if not show_contact and m.golfer_id != user.id:
            d["email"] = d["phone"] = None
        out.append(d)
    return out


@router.post("/{org_id}/members")
def add_member(org_id: int, body: MemberIn, request: Request, user: Golfer = Depends(current_user),
               session: Session = Depends(get_session)):
    org = get_org(session, user, org_id, "manage_roster")
    if bad := set(body.roles) - set(ROLES):
        raise HTTPException(400, f"Unknown roles {sorted(bad)}")
    _guard_admin_role(user, [], body.roles)
    org_svc.check_roster_capacity(session, org, 1)
    org_svc.check_admin_capacity(session, org, body.roles, None)
    if body.golfer_id and not user.is_superadmin:  # an account number is not proof of knowing the golfer
        raise HTTPException(403, "Add the golfer by name and email")
    existed = bool(body.golfer_id) or bool(body.email and session.scalar(
        select(Golfer).where(func.lower(Golfer.email) == body.email.strip().lower())))
    # a golfer who already has an account (same email) joins with their universal profile
    golfer = org_svc.find_or_create_golfer(session, body.email, body.first_name, body.last_name, body.golfer_id)
    if not existed:
        golfer.phone, golfer.is_guest = body.phone, body.is_guest
        org_svc.set_ghin(session, golfer, body.ghin_number)
        org_svc.set_handicap_index(session, golfer, body.handicap_index, "manual")
    if session.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == org_id, OrganizationMembership.golfer_id == golfer.id)):
        raise HTTPException(409, "Golfer is already a member")
    m = OrganizationMembership(organization_id=org_id, golfer_id=golfer.id, roles=body.roles,
                               status="guest" if body.is_guest else "active")
    session.add(m)
    audit(session, org_id, user, "add", "membership", None, {"golfer_id": golfer.id})
    session.commit()
    session.refresh(m)
    invitation = send_invitation(session, user, golfer, org_id, site_address(request)) if golfer.email else None
    return {**_member_dict(m), "invitation": invitation}


@router.post("/{org_id}/members/{golfer_id}/invite")
def invite_member(org_id: int, golfer_id: int, request: Request, user: Golfer = Depends(current_user),
                  session: Session = Depends(get_session)):
    """Email (again) a sign-in link to a member of this league who has not signed in yet."""
    get_org(session, user, org_id, "manage_roster")
    m = session.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.golfer_id == golfer_id))
    if m is None:
        raise HTTPException(404, "Member not found")
    return send_invitation(session, user, m.golfer, org_id, site_address(request))


@router.patch("/{org_id}/members/{golfer_id}")
def patch_member(org_id: int, golfer_id: int, body: MemberPatch, user: Golfer = Depends(current_user),
                 session: Session = Depends(get_session)):
    org = get_org(session, user, org_id)
    m = session.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.golfer_id == golfer_id))
    if m is None:
        raise HTTPException(404, "Member not found")
    changes = body.model_dump(exclude_unset=True)
    hcp_fields = {"league_handicap", "points_quota", "handicap_index"}
    if set(changes) & hcp_fields:
        require(session, user, org_id, "manage_handicaps")
    if set(changes) - hcp_fields:
        require(session, user, org_id, "manage_roster")
    if "roles" in changes:
        if bad := set(changes["roles"]) - set(ROLES):
            raise HTTPException(400, f"Unknown roles {sorted(bad)}")
        _guard_admin_role(user, m.roles or [], changes["roles"])
        org_svc.check_admin_capacity(session, org, changes["roles"], m.id)
    # universal profile fields (shared by every league the golfer plays in)
    if "email" in changes:
        org_svc.set_email(session, m.golfer, changes.pop("email"))
    if "ghin_number" in changes:
        org_svc.set_ghin(session, m.golfer, changes.pop("ghin_number") or None)
    for fld in ("first_name", "last_name", "phone"):
        if fld in changes:
            setattr(m.golfer, fld, changes.pop(fld))
    if "handicap_index" in changes:
        org_svc.set_handicap_index(session, m.golfer, changes.pop("handicap_index"), "manual")
    if changes.get("points_quota") is not None and changes["points_quota"] != m.points_quota:
        session.add(QuotaHistory(golfer_id=golfer_id, organization_id=org_id, old_quota=m.points_quota,
                                 new_quota=changes["points_quota"], reason="manual"))
    if "league_handicap" in changes and changes["league_handicap"] is not None:
        session.add(HandicapHistory(golfer_id=golfer_id, organization_id=org_id, kind="league",
                                    value=changes["league_handicap"], source="manual"))
    for k, v in changes.items():
        setattr(m, k, v)
    audit(session, org_id, user, "update", "membership", m.id, {k: str(v) for k, v in changes.items()})
    session.commit()
    return _member_dict(m)


@router.delete("/{org_id}/members/{golfer_id}")
def remove_member(org_id: int, golfer_id: int, user: Golfer = Depends(current_user),
                  session: Session = Depends(get_session)):
    """Remove a player from this league. The golfer's universal account, other leagues and
    historical results are kept; upcoming registrations in this league are cancelled."""
    get_org(session, user, org_id, "manage_roster")
    m = session.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.golfer_id == golfer_id))
    if m is None:
        raise HTTPException(404, "Member not found")
    _guard_admin_role(user, m.roles or [], [])
    if golfer_id == user.id and not user.is_superadmin:
        raise HTTPException(400, "You cannot remove yourself")
    live = session.scalar(select(EventRegistration).join(Event).where(
        EventRegistration.golfer_id == golfer_id, Event.organization_id == org_id,
        EventRegistration.status == "confirmed", Event.status.in_(("live", "calculated", "approved"))))
    if live:
        raise HTTPException(409, "The golfer is playing in an event that is not closed yet; remove them after it closes")
    cancelled = 0
    for reg in session.scalars(select(EventRegistration).join(Event).where(
            EventRegistration.golfer_id == golfer_id, Event.organization_id == org_id,
            Event.status.in_(("scheduled", "registration_open", "locked")))):
        session.delete(reg)
        cancelled += 1
    name = m.golfer.full_name
    session.delete(m)
    audit(session, org_id, user, "remove", "membership", None, {"golfer_id": golfer_id, "name": name})
    session.commit()
    return {"removed": name, "registrations_cancelled": cancelled}


class EmailIn(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20000)
    golfer_ids: list[int] | None = Field(None, description="Omit to email every active member")


@router.post("/{org_id}/email")
def email_members(org_id: int, body: EmailIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Email league members (BCC). Administrators only, since it uses private addresses."""
    get_org(session, user, org_id, "manage_roster")
    ms = session.scalars(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.status != "inactive")).all()
    if body.golfer_ids is not None:
        wanted = set(body.golfer_ids)
        ms = [m for m in ms if m.golfer_id in wanted]
    if not ms:
        raise HTTPException(400, "No recipients")
    out = notify.email_golfers(session, org_id, [m.golfer for m in ms], body.subject, body.body)
    audit(session, org_id, user, "email", "notification", None,
          {"subject": body.subject, "recipients": out["recipients"], "sent": out["sent"]})
    session.commit()
    return out


# ---------------- import / export ----------------

@router.post("/{org_id}/roster/import")
async def roster_import(
    org_id: int,
    file: UploadFile = File(...),
    dry_run: bool = Query(True, description="Preview only; set false to apply"),
    update_existing: bool = True,
    handicaps_only: bool = Query(False, description="Maintenance: update handicaps/quotas of existing members only"),
    user: Golfer = Depends(current_user), session: Session = Depends(get_session),
):
    org = get_org(session, user, org_id, "manage_handicaps" if handicaps_only else "manage_roster")
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "File too large (10 MB max)")
    return import_roster(session, org, user, file.filename or "upload.csv", data, dry_run, update_existing, handicaps_only)


@router.get("/{org_id}/roster/export")
def roster_export(org_id: int, format: str = Query("csv", pattern="^(csv|xlsx|txt|pdf)$"),
                  user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    org = get_org(session, user, org_id)
    from ..security import has_capability
    data, media = export_roster(session, org, format, include_contact=has_capability(session, user, org_id, "manage_roster"))
    return file_response(data, media, f"{org.name}-roster.{format}")


@router.get("/{org_id}/roster/template")
def roster_template(org_id: int, format: str = Query("xlsx", pattern="^(csv|xlsx|txt|pdf)$"),
                    user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id)
    headers, rows = template_rows()
    data, media = export_table(format, "GolfLeagueIQ roster import template", headers, rows)
    return file_response(data, media, f"roster-template.{format}")


# ---------------- seasons & schedules ----------------

class SeasonIn(BaseModel):
    name: str
    start_date: date
    end_date: date
    standings_config: dict = {}


@router.post("/{org_id}/seasons")
def create_season(org_id: int, body: SeasonIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id, "manage_events")
    s = Season(organization_id=org_id, **body.model_dump())
    session.add(s)
    session.commit()
    return {"id": s.id, "name": s.name}


@router.get("/{org_id}/seasons")
def list_seasons(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id)
    return [{"id": s.id, "name": s.name, "start_date": s.start_date, "end_date": s.end_date}
            for s in session.scalars(select(Season).where(Season.organization_id == org_id))]


class ScheduleIn(BaseModel):
    name: str
    season_id: int
    weekday: int = Field(ge=0, le=6)
    start_time: str = Field(pattern=r"^\d{2}:\d{2}$")
    course_id: int
    tee_id: int
    skip_dates: list[date] = []
    start_type: str = Field("tee_times", pattern="^(tee_times|shotgun)$")
    start_holes: list[int] | None = Field(None, max_length=72)  # shotgun: group 1's starting hole, group 2's, ...
    competitions: list[dict] | None = None


@router.post("/{org_id}/schedules")
def create_recurring_schedule(org_id: int, body: ScheduleIn, user: Golfer = Depends(current_user),
                              session: Session = Depends(get_session)):
    """Recurring weekly schedule: generates one event per playing date for the season."""
    org = get_org(session, user, org_id, "manage_events")
    season = session.get(Season, body.season_id)
    if season is None or season.organization_id != org_id:
        raise HTTPException(404, "Season not found")
    sched = RecurringSchedule(organization_id=org_id, season_id=season.id, name=body.name, weekday=body.weekday,
                              start_time=body.start_time, course_id=body.course_id, tee_id=body.tee_id)
    session.add(sched)
    session.flush()
    hh, mm = map(int, body.start_time.split(":"))
    created = []
    for d in weekly_dates(season.start_date, season.end_date, body.weekday, set(body.skip_dates)):
        ev = league_day.create_event(session, org, user, {
            "name": f"{body.name} — {d:%b %d}", "course_id": body.course_id, "tee_id": body.tee_id,
            "start_at": datetime(d.year, d.month, d.day, hh, mm), "season_id": season.id,
            "schedule_id": sched.id, "competitions": body.competitions,
            "start_type": body.start_type, "start_holes": body.start_holes})
        created.append(ev.id)
    session.commit()
    return {"schedule_id": sched.id, "events_created": len(created), "event_ids": created}


WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@router.get("/{org_id}/schedules")
def list_schedules(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id)
    out = []
    for s in session.scalars(select(RecurringSchedule).where(RecurringSchedule.organization_id == org_id)):
        out.append({"id": s.id, "name": s.name, "season_id": s.season_id, "weekday": s.weekday,
                    "weekday_name": WEEKDAYS[s.weekday], "start_time": s.start_time, "course_id": s.course_id,
                    "tee_id": s.tee_id, "upcoming_dates": len(sched_svc.future_events(session, s))})
    return out


@router.get("/{org_id}/events")
def list_events(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id)
    evs = session.scalars(select(Event).where(Event.organization_id == org_id).order_by(Event.start_at).options(
        selectinload(Event.registrations), selectinload(Event.competitions))).all()
    return [{"id": e.id, "name": e.name, "start_at": e.start_at, "status": e.status,
             "start_type": e.start_type, "games": [c.competition_type for c in e.competitions],
             "signup_deadline": league_day.signup_deadline(e), "course": e.course.name, "registered": sum(1 for r in e.registrations if r.status == "confirmed")}
            for e in evs]


# ---------------- finances ----------------

class TransactionIn(BaseModel):
    category: str = Field(pattern="^(dues|greens_fee|cart_fee|expense|sponsorship|refund|admin_fee|game_entry|skins_entry)$")
    amount_cents: int  # receipts positive, disbursements negative
    golfer_id: int | None = None
    season_id: int | None = None
    description: str | None = None
    transaction_date: date | None = None


@router.post("/{org_id}/transactions")
def add_transaction(org_id: int, body: TransactionIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id, "manage_finances")
    if body.golfer_id and not session.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == org_id, OrganizationMembership.golfer_id == body.golfer_id)):
        raise HTTPException(400, "That golfer is not in this league")
    t = FinancialTransaction(organization_id=org_id, **body.model_dump(exclude_none=True))
    session.add(t)
    session.flush()
    audit(session, org_id, user, "create", "financial_transaction", t.id, {"amount_cents": t.amount_cents})
    session.commit()
    return {"id": t.id}


@router.get("/{org_id}/transactions")
def list_transactions(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id, "view_finances")
    txs = session.scalars(select(FinancialTransaction).where(FinancialTransaction.organization_id == org_id)
                          .order_by(FinancialTransaction.transaction_date, FinancialTransaction.id)).all()
    return [{"id": t.id, "date": t.transaction_date, "category": t.category, "amount_cents": t.amount_cents,
             "golfer_id": t.golfer_id, "event_id": t.event_id, "description": t.description} for t in txs]


@router.get("/{org_id}/treasurer-report")
def treasurer(org_id: int, start: date | None = None, end: date | None = None,
              format: str | None = Query(None, pattern="^(csv|xlsx|txt|pdf)$"),
              user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    org = get_org(session, user, org_id, "view_finances")
    rep = reporting.treasurer_report(session, org_id, start, end)
    if not format:
        return rep
    rows = [[c["label"], money(c["receipts_cents"]), money(c["disbursements_cents"])] for c in rep["categories"]]
    rows += [["Opening balance", money(rep["opening_balance_cents"]), ""],
             ["Total", money(rep["receipts_cents"]), money(rep["disbursements_cents"])],
             ["Closing balance", money(rep["closing_balance_cents"]), ""]]
    data, media = export_table(format, f"{org.name} — Treasurer Report", ["Category", "Receipts", "Disbursements"], rows,
                               f"Period {start or 'start'} to {end or 'today'}")
    return file_response(data, media, f"treasurer-report.{format}")


@router.get("/{org_id}/audit-log")
def audit_log(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id, "manage_org")
    rows = session.scalars(select(AuditLog).where(AuditLog.organization_id == org_id)
                           .order_by(AuditLog.id.desc()).limit(500)).all()
    return [{"at": r.created_at, "actor_id": r.actor_id, "action": r.action, "entity": r.entity,
             "entity_id": r.entity_id, "details": r.details} for r in rows]
