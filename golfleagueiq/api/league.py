"""League pages for players: Info, Sign Up, Scores, Prizes, Statistics, Substitutes, Messages and Photos."""

from __future__ import annotations

import io
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, contains_eager, selectinload

from ..config import settings
from ..db import get_session
from ..engine.dogfight import DogfightConfig, score_round
from ..engine.handicap import net_scores
from ..models import (Event, EventRegistration, Golfer, LeagueMessage, LeaguePhoto, Notification, OrganizationMembership,
                      Pairing, PayoutRecord, PlayerStatistic, Round, SubstituteRequest)
from ..security import current_user, has_capability, require, require_this_computer
from .events import tee_options
from ..services import league_day
from ..services.notify import notify
from .common import get_event, get_org

router = APIRouter(prefix="/api", tags=["league pages"])

STARTED = ("live", "calculated", "approved", "closed")
FINISHED = ("calculated", "approved", "closed")
UPCOMING = ("scheduled", "registration_open", "locked")


def _event_dict(e: Event) -> dict:
    return {"id": e.id, "name": e.name, "start_at": e.start_at, "status": e.status,
            "course": e.course.facility.name, "tee": e.tee.name}


def round_rows(session: Session, e: Event) -> tuple[list[dict], list]:
    """Every golfer's scores for one date: hole by hole, gross, net and points."""
    holes = league_day.holes_for(e)
    cfg = DogfightConfig.from_dict(e.settings.get("dogfight"))
    par = {h.number: h.par for h in holes}
    rows = []
    for pr in league_day.player_rounds(session, e):
        if not pr.gross:
            continue
        net = net_scores(pr.gross, pr.playing_handicap, holes, cfg.max_strokes_per_hole)
        points = score_round(pr, holes, cfg).earned
        rows.append({"golfer_id": pr.player_id, "name": pr.name, "thru": len(pr.gross), "complete": len(pr.gross) == len(holes),
                     "gross": sum(pr.gross.values()), "to_par": sum(g - par[h] for h, g in pr.gross.items()),
                     "net": sum(net.values()), "points": points, "quota": pr.quota,
                     "holes": [pr.gross.get(h.number) for h in holes]})
    rows.sort(key=lambda r: (not r["complete"], r["to_par"], r["name"]))
    return rows, holes


def _complete_rounds(session: Session, org_id: int) -> list[dict]:
    """Finished 18- (or 9-) hole rounds in this league, with their gross totals."""
    events = {e.id: e for e in session.scalars(select(Event).where(Event.organization_id == org_id, Event.status.in_(FINISHED)))}
    if not events:
        return []
    rounds = session.scalars(select(Round).where(Round.event_id.in_(events)).options(selectinload(Round.scores)))
    names = {}
    out = []
    for r in rounds:
        e = events[r.event_id]
        if not r.scores or len(r.scores) != len(e.course.holes):
            continue
        if r.golfer_id not in names:
            names[r.golfer_id] = session.get(Golfer, r.golfer_id).full_name
        out.append({"golfer_id": r.golfer_id, "name": names[r.golfer_id], "gross": sum(s.gross for s in r.scores),
                    "holes": len(r.scores), "event_id": e.id, "date": e.start_at.date(), "course": e.course.facility.name})
    return out


