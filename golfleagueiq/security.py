"""Authentication, tenant isolation and role-based permissions (architecture section 19).

An administrator of one league never receives access to another league's records just
because the two organizations share golfers: every check is scoped to one organization.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import urllib.request
import urllib.error

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_session
from .models import AuditLog, Golfer, OrganizationMembership

# capability -> roles that grant it (league_admin has everything inside its league)
CAPABILITIES = {
    "manage_org": {"league_admin"},
    "manage_roster": {"league_admin"},
    "manage_events": {"league_admin", "tournament_admin"},
    "enter_scores": {"league_admin", "tournament_admin", "scorekeeper"},
    "manage_handicaps": {"league_admin", "handicap_admin"},
    "manage_finances": {"league_admin", "treasurer"},
    "view_finances": {"league_admin", "treasurer"},
    "view_league": {"league_admin", "tournament_admin", "handicap_admin", "treasurer",
                    "scorekeeper", "golfer", "guest", "spectator"},
    "register": {"league_admin", "tournament_admin", "golfer", "guest"},
}


LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _b64decode(seg: str) -> bytes:
    return base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))


_checked: dict[str, tuple[float, dict]] = {}


def supabase_user(token: str) -> dict:
    """Ask the Supabase project who this sign-in token belongs to (works with every Supabase key type).
    Answers are remembered for up to 5 minutes, and never past the token's own expiry."""
    key = hashlib.sha256(token.encode()).hexdigest()
    hit = _checked.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise HTTPException(500, "SUPABASE_URL and SUPABASE_ANON_KEY must be set when AUTH_MODE=supabase")
    req = urllib.request.Request(f"{settings.supabase_url.rstrip('/')}/auth/v1/user", headers={
        "apikey": settings.supabase_anon_key, "Authorization": f"Bearer {token}", "User-Agent": "api-client/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            user = json.loads(r.read())
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your sign-in has expired. Please sign in again.") from exc
        raise HTTPException(503, "The sign-in service is not answering. Try again in a minute.") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise HTTPException(503, "Can't reach the sign-in service. Try again in a minute.") from exc
    try:
        expires = float(json.loads(_b64decode(token.split(".")[1])).get("exp", 0))
    except (ValueError, IndexError):
        expires = 0
    if len(_checked) > 5000:
        _checked.clear()
    _checked[key] = (min(expires or time.time() + 300, time.time() + 300), user)
    return user


def golfer_for_sign_in(session: Session, info: dict) -> Golfer:
    """The golfer a Supabase account belongs to. The first time, it is matched by email address,
    but only once Supabase has confirmed the person owns that address."""
    user = session.scalar(select(Golfer).where(Golfer.auth_user_id == info["id"]))
    if user is not None:
        return user
    email = (info.get("email") or "").strip().lower()
    if not email or not info.get("email_confirmed_at"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Confirm your email address first: open the link in the email you were sent.")
    user = session.scalar(select(Golfer).where(func.lower(Golfer.email) == email))
    if user is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"{email} is not on a GolfLeagueIQ league roster yet. "
                                                       "Ask your league administrator to add you with this email address.")
    if user.auth_user_id and user.auth_user_id != info["id"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This email address is already linked to another sign-in. Contact your administrator.")
    user.auth_user_id = info["id"]
    audit(session, None, user, "link", "sign_in", user.id, {"email": email})
    session.commit()
    return user


def require_this_computer(request: Request) -> None:
    """Without real sign-in, an ID is not a secret: never accept one from a phone, the network or another host name."""
    if request.client is None or request.client.host not in LOOPBACK or request.url.hostname not in LOOPBACK:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Signing in by ID only works on the computer running GolfLeagueIQ. "
                            "Players: scan your group's QR code to enter scores.")


def current_user(
    request: Request,
    session: Session = Depends(get_session),
    authorization: str | None = Header(default=None),
    x_user_id: int | None = Header(default=None),
) -> Golfer:
    if settings.auth_mode == "supabase":
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in")
        user = golfer_for_sign_in(session, supabase_user(authorization.split(" ", 1)[1].strip()))
    else:  # development only: identify the caller by golfer id
        require_this_computer(request)
        if x_user_id is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing X-User-Id header (dev auth mode)")
        user = session.get(Golfer, x_user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown user")
    return user


def membership(session: Session, golfer_id: int, org_id: int) -> OrganizationMembership | None:
    return session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == org_id,
            OrganizationMembership.golfer_id == golfer_id,
        )
    )


def has_capability(session: Session, user: Golfer, org_id: int, capability: str) -> bool:
    if user.is_superadmin:
        return True
    m = membership(session, user.id, org_id)
    if m is None or m.status == "inactive":
        return False
    return bool(set(m.roles or []) & CAPABILITIES[capability])


def require(session: Session, user: Golfer, org_id: int, capability: str) -> None:
    if not has_capability(session, user, org_id, capability):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Not permitted: {capability.replace('_', ' ')}")


def audit(session: Session, org_id: int | None, actor: Golfer | None, action: str, entity: str,
          entity_id: int | None = None, details: dict | None = None) -> None:
    session.add(AuditLog(organization_id=org_id, actor_id=actor.id if actor else None, action=action,
                         entity=entity, entity_id=entity_id, details=details or {}))
