from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import PLANS
from ..engine.dogfight import DogfightConfig, double_compensation_warning
from ..engine.payouts import PayoutRule
from ..engine.quota import QuotaConfig
from ..engine.skins import SkinsConfig
from ..models import (
    ADMIN_ROLES, Golfer, GolferGhinAccount, HandicapHistory, Organization, OrganizationMembership,
    OrganizationRules, Subscription,
)
from ..security import audit

DEFAULT_RULES = {
    "dogfight": DogfightConfig.from_dict({"method": "make_points"}).to_dict(),
    "quota": {"method": "manual"},
    "skins": {"scoring_basis": "gross", "minimum_qualifying": "birdie", "carryover": False,
              "weighting": "equal", "max_strokes_per_hole": 1, "field": "all"},
    "game_payout": {"mode": "percent", "places": [50, 30, 20], "admin_deduction_cents": 0,
                    "unawarded": "carryover"},
}


def create_organization(session: Session, owner: Golfer, name: str, kind: str, plan: str,
                        plays_for_money: bool = True, owner_membership: bool = True) -> Organization:
    """owner_membership=False: a Super Administrator creates a league for a customer
    without joining it, then appoints its League Administrators."""
    if plan not in PLANS:
        raise HTTPException(400, f"Unknown plan {plan!r}")
    org = Organization(name=name, kind=kind, plan=plan, plays_for_money=plays_for_money)
    session.add(org)
    session.flush()
    session.add(OrganizationRules(organization_id=org.id, **DEFAULT_RULES))
    session.add(Subscription(organization_id=org.id, plan=plan, status="trialing"))
    if owner_membership:
        session.add(OrganizationMembership(organization_id=org.id, golfer_id=owner.id,
                                           roles=["league_admin", "golfer"]))
    audit(session, org.id, owner, "create", "organization", org.id, {"name": name})
    return org


def find_or_create_golfer(session: Session, email: str | None, first_name: str | None,
                          last_name: str | None, golfer_id: int | None = None) -> Golfer:
    """Universal golfer lookup: by id, then email; otherwise create (name required)."""
    if golfer_id:
        g = session.get(Golfer, golfer_id)
        if g is None:
            raise HTTPException(404, "Golfer not found")
        return g
    email = (email or "").strip().lower() or None
    if email:
        g = session.scalar(select(Golfer).where(func.lower(Golfer.email) == email))
        if g:
            return g
    if not first_name or not last_name:
        raise HTTPException(400, "No golfer with that email; first and last name are required to create one")
    g = Golfer(first_name=first_name.strip(), last_name=last_name.strip(), email=email)
    session.add(g)
    session.flush()
    return g


def league_admins(session: Session, org_id: int) -> list[OrganizationMembership]:
    return [m for m in session.scalars(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org_id)) if "league_admin" in (m.roles or [])]


def set_email(session: Session, golfer: Golfer, email: str | None) -> None:
    email = (email or "").strip().lower() or None
    if email == golfer.email:
        return
    if email:
        other = session.scalar(select(Golfer).where(func.lower(Golfer.email) == email, Golfer.id != golfer.id))
        if other:
            raise HTTPException(409, f"{email} already belongs to another golfer")
    golfer.email = email


def plan_limits(session: Session, org: Organization) -> dict:
    sub = session.scalar(select(Subscription).where(Subscription.organization_id == org.id))
    limits = dict(PLANS[org.plan])
    if sub and sub.entitlements:
        limits.update(sub.entitlements)
    return limits


def active_member_count(session: Session, org_id: int) -> int:
    return session.scalar(
        select(func.count()).select_from(OrganizationMembership).where(
            OrganizationMembership.organization_id == org_id,
            OrganizationMembership.status != "inactive",
        )
    ) or 0


def check_roster_capacity(session: Session, org: Organization, adding: int) -> None:
    limit = plan_limits(session, org)["max_golfers"]
    current = active_member_count(session, org.id)
    if current + adding > limit:
        raise HTTPException(
            402, f"The {PLANS[org.plan]['label']} plan allows {limit} registered golfers; "
                 f"the roster has {current} and this would add {adding}. Upgrade the subscription.")


def check_admin_capacity(session: Session, org: Organization, roles: list[str], member_id: int | None) -> None:
    if not set(roles) & ADMIN_ROLES:
        return
    limit = plan_limits(session, org)["max_admins"]
    admins = [m for m in session.scalars(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org.id)) if set(m.roles or []) & ADMIN_ROLES and m.id != member_id]
    if len(admins) + 1 > limit:
        raise HTTPException(402, f"Plan allows {limit} administrator accounts")


def update_rules(session: Session, org: Organization, actor: Golfer, changes: dict) -> tuple[OrganizationRules, list[str]]:
    rules = org.rules
    warnings: list[str] = []
    # validate through the engine config classes so bad settings never reach an event
    if "dogfight" in changes:
        changes["dogfight"] = DogfightConfig.from_dict({**(rules.dogfight or {}), **changes["dogfight"]}).to_dict()
    if "quota" in changes:
        QuotaConfig.from_dict(changes["quota"])
    if "skins" in changes:
        SkinsConfig.from_dict(changes["skins"])
    if "game_payout" in changes:
        try:
            PayoutRule.from_dict(changes["game_payout"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    for k, v in changes.items():
        if v is not None and hasattr(rules, k):
            setattr(rules, k, v)
    rules.version += 1
    w = double_compensation_warning(rules.dogfight.get("scoring_basis", "gross"), rules.quota.get("method", "manual"))
    if w:
        warnings.append(w)
    audit(session, org.id, actor, "update", "organization_rules", rules.id, {"version": rules.version})
    return rules, warnings


def set_handicap_index(session: Session, golfer: Golfer, value: float | None, source: str) -> bool:
    if value is None or golfer.handicap_index == value:
        return False
    golfer.handicap_index = value
    golfer.handicap_updated_at = datetime.now(timezone.utc)
    session.add(HandicapHistory(golfer_id=golfer.id, kind="index", value=value, source=source))
    return True


def set_ghin(session: Session, golfer: Golfer, ghin_number: str | None) -> None:
    if not ghin_number:
        return
    other = session.scalar(select(GolferGhinAccount).where(GolferGhinAccount.ghin_number == ghin_number))
    if other and other.golfer_id != golfer.id:
        raise HTTPException(409, f"GHIN number {ghin_number} already belongs to another golfer")
    if golfer.ghin is None:
        session.add(GolferGhinAccount(golfer_id=golfer.id, ghin_number=ghin_number))
    else:
        golfer.ghin.ghin_number = ghin_number