@router.get("/organizations/{org_id}/info")
def league_info(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """1) the latest round, 2) every player's all-time low score, lowest first, 3) the Dougie Award."""
    get_org(session, user, org_id)
    events = list(session.scalars(select(Event).where(Event.organization_id == org_id, Event.status.in_(STARTED))
                                  .order_by(Event.start_at.desc())))
    latest = events[0] if events else None
    rows = round_rows(session, latest)[0] if latest else []

    rounds = _complete_rounds(session, org_id)
    best: dict[tuple[int, int], dict] = {}
    for r in sorted(rounds, key=lambda r: (r["gross"], r["date"])):
        best.setdefault((r["holes"], r["golfer_id"]), r)
    lows = sorted(best.values(), key=lambda r: (-r["holes"], r["gross"], r["date"], r["name"]))

    last = next((e for e in events if e.status in FINISHED), None)
    dougie = None
    if last:
        played = [r for r in rounds if r["event_id"] == last.id]
        if played:
            top = max(r["gross"] for r in played)
            dougie = {"event": _event_dict(last), "gross": top, "names": sorted(r["name"] for r in played if r["gross"] == top)}
    return {"latest": {"event": _event_dict(latest), "rows": rows} if latest else None, "low_scores": lows, "dougie": dougie}


@router.get("/events/{event_id}/scores")
def event_scores(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id)
    rows, holes = round_rows(session, e)
    return {"event": _event_dict(e), "holes": [{"hole": h.number, "par": h.par} for h in holes], "rows": rows}


# ---------------- sign up ----------------

@router.get("/organizations/{org_id}/signup")
def signup_dates(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Next week's playing dates. Sign-up closes at 12 noon the day before play."""
    get_org(session, user, org_id)
    admin = has_capability(session, user, org_id, "manage_events")
    now = datetime.now()
    upcoming = list(session.scalars(select(Event).where(Event.organization_id == org_id, Event.status.in_(UPCOMING),
                                                        Event.start_at >= now).order_by(Event.start_at)))
    shown = [e for e in upcoming if e.start_at < now + timedelta(days=8)] or upcoming[:1]
    out = []
    for e in shown:
        regs = sorted((r for r in e.registrations if r.status in ("confirmed", "waitlist")), key=lambda r: (r.golfer.last_name, r.golfer.first_name))
        names = {r.golfer_id: r.golfer.full_name for r in regs}
        my_reg = next((r for r in e.registrations if r.golfer_id == user.id), None)
        mine = my_reg.status if my_reg else None
        deadline = league_day.signup_deadline(e)
        # the tees I would play: chosen for this date, else my roster tees, else the date's tees
        my_tee = league_day.player_tee(session, e, my_reg if mine in ("confirmed", "waitlist") else EventRegistration(golfer_id=user.id))
        row = {**_event_dict(e), "deadline": deadline, "open": now < deadline and e.status != "locked", "mine": mine,
               "max_players": e.max_players, "players": [r.golfer.full_name for r in regs if r.status == "confirmed"],
               "waitlist": [r.golfer.full_name for r in regs if r.status == "waitlist"],
               "tees": tee_options(e), "my_tee_id": my_tee.id,
               # the Players & groups pop-up: who is signed up, who asked to play together, and the pairings once made
               "field": [{"golfer_id": r.golfer_id, "name": r.golfer.full_name, "group": r.play_with}
                         for r in regs if r.status == "confirmed"],
               "my_group": my_reg.play_with if mine == "confirmed" else None,
               "can_group": mine == "confirmed" and e.status in ("scheduled", "registration_open") and (now < deadline or admin),
               "start_type": e.start_type,
               "pairings": [{"group": p.group_number, "label": p.starting_label, "tee_time": p.tee_time,
                             "names": [names[g] for g in p.golfer_ids if g in names]}
                            for p in league_day.pairings_for(session, e.id)]}
        if admin:  # administrators sign players up and remove them at any time until play starts
            row["entries"] = [{"golfer_id": r.golfer_id, "name": r.golfer.full_name, "status": r.status,
                               "tee_id": league_day.player_tee(session, e, r).id} for r in regs]
        out.append(row)
    members = session.scalars(select(OrganizationMembership).join(Golfer).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.status != "inactive")
        .options(contains_eager(OrganizationMembership.golfer)).order_by(Golfer.last_name, Golfer.first_name))
    roster = [{"golfer_id": m.golfer_id, "name": m.golfer.full_name, "substitute": m.status == "guest"} for m in members]
    # partners: who a player can sign up with as a twosome, threesome or foursome (names only)
    result = {"dates": out, "later": len(upcoming) - len(shown), "admin": admin,
              "partners": [m for m in roster if m["golfer_id"] != user.id]}
    if admin:
        result["roster"] = roster
    return result


# ---------------- substitutes ----------------

class SubRequestIn(BaseModel):
    note: str | None = Field(None, max_length=200)


class FillIn(BaseModel):
    golfer_id: int | None = None  # administrators can place a substitute


def _admin_ids(session: Session, org_id: int) -> list[int]:
    ms = session.scalars(select(OrganizationMembership).where(OrganizationMembership.organization_id == org_id))
    return [m.golfer_id for m in ms if {"league_admin", "tournament_admin"} & set(m.roles or [])]


@router.get("/organizations/{org_id}/substitutes")
def substitutes(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id)
    contact = has_capability(session, user, org_id, "manage_roster")
    subs = session.scalars(select(OrganizationMembership).join(Golfer).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.status == "guest").order_by(Golfer.last_name))
    reqs = session.scalars(select(SubstituteRequest).join(Event).where(
        SubstituteRequest.organization_id == org_id, Event.start_at >= datetime.now() - timedelta(days=1),
        SubstituteRequest.status != "cancelled").order_by(Event.start_at))
    mine = [{**_event_dict(r.event), "id": r.event.id} for r in session.scalars(
        select(EventRegistration).join(Event).where(EventRegistration.golfer_id == user.id, EventRegistration.status == "confirmed",
                                                    Event.organization_id == org_id, Event.status.in_(UPCOMING),
                                                    Event.start_at >= datetime.now()).order_by(Event.start_at))]
    names = lambda gid: session.get(Golfer, gid).full_name if gid else None  # noqa: E731
    return {
        "substitutes": [{"golfer_id": m.golfer_id, "name": m.golfer.full_name, "phone": m.golfer.phone if contact else None,
                         "email": m.golfer.email if contact else None} for m in subs],
        "requests": [{"id": r.id, "event": _event_dict(r.event), "golfer_id": r.golfer_id, "name": names(r.golfer_id),
                      "note": r.note, "status": r.status, "filled_by": names(r.filled_by)} for r in reqs],
        "my_dates": mine,
    }


