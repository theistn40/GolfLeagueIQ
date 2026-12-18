"""Authentication, tenant isolation and role-based permissions (architecture section 19).

An administrator of one league never receives access to another league's records just
because the two organizations share golfers: every check is scoped to one organization.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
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


def verify_supabase_jwt(token: str, secret: str) -> dict:
    """Verify an HS256 Supabase access token and return its claims."""
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
        header = json.loads(_b64decode(header_b64))
        if header.get("alg") != "HS256":
            raise ValueError("unsupported alg")
        expected = hmac.new(secret.encode(), f"{header_b64}.{payload_b64}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64decode(sig_b64)):
            raise ValueError("bad signature")
        claims = json.loads(_b64decode(payload_b64))
        if claims.get("exp", 0) < time.time():
            raise ValueError("expired")
        return claims
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Invalid token: {exc}") from exc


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
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
        if not settings.supabase_jwt_secret:
            raise HTTPException(500, "SUPABASE_JWT_SECRET is not configured")
        claims = verify_supabase_jwt(authorization.split(" ", 1)[1], settings.supabase_jwt_secret)
        user = session.scalar(select(Golfer).where(Golfer.auth_user_id == claims["sub"]))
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
