"""Phone scoring: a private link (shown as a QR code) that opens one playing group's scorecard.

The link is the key, so players need no account. It gives access to that group on that date only: view the
group's scorecards and the leaderboard, and enter the group's scores. New pairings or "new codes" end old links.
"""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from reportlab.graphics.barcode.qr import QrCodeWidget
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_session
from ..models import Event, Golfer, Pairing, ScoringLink
from ..security import LOOPBACK, audit, current_user
from ..services import league_day
from .common import get_event
from .events import ScoresIn, group_cards

router = APIRouter(prefix="/api", tags=["phone scoring"])


def _qr_path(text: str) -> dict:
    """QR code as one SVG path, with the blank border scanners need."""
    qr = QrCodeWidget(text, barLevel="M").qr
    qr.make()
    n, edge = qr.getModuleCount(), 4
    path = "".join(f"M{c + edge} {r + edge}h1v1h-1z" for r in range(n) for c in range(n) if qr.isDark(r, c))
    return {"size": n + 2 * edge, "path": path}


def _public_address(request: Request) -> str | None:
    """Address phones can open, or None when only this computer can reach the server."""
    if settings.public_url:
        return settings.public_url.rstrip("/")
    return None if request.url.hostname in LOOPBACK else str(request.base_url).rstrip("/")


class LinksIn(BaseModel):
    renew: bool = False  # replace every code, so earlier links stop working


@router.post("/events/{event_id}/scoring-links")
def scoring_links(event_id: int, body: LinksIn, request: Request, user: Golfer = Depends(current_user),
                  session: Session = Depends(get_session)):
    """One scoring link and QR code per playing group (administrators)."""
    e = get_event(session, user, event_id, "manage_events")
    pairings = league_day.pairings_for(session, e.id)
    if not pairings:
        raise HTTPException(409, "Generate the pairings first")
    links = {x.pairing_id: x for x in session.scalars(select(ScoringLink).where(
        ScoringLink.pairing_id.in_([p.id for p in pairings])))}
    for p in pairings:
        if p.id not in links:
            links[p.id] = ScoringLink(pairing_id=p.id, token=secrets.token_urlsafe(16))
            session.add(links[p.id])
        elif body.renew:
            links[p.id].token = secrets.token_urlsafe(16)
    if body.renew:
        audit(session, e.organization_id, user, "renew", "scoring_links", e.id)
    session.commit()
    address = _public_address(request)
    names = {r.golfer_id: r.golfer.full_name for r in e.registrations}
    out = []
    for p in pairings:
        url = f"{address}/play/{links[p.id].token}" if address else None
        out.append({"group": p.group_number, "label": p.starting_label, "tee_time": p.tee_time, "url": url,
                    "path": f"/play/{links[p.id].token}", "players": [names.get(g, "?") for g in p.golfer_ids],
                    "qr": _qr_path(url) if url else None})
    return {"address": address, "start_type": e.start_type, "groups": out}


def linked_group(x_score_link: str = Header(), session: Session = Depends(get_session)) -> tuple[Pairing, Event]:
    link = session.scalar(select(ScoringLink).where(ScoringLink.token == x_score_link))
    pairing = session.get(Pairing, link.pairing_id) if link else None
    if pairing is None:
        raise HTTPException(410, "This scoring link is no longer in use. Ask your league for your group's new code.")
    return pairing, session.get(Event, pairing.event_id)


@router.get("/play")
def play(found: tuple[Pairing, Event] = Depends(linked_group), session: Session = Depends(get_session)):
    pairing, e = found
    return {"event": {"id": e.id, "name": e.name, "status": e.status, "start_at": e.start_at,
                      "course": e.course.facility.name, "tee": e.tee.name},
            **group_cards(session, e, pairing, [pairing.group_number])}


@router.put("/play/scores")
def play_scores(body: ScoresIn, x_scorer: int = Header(), found: tuple[Pairing, Event] = Depends(linked_group),
                session: Session = Depends(get_session)):
    """Scores from a phone. x_scorer says which member of the group is keeping score."""
    pairing, e = found
    if x_scorer not in pairing.golfer_ids:
        raise HTTPException(403, "Choose who is keeping score in this group")
    if any(s.golfer_id not in pairing.golfer_ids for s in body.scores):
        raise HTTPException(403, "This link can only enter scores for its own group")
    out = league_day.record_scores(session, e, session.get(Golfer, x_scorer), [s.model_dump() for s in body.scores])
    session.commit()
    return out


@router.get("/play/leaderboard")
def play_leaderboard(found: tuple[Pairing, Event] = Depends(linked_group), session: Session = Depends(get_session)):
    board = league_day.leaderboard(session, found[1])
    if not found[1].settings.get("public_money", True):
        for s in board["skins"]:
            s["payouts"] = [{**p, "amount_cents": None} for p in s["payouts"]]
    return board
