"""Communications (module 20): email to league members.

Emails go out by SMTP when SMTP_HOST is configured (recipients in BCC so golfers never
see each other's addresses). Without SMTP, the message is still recorded as an in-app
notification and the administrator gets the address list to send from their own mail app.
"""

from __future__ import annotations

import os
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage

from sqlalchemy.orm import Session

from ..models import Golfer, Notification


def smtp_configured() -> bool:
    return bool(os.getenv("SMTP_HOST"))


def _send_smtp(subject: str, body: str, bcc: list[str]) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.getenv("SMTP_FROM", os.getenv("SMTP_USER", "noreply@golfleagueiq.local"))
    msg["To"] = msg["From"]
    msg["Bcc"] = ", ".join(bcc)
    msg.set_content(body)
    port = int(os.getenv("SMTP_PORT", "587"))
    with smtplib.SMTP(os.environ["SMTP_HOST"], port, timeout=20) as s:
        if port != 25:
            s.starttls()
        if os.getenv("SMTP_USER"):
            s.login(os.environ["SMTP_USER"], os.getenv("SMTP_PASSWORD", ""))
        s.send_message(msg)


def email_golfers(session: Session, org_id: int, golfers: list[Golfer], subject: str, body: str) -> dict:
    addresses = sorted({g.email for g in golfers if g.email})
    no_email = [g.full_name for g in golfers if not g.email]
    sent, error = False, None
    if addresses and smtp_configured():
        try:
            _send_smtp(subject, body, addresses)
            sent = True
        except (OSError, smtplib.SMTPException) as exc:
            error = str(exc)
    now = datetime.now(timezone.utc)
    for g in golfers:
        session.add(Notification(organization_id=org_id, golfer_id=g.id, channel="email" if sent else "in_app",
                                 subject=subject, body=body, sent_at=now))
    return {"recipients": len(golfers), "emailed": len(addresses) if sent else 0, "sent": sent,
            "smtp_configured": smtp_configured(), "error": error, "addresses": addresses, "without_email": no_email}


def notify(session: Session, org_id: int, golfer_ids: list[int], subject: str, body: str) -> None:
    now = datetime.now(timezone.utc)
    for gid in golfer_ids:
        session.add(Notification(organization_id=org_id, golfer_id=gid, subject=subject, body=body, sent_at=now))
