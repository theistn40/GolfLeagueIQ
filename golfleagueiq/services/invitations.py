"""Invitation emails: a sign-in link sent to a new League Administrator or player.

The email is sent by the Supabase project (through its email settings, e.g. your Gmail), using the
public "email link" sign-in with the publishable key, so no secret key is needed. The link signs the
person in and GolfLeagueIQ then asks them to choose a password. GolfLeagueIQ links the account to
their roster entry by the confirmed email address, as for any sign-in.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from sqlalchemy.orm import Session

from ..config import settings
from ..models import Golfer
from ..security import audit


def site_address(request) -> str:
    """Where the link in the email should open GolfLeagueIQ."""
    return (settings.public_url or str(request.base_url)).rstrip("/")


def send_invitation(session: Session, actor: Golfer, golfer: Golfer, org_id: int | None, site: str) -> dict:
    """Email a sign-in link. Never raises: the result says whether it was sent and, if not, why."""
    out = {"golfer_id": golfer.id, "name": golfer.full_name, "email": golfer.email, "sent": False, "reason": None}
    if settings.auth_mode != "supabase":
        out["reason"] = "Invitation emails are sent only when the real sign-in is on (AUTH_MODE=supabase)."
    elif not golfer.email:
        out["reason"] = f"{golfer.full_name} has no email address."
    elif golfer.auth_user_id:
        out["reason"] = f"{golfer.full_name} has already signed in to GolfLeagueIQ."
    elif not settings.supabase_url or not settings.supabase_anon_key:
        out["reason"] = "SUPABASE_URL and SUPABASE_ANON_KEY must be set to send invitations."
    if out["reason"]:
        return out
    back = urllib.parse.quote(f"{site}/?invited=1", safe="")
    req = urllib.request.Request(
        f"{settings.supabase_url.rstrip('/')}/auth/v1/otp?redirect_to={back}", method="POST",
        data=json.dumps({"email": golfer.email.strip().lower(), "create_user": True}).encode(),
        headers={"apikey": settings.supabase_anon_key, "Content-Type": "application/json", "User-Agent": "api-client/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15):
            pass
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read() or b"{}")
            message = detail.get("msg") or detail.get("message") or detail.get("error_description") or ""
        except ValueError:
            message = ""
        if exc.code == 429 or "rate limit" in message.lower() or "security purposes" in message.lower():
            out["reason"] = "Too many emails just now. Wait a minute (or an hour for a big batch) and press Invite again."
        else:
            out["reason"] = f"The email service refused: {message or exc.code}"
        return out
    except (urllib.error.URLError, TimeoutError):
        out["reason"] = "Can't reach the email service right now. Press Invite again later."
        return out
    out["sent"] = True
    audit(session, org_id, actor, "invite", "golfer", golfer.id, {"email": golfer.email})
    session.commit()
    return out
