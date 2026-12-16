from __future__ import annotations

import re

from fastapi import HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..models import Event, Golfer, Organization
from ..security import require


def get_org(session: Session, user: Golfer, org_id: int, capability: str = "view_league") -> Organization:
    org = session.get(Organization, org_id)
    if org is None:
        raise HTTPException(404, "Organization not found")
    require(session, user, org_id, capability)
    return org


def get_event(session: Session, user: Golfer, event_id: int, capability: str = "view_league") -> Event:
    event = session.get(Event, event_id)
    if event is None:
        raise HTTPException(404, "Event not found")
    require(session, user, event.organization_id, capability)
    return event


def file_response(data: bytes, media_type: str, filename: str) -> Response:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", filename)
    return Response(data, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{safe}"'})


def money(cents: int | None) -> str:
    if cents is None:
        return ""
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) / 100:,.2f}"