@router.post("/events/{event_id}/substitute-request")
def ask_for_sub(event_id: int, body: SubRequestIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id)
    reg = next((r for r in e.registrations if r.golfer_id == user.id and r.status == "confirmed"), None)
    if reg is None:
        raise HTTPException(400, "You are not signed up for this date")
    if e.status not in UPCOMING:
        raise HTTPException(409, "Play has started. Ask your league administrator.")
    if session.scalar(select(SubstituteRequest).where(SubstituteRequest.event_id == e.id, SubstituteRequest.golfer_id == user.id,
                                                      SubstituteRequest.status == "open")):
        raise HTTPException(409, "You already asked for a substitute for this date")
    session.add(SubstituteRequest(event_id=e.id, organization_id=e.organization_id, golfer_id=user.id, note=body.note))
    subs = list(session.scalars(select(OrganizationMembership.golfer_id).where(
        OrganizationMembership.organization_id == e.organization_id, OrganizationMembership.status == "guest")))
    notify(session, e.organization_id, sorted(set(subs + _admin_ids(session, e.organization_id))), f"Substitute needed: {e.name}",
           f"{user.full_name} needs a substitute on {e.start_at:%A %b %d at %I:%M %p}. Open the Substitutes page to take the spot.")
    session.commit()
    return {"ok": True}


@router.post("/substitute-requests/{request_id}/fill")
def fill_sub(request_id: int, body: FillIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    req = session.get(SubstituteRequest, request_id)
    if req is None:
        raise HTTPException(404, "Request not found")
    e = get_event(session, user, req.event_id, "register")
    sub_id = body.golfer_id or user.id
    if sub_id != user.id:
        require(session, user, e.organization_id, "manage_events")
    if req.status != "open":
        raise HTTPException(409, "This spot has already been taken")
    if e.status not in UPCOMING:
        raise HTTPException(409, "Play has started. Ask your league administrator.")
    if sub_id == req.golfer_id or any(r.golfer_id == sub_id and r.status == "confirmed" for r in e.registrations):
        raise HTTPException(409, "Already playing on this date")
    m = session.scalar(select(OrganizationMembership).where(OrganizationMembership.organization_id == e.organization_id,
                                                            OrganizationMembership.golfer_id == sub_id))
    if m is None or m.status == "inactive":
        raise HTTPException(400, "Only league members and substitutes can take a spot")
    old = next(r for r in e.registrations if r.golfer_id == req.golfer_id)
    old.status = "withdrawn" if e.status == "locked" else "cancelled"
    new = next((r for r in e.registrations if r.golfer_id == sub_id), None)
    if new is None:
        new = EventRegistration(event_id=e.id, organization_id=e.organization_id, golfer_id=sub_id)
        e.registrations.append(new)
    new.status, new.in_game, new.in_skins = "confirmed", old.in_game, old.in_skins
    if e.status == "locked":  # take the player's place in the group, then work out the substitute's handicap
        for p in session.scalars(select(Pairing).where(Pairing.event_id == e.id)):
            if req.golfer_id in p.golfer_ids:
                p.golfer_ids = [sub_id if g == req.golfer_id else g for g in p.golfer_ids]
                if p.scorekeeper_id == req.golfer_id:
                    p.scorekeeper_id = sub_id
        session.flush()
        league_day.lock_event(session, e, user)
    req.status, req.filled_by = "filled", sub_id
    sub = session.get(Golfer, sub_id)
    notify(session, e.organization_id, sorted({req.golfer_id, sub_id, *_admin_ids(session, e.organization_id)}),
           f"Substitute found: {e.name}", f"{sub.full_name} is playing for {session.get(Golfer, req.golfer_id).full_name} "
           f"on {e.start_at:%A %b %d at %I:%M %p}.")
    session.commit()
    return {"ok": True, "substitute": sub.full_name}


@router.delete("/substitute-requests/{request_id}")
def cancel_sub_request(request_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    req = session.get(SubstituteRequest, request_id)
    if req is None:
        raise HTTPException(404, "Request not found")
    e = get_event(session, user, req.event_id)
    if req.golfer_id != user.id:
        require(session, user, e.organization_id, "manage_events")
    if req.status != "open":
        raise HTTPException(409, "A substitute has already taken this spot")
    req.status = "cancelled"
    session.commit()
    return {"ok": True}


# ---------------- messages ----------------

class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


@router.get("/organizations/{org_id}/messages")
def messages(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id)
    admin = has_capability(session, user, org_id, "manage_org")
    posts = session.scalars(select(LeagueMessage).where(LeagueMessage.organization_id == org_id)
                            .order_by(LeagueMessage.created_at.desc()).limit(100))
    notes = session.scalars(select(Notification).where(
        Notification.organization_id == org_id, (Notification.golfer_id == user.id) | Notification.golfer_id.is_(None))
        .order_by(Notification.created_at.desc()).limit(30))
    names: dict[int, str] = {}
    name = lambda gid: names.setdefault(gid, session.get(Golfer, gid).full_name) if gid else "Former member"  # noqa: E731
    return {"posts": [{"id": p.id, "name": name(p.golfer_id), "body": p.body, "at": p.created_at,
                       "can_delete": admin or p.golfer_id == user.id} for p in posts],
            "notices": [{"subject": n.subject, "body": n.body, "at": n.created_at} for n in notes]}


@router.post("/organizations/{org_id}/messages")
def post_message(org_id: int, body: MessageIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id)
    session.add(LeagueMessage(organization_id=org_id, golfer_id=user.id, body=body.body.strip()))
    session.commit()
    return {"ok": True}


@router.delete("/messages/{message_id}")
def delete_message(message_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    m = session.get(LeagueMessage, message_id)
    if m is None:
        raise HTTPException(404, "Message not found")
    if m.golfer_id != user.id:
        require(session, user, m.organization_id, "manage_org")
    session.delete(m)
    session.commit()
    return {"ok": True}


# ---------------- prizes and statistics ----------------

@router.get("/organizations/{org_id}/prizes")
def prizes(org_id: int, season_id: int | None = None, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Approved prize money by date, and each player's total."""
    get_org(session, user, org_id)
    see_all = has_capability(session, user, org_id, "view_finances")
    q = select(Event).where(Event.organization_id == org_id, Event.status.in_(("approved", "closed"))).order_by(Event.start_at.desc())
    if season_id:
        q = q.where(Event.season_id == season_id)
    dates, totals = [], {}
    for e in session.scalars(q):
        shown = see_all or e.settings.get("public_money", True)
        rows = session.scalars(select(PayoutRecord).where(PayoutRecord.event_id == e.id, PayoutRecord.approved.is_(True))
                               .order_by(PayoutRecord.kind, PayoutRecord.position)).all()
        if not rows:
            continue
        winners = []
        for p in rows:
            g = session.get(Golfer, p.golfer_id)
            winners.append({"name": g.full_name, "kind": p.kind, "position": p.position, "amount_cents": p.amount_cents if shown else None})
            t = totals.setdefault(p.golfer_id, {"name": g.full_name, "amount_cents": 0, "wins": 0, "hidden": False})
            t["wins"] += 1
            t["amount_cents"] += p.amount_cents if shown else 0
            t["hidden"] |= not shown
        dates.append({"event": _event_dict(e), "winners": winners})
    return {"dates": dates, "totals": sorted(totals.values(), key=lambda t: (-t["amount_cents"], -t["wins"], t["name"]))}


@router.get("/organizations/{org_id}/statistics")
def statistics(org_id: int, season_id: int | None = None, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Each player's figures from closed rounds."""
    get_org(session, user, org_id)
    q = select(PlayerStatistic).where(PlayerStatistic.organization_id == org_id)
    if season_id:
        q = q.where(PlayerStatistic.season_id == season_id)
    by: dict[int, list[PlayerStatistic]] = {}
    for s in session.scalars(q):
        by.setdefault(s.golfer_id, []).append(s)
    rows = []
    for gid, ss in by.items():
        full = [s for s in ss if s.holes >= 18] or ss
        count = lambda pred: sum(c for s in ss for d, c in s.to_par_counts.items() if pred(int(d)))  # noqa: E731
        vs_quota = [s.dogfight_points - (s.quota or 0) for s in ss if s.dogfight_points is not None]
        rows.append({"name": session.get(Golfer, gid).full_name, "rounds": len(ss),
                     "avg_gross": round(sum(s.gross_total for s in full) / len(full), 1),
                     "low_gross": min(s.gross_total for s in full),
                     "avg_net": round(sum(s.net_total for s in full if s.net_total is not None) / len(full), 1),
                     "eagles": count(lambda d: d <= -2), "birdies": count(lambda d: d == -1), "pars": count(lambda d: d == 0),
                     "bogeys": count(lambda d: d == 1), "doubles": count(lambda d: d >= 2), "skins": sum(s.skins_won for s in ss),
                     "avg_vs_quota": round(sum(vs_quota) / len(vs_quota), 1) if vs_quota else None})
    return sorted(rows, key=lambda r: (r["avg_gross"], r["name"]))


# ---------------- photos ----------------

MAX_UPLOAD = 15 * 1024 * 1024


def _jpeg(im: Image.Image, size: int, quality: int) -> bytes:
    im = im.copy()
    im.thumbnail((size, size))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()


@router.post("/organizations/{org_id}/photos")
async def upload_photo(org_id: int, file: UploadFile = File(...), caption: str = Form("", max_length=200),
                       user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id)
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "That photo is larger than 15 MB")
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im).convert("RGB")  # saved again without its location and camera details
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(400, "Choose a JPEG, PNG or WebP photo") from exc
    p = LeaguePhoto(organization_id=org_id, golfer_id=user.id, caption=caption.strip() or None,
                    image=_jpeg(im, 1600, 85), thumb=_jpeg(im, 480, 80))
    session.add(p)
    session.commit()
    return {"id": p.id}


@router.get("/organizations/{org_id}/photos")
def list_photos(org_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    get_org(session, user, org_id)
    admin = has_capability(session, user, org_id, "manage_org")
    rows = session.execute(select(LeaguePhoto.id, LeaguePhoto.golfer_id, LeaguePhoto.caption, LeaguePhoto.created_at)
                           .where(LeaguePhoto.organization_id == org_id).order_by(LeaguePhoto.created_at.desc()))
    return [{"id": i, "name": session.get(Golfer, g).full_name if g else "Former member", "caption": c, "at": at,
             "can_delete": admin or g == user.id} for i, g, c, at in rows]


@router.get("/photos/{photo_id}")
def photo(photo_id: int, thumb: bool = False, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    p = session.get(LeaguePhoto, photo_id)
    if p is None:
        raise HTTPException(404, "Photo not found")
    get_org(session, user, p.organization_id)
    return Response(p.thumb if thumb else p.image, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.delete("/photos/{photo_id}")
def delete_photo(photo_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    p = session.get(LeaguePhoto, photo_id)
    if p is None:
        raise HTTPException(404, "Photo not found")
    if p.golfer_id != user.id:
        require(session, user, p.organization_id, "manage_org")
    session.delete(p)
    session.commit()
    return {"ok": True}


# ---------------- development sign-in ----------------

class SignInIn(BaseModel):
    who: str = Field(min_length=1, max_length=200)  # email address or golfer ID


@router.post("/dev/sign-in")
def dev_sign_in(body: SignInIn, request: Request, session: Session = Depends(get_session)):
    """Find the golfer to sign in as. Development only, and only on the computer running the server."""
    if settings.auth_mode != "dev":
        raise HTTPException(404, "Not found")
    require_this_computer(request)
    who = body.who.strip()
    g = session.get(Golfer, int(who)) if who.isdigit() else session.scalar(select(Golfer).where(func.lower(Golfer.email) == who.lower()))
    if g is None:
        raise HTTPException(404, "No golfer with that email or ID")
    return {"id": g.id, "name": g.full_name}

