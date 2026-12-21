"""League day management (architecture section 10).

scheduled -> registration_open -> locked -> live -> calculated -> approved -> closed

1-2  create event + competitions        (create_event)
3    money settings                     (event.settings snapshot)
4    register golfers                   (register)
5-6  handicaps, quotas, divisions       (lock_event / auto_flights)
7    pairings and tee times             (generate_pairings)
8    live play                          (start_event / record_scores / leaderboard)
9    calculate results                  (calculate)
10-11 approve, payout report            (approve)
12   close: stats, quotas, finances     (close_event)
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from ..engine import divisions as div_engine
from ..engine import pairings as pair_engine
from ..engine.competitions import REGISTRY, get_competition
from ..engine.dogfight import DogfightConfig, score_round
from ..engine.handicap import course_handicap, net_scores, playing_handicap
from ..engine.payouts import PayoutRule, Standing, pay_standings, reconcile, split_evenly
from ..engine.quota import QuotaConfig, initial_quota, next_quota
from ..engine.skins import SkinsConfig, calculate_skins
from ..engine.statistics import tally_to_par
from ..engine.types import HoleInfo, PlayerRound
from ..models import (
    CompetitionResult, CourseTee, Event, EventCompetition, EventRegistration, FinancialTransaction, Golfer,
    HoleScore, Organization, OrganizationMembership, Pairing, PayoutRecord, PlayerStatistic, PrizePool,
    QuotaHistory, Round, SkinsResultRow,
)
from ..security import audit, has_capability

ACTIVE_REG = ("confirmed",)


def _require_status(event: Event, *allowed: str) -> None:
    if event.status not in allowed:
        raise HTTPException(409, f"Event is '{event.status}'; this step requires {' or '.join(allowed)}")


# ---------------- steps 1-3: create ----------------

def snapshot_settings(org: Organization, overrides: dict | None) -> dict:
    """Copy the league's current rules onto the event (versioned history)."""
    r = org.rules
    snap = {
        "rules_version": r.version,
        "handicap_allowance_pct": r.handicap_allowance_pct,
        "dogfight": dict(r.dogfight),
        "quota": dict(r.quota),
        "skins": dict(r.skins),
        "game_payout": dict(r.game_payout),
        "skins_payout_unawarded": "carryover",
        "divisions": list(r.divisions),
        "division_basis": r.division_basis,
        "game_fee_cents": r.game_fee_cents if org.plays_for_money else 0,
        "skins_fee_cents": r.skins_fee_cents if org.plays_for_money else 0,
        "game_payout_basis": r.game_payout_basis,
        "plays_for_money": org.plays_for_money,
    }
    for k, v in (overrides or {}).items():
        if v is not None:
            snap[k] = v
    return snap


def create_event(session: Session, org: Organization, actor: Golfer, data: dict) -> Event:
    competitions = data.pop("competitions", None) or [{"competition_type": "dogfight", "is_money_game": True}]
    settings = snapshot_settings(org, data.pop("settings", None))
    event = Event(organization_id=org.id, settings=settings, rules_version=settings["rules_version"], **data)
    session.add(event)
    session.flush()
    for c in competitions:
        code = c["competition_type"]
        if code not in REGISTRY:
            raise HTTPException(400, f"Unknown competition type {code!r}")
        cfg = c.get("config") or (settings["dogfight"] if code == "dogfight" else {})
        session.add(EventCompetition(event_id=event.id, competition_type=code, config=cfg,
                                     by_division=c.get("by_division", True),
                                     is_money_game=c.get("is_money_game", False)))
    audit(session, org.id, actor, "create", "event", event.id, {"name": event.name})
    return event


# ---------------- step 4: registration ----------------

def signup_deadline(event: Event) -> datetime:
    """Players sign up and cancel until 12 noon the day before play, unless the event sets its own deadline."""
    return event.registration_deadline or datetime.combine(event.start_at.date() - timedelta(days=1), time(12))


def check_signup_open(event: Event) -> None:
    deadline = signup_deadline(event)
    if datetime.now() >= deadline:
        raise HTTPException(409, f"Sign-up for this date closed at {deadline:%I:%M %p} on {deadline:%A %b} {deadline.day}. "
                                 "Ask for a substitute on the Substitutes page, or contact your league administrator.")


def register(session: Session, event: Event, golfer_ids: list[int], in_game=True, in_skins=True,
             tee_id: int | None = None) -> list[EventRegistration]:
    _require_status(event, "scheduled", "registration_open", "locked")
    check_tee(event, tee_id)
    out = []
    current = [r for r in event.registrations if r.status == "confirmed"]
    for gid in golfer_ids:
        m = session.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == event.organization_id,
            OrganizationMembership.golfer_id == gid))
        if m is None or m.status == "inactive":
            raise HTTPException(400, f"Golfer {gid} is not an active member of this organization")
        reg = next((r for r in event.registrations if r.golfer_id == gid), None)
        full = event.max_players is not None and len(current) >= event.max_players
        if reg is None:
            reg = EventRegistration(event_id=event.id, organization_id=event.organization_id, golfer_id=gid,
                                    status="waitlist" if full else "confirmed")
            event.registrations.append(reg)
        elif reg.status != "confirmed":
            reg.status = "waitlist" if full else "confirmed"
        reg.in_game, reg.in_skins = in_game, in_skins
        if tee_id is not None:
            reg.tee_id = tee_id
        if reg.status == "confirmed":
            current.append(reg)
        out.append(reg)
    return out


def withdraw(session: Session, event: Event, golfer_id: int) -> None:
    reg = next((r for r in event.registrations if r.golfer_id == golfer_id), None)
    if reg is None:
        raise HTTPException(404, "Not registered")
    reg.status = "withdrawn" if event.status in ("live", "locked") else "cancelled"
    reg.play_with = None
    _tidy_groups(event)
    # promote the first waitlisted golfer
    if event.status in ("scheduled", "registration_open"):
        wait = sorted((r for r in event.registrations if r.status == "waitlist"), key=lambda r: r.created_at or datetime.min)
        if wait:
            wait[0].status = "confirmed"


PLAYING_GROUP_MAX = 4


def requested_groups(event: Event) -> list[list[EventRegistration]]:
    """Players who asked to play together (confirmed players only), each group sorted by name."""
    out: dict[str, list[EventRegistration]] = {}
    for r in event.registrations:
        if r.status == "confirmed" and r.play_with:
            out.setdefault(r.play_with, []).append(r)
    return [sorted(g, key=lambda r: (r.golfer.last_name, r.golfer.first_name)) for g in out.values() if len(g) > 1]


def _tidy_groups(event: Event) -> None:
    """A player left alone in a group (everyone else left or cancelled) is no longer in a group."""
    count: dict[str, int] = {}
    for r in event.registrations:
        if r.status == "confirmed" and r.play_with:
            count[r.play_with] = count.get(r.play_with, 0) + 1
    for r in event.registrations:
        if r.play_with and (r.status != "confirmed" or count.get(r.play_with, 0) < 2):
            r.play_with = None


def set_playing_group(session: Session, event: Event, golfer_id: int, partner_ids: list[int]) -> list[int]:
    """A signed-up player picks up to 3 other signed-up players to play with. Anyone in the group can change
    it; players left out of the new list leave the group. An empty list leaves the group."""
    _require_status(event, "scheduled", "registration_open")
    confirmed = {r.golfer_id: r for r in event.registrations if r.status == "confirmed"}
    me = confirmed.get(golfer_id)
    if me is None:
        raise HTTPException(409, "Sign up for this date first. Players on the waiting list can't form a group yet.")
    partners = list(dict.fromkeys(p for p in partner_ids if p != golfer_id))
    if len(partners) > PLAYING_GROUP_MAX - 1:
        raise HTTPException(400, f"A group is at most {PLAYING_GROUP_MAX} players: choose up to {PLAYING_GROUP_MAX - 1} others")
    key = me.play_with or f"g{golfer_id}"
    for p in partners:
        reg = confirmed.get(p)
        if reg is None:
            raise HTTPException(409, "Everyone in your group must be signed up for this date")
        if reg.play_with not in (None, key):
            raise HTTPException(409, f"{reg.golfer.full_name} is already in another group")
    keep = {golfer_id, *partners} if partners else set()
    for r in event.registrations:
        if r.play_with == key and r.golfer_id not in keep:
            r.play_with = None
    for gid in keep:
        confirmed[gid].play_with = key
    _tidy_groups(event)
    return sorted(keep)


# ---------------- steps 5-6: handicaps, quotas, divisions ----------------

def holes_for(event: Event, tee: CourseTee | None = None) -> list[HoleInfo]:
    yard = (tee or event.tee).yardages or {}
    return [HoleInfo(h.number, h.par, h.stroke_index, yard.get(str(h.number))) for h in event.course.holes]


# ---------------- each player's tees ----------------

def _membership(session: Session, event: Event, golfer_id: int) -> OrganizationMembership | None:
    return session.scalar(select(OrganizationMembership).where(
        OrganizationMembership.organization_id == event.organization_id, OrganizationMembership.golfer_id == golfer_id))


def player_tee(session: Session, event: Event, reg: EventRegistration, m: OrganizationMembership | None = None) -> CourseTee:
    """The tees a golfer plays on this date: chosen for the date, else their roster tees (matched by name
    on this course), else the date's tees."""
    tees = event.course.tees
    if reg.tee_id:
        chosen = next((t for t in tees if t.id == reg.tee_id), None)
        if chosen:
            return chosen
    m = m or _membership(session, event, reg.golfer_id)
    if m and m.tee_name:
        named = next((t for t in tees if t.name.strip().lower() == m.tee_name.strip().lower()), None)
        if named:
            return named
    return event.tee


def check_tee(event: Event, tee_id: int | None) -> None:
    if tee_id is not None and not any(t.id == tee_id for t in event.course.tees):
        raise HTTPException(400, "Those tees are not on this date's course")


def _set_handicap(event: Event, reg: EventRegistration, tee: CourseTee) -> None:
    """Course and playing handicap from the frozen index on the golfer's own tees. The course rating
    minus par term evens out golfers playing different tees (World Handicap System)."""
    if reg.handicap_index is not None:
        reg.course_handicap = course_handicap(reg.handicap_index, tee.slope, tee.course_rating, tee.par)
        reg.playing_handicap = playing_handicap(reg.course_handicap, event.settings.get("handicap_allowance_pct", 100))
    else:
        reg.course_handicap = reg.playing_handicap = 0


TEE_CHANGEABLE = ("scheduled", "registration_open", "locked", "live")


def set_player_tee(session: Session, event: Event, reg: EventRegistration, tee_id: int | None, actor: Golfer) -> CourseTee:
    """Change one golfer's tees for this date. Once handicaps are locked, that golfer's course and playing
    handicap are worked out again for the new tees; their quota and division stay as locked."""
    if event.status not in TEE_CHANGEABLE:
        raise HTTPException(409, "Results have been calculated: tees can no longer change")
    check_tee(event, tee_id)
    reg.tee_id = tee_id
    tee = player_tee(session, event, reg)
    if event.status in ("locked", "live") and reg.status == "confirmed":
        _set_handicap(event, reg, tee)
    audit(session, event.organization_id, actor, "tee", "event_registration", reg.id, {"golfer_id": reg.golfer_id, "tee": tee.name})
    return tee


def _freeze(session: Session, event: Event, regs: list[EventRegistration]) -> None:
    """Fix the day-of-play handicap, quota and division of these confirmed players."""
    s = event.settings
    qcfg = QuotaConfig.from_dict(s.get("quota"))
    for reg in regs:
        m = _membership(session, event, reg.golfer_id)
        index = m.league_handicap if (s.get("use_league_handicap") and m.league_handicap is not None) else reg.golfer.handicap_index
        reg.handicap_index = index
        tee = player_tee(session, event, reg, m)
        reg.tee_id = tee.id  # fixed with the handicap: a later roster change does not move a locked date
        _set_handicap(event, reg, tee)
        if m.points_quota is None:
            q = initial_quota(qcfg, reg.course_handicap)
            if q is not None:
                m.points_quota = q
        reg.quota = m.points_quota if m.points_quota is not None else 0
        reg.division = m.division
    basis = s.get("division_basis", "handicap")
    ranges = [div_engine.DivisionRange(**d) for d in s.get("divisions", [])]
    if ranges and basis in ("handicap", "quota"):
        vals = {r.golfer_id: (r.handicap_index if basis == "handicap" else r.quota) for r in regs}
        assigned = div_engine.assign_by_ranges(vals, ranges)
        for r in regs:
            r.division = assigned.get(r.golfer_id)


def lock_event(session: Session, event: Event, actor: Golfer) -> dict:
    """Freeze handicaps, quotas and divisions for the day of play."""
    _require_status(event, "scheduled", "registration_open", "locked")
    _freeze(session, event, [r for r in event.registrations if r.status == "confirmed"])
    event.status = "locked"
    audit(session, event.organization_id, actor, "lock", "event", event.id)
    return {"locked": sum(1 for r in event.registrations if r.status == "confirmed")}


def set_auto_flights(session: Session, event: Event, count: int, basis: str, names: list[str] | None) -> dict:
    _require_status(event, "locked")
    confirmed = [r for r in event.registrations if r.status == "confirmed"]
    if basis == "quota":
        vals = {r.golfer_id: float(r.quota or 0) for r in confirmed}
        flights = div_engine.auto_flights(vals, count, names, lower_is_better=False)
    else:
        vals = {r.golfer_id: float(r.handicap_index if r.handicap_index is not None else 54) for r in confirmed}
        flights = div_engine.auto_flights(vals, count, names)
    for r in confirmed:
        r.division = flights[r.golfer_id]
    sizes: dict[str, int] = {}
    for f in flights.values():
        sizes[f] = sizes.get(f, 0) + 1
    return sizes


# ---------------- step 7: pairings ----------------

def generate_pairings(session: Session, event: Event, mode: str, seed: int | None, group_size: int = 4) -> list[Pairing]:
    _require_status(event, "locked")
    confirmed = [r for r in event.registrations if r.status == "confirmed"]
    vals = {r.golfer_id: float(r.handicap_index if r.handicap_index is not None else 54) for r in confirmed}
    together = [[r.golfer_id for r in g] for g in requested_groups(event)]
    groups = pair_engine.make_groups(vals, mode=mode, max_size=group_size, seed=seed, together=together)
    if event.start_type == "shotgun":
        assignments = pair_engine.assign_shotgun(groups, event.start_at, len(event.course.holes))
    else:
        assignments = pair_engine.assign_tee_times(groups, event.start_at, event.tee_interval_minutes)
    session.execute(delete(Pairing).where(Pairing.event_id == event.id))
    out = []
    for a in assignments:
        p = Pairing(event_id=event.id, group_number=a.group_number, tee_time=a.tee_time,
                    starting_hole=a.starting_hole, starting_label=a.starting_label,
                    golfer_ids=a.player_ids, scorekeeper_id=a.player_ids[0] if a.player_ids else None)
        session.add(p)
        out.append(p)
    return out


def add_late_players(session: Session, event: Event, regs: list[EventRegistration], group_size: int = 4) -> None:
    """Players an administrator signs up after the field was locked: freeze their handicap, quota and
    division like everyone else's, and put them in a group (the smallest, or a new one at the end)."""
    regs = [r for r in regs if r.status == "confirmed"]
    if not regs:
        return
    _freeze(session, event, regs)
    groups = pairings_for(session, event.id)
    if not groups:
        return  # pairings not made yet: they are included when the administrator generates them
    for reg in regs:
        if any(reg.golfer_id in p.golfer_ids for p in groups):
            continue
        small = min(groups, key=lambda p: (len(p.golfer_ids), p.group_number))
        if len(small.golfer_ids) < group_size or (event.start_type == "shotgun" and len(small.golfer_ids) < 5):
            small.golfer_ids = [*small.golfer_ids, reg.golfer_id]
            small.scorekeeper_id = small.scorekeeper_id or reg.golfer_id
            continue
        last = max(groups, key=lambda p: p.group_number)
        tee_time = last.tee_time + timedelta(minutes=event.tee_interval_minutes) if (
            last.tee_time and event.start_type != "shotgun") else last.tee_time
        p = Pairing(event_id=event.id, group_number=last.group_number + 1, tee_time=tee_time,
                    starting_hole=last.starting_hole, starting_label=last.starting_label,
                    golfer_ids=[reg.golfer_id], scorekeeper_id=reg.golfer_id)
        session.add(p)
        groups.append(p)
    if event.start_type == "shotgun":
        _relabel(groups)


START_CHANGEABLE = ("scheduled", "registration_open", "locked", "live")


def _relabel(groups: list[Pairing]) -> None:
    labels = pair_engine.shotgun_labels({p.group_number: p.starting_hole for p in groups})
    for p in groups:
        p.starting_label = labels[p.group_number]


def set_start_type(session: Session, event: Event, start_type: str) -> None:
    """Tee times or shotgun. Groups already made keep their players: a shotgun gives each group its own
    starting hole (change any of them with set_starting_hole); tee times start everyone on hole 1."""
    _require_status(event, *START_CHANGEABLE)
    event.start_type = start_type
    groups = pairings_for(session, event.id)
    if start_type == "shotgun":
        plan = pair_engine.assign_shotgun([p.golfer_ids for p in groups], event.start_at, len(event.course.holes))
    else:
        plan = pair_engine.assign_tee_times([p.golfer_ids for p in groups], event.start_at, event.tee_interval_minutes)
    for p, a in zip(groups, plan):
        p.tee_time, p.starting_hole, p.starting_label = a.tee_time, a.starting_hole, a.starting_label


def set_starting_hole(session: Session, event: Event, group_number: int, hole: int) -> Pairing:
    """Shotgun start: the administrator sends a group to a starting hole. Groups sharing a hole become A and B."""
    _require_status(event, "locked", "live")
    if event.start_type != "shotgun":
        raise HTTPException(409, "Choose a shotgun start first")
    if not 1 <= hole <= len(event.course.holes):
        raise HTTPException(400, f"Starting hole must be 1 to {len(event.course.holes)}")
    groups = pairings_for(session, event.id)
    p = next((g for g in groups if g.group_number == group_number), None)
    if p is None:
        raise HTTPException(404, "Group not found")
    p.starting_hole = hole
    _relabel(groups)
    return p


def remove_from_groups(session: Session, event: Event, golfer_id: int) -> None:
    """A player withdrawn after locking leaves their group; an empty group is removed."""
    for p in pairings_for(session, event.id):
        if golfer_id in p.golfer_ids:
            p.golfer_ids = [g for g in p.golfer_ids if g != golfer_id]
            if not p.golfer_ids:
                session.delete(p)
            elif p.scorekeeper_id == golfer_id:
                p.scorekeeper_id = p.golfer_ids[0]


def pairings_for(session: Session, event_id: int) -> list[Pairing]:
    return list(session.scalars(select(Pairing).where(Pairing.event_id == event_id).order_by(Pairing.group_number)))


# ---------------- step 8: live play ----------------

def start_event(session: Session, event: Event, actor: Golfer) -> None:
    _require_status(event, "locked")
    for reg in event.registrations:
        if reg.status == "confirmed" and not _round(session, event, reg.golfer_id):
            session.add(Round(event_id=event.id, organization_id=event.organization_id, golfer_id=reg.golfer_id))
    event.status = "live"
    audit(session, event.organization_id, actor, "start", "event", event.id)


def _round(session: Session, event: Event, golfer_id: int) -> Round | None:
    return session.scalar(select(Round).where(Round.event_id == event.id, Round.golfer_id == golfer_id))


def can_score_for(session: Session, actor: Golfer, event: Event, golfer_id: int) -> bool:
    if has_capability(session, actor, event.organization_id, "enter_scores"):
        return True
    # golfers may keep score for their own playing group
    for p in pairings_for(session, event.id):
        if actor.id in p.golfer_ids and golfer_id in p.golfer_ids:
            return True
    return False


def record_scores(session: Session, event: Event, actor: Golfer, entries: list[dict]) -> dict:
    """Idempotent batch upsert used by live and offline-synchronized scoring.

    A score is unique per (round, hole). Replays of the same offline batch update the
    same row; an older client_timestamp never overwrites a newer score.
    """
    _require_status(event, "live", "calculated")
    hole_numbers = {h.number for h in event.course.holes}
    par_by = {h.number: h.par for h in event.course.holes}
    applied = ignored = 0
    for e in entries:
        gid, hole, gross = e["golfer_id"], e["hole"], e["gross"]
        if hole not in hole_numbers:
            raise HTTPException(400, f"Hole {hole} is not on this course")
        if not 1 <= gross <= par_by[hole] + 10:
            raise HTTPException(400, f"Implausible score {gross} on hole {hole}")
        if not can_score_for(session, actor, event, gid):
            raise HTTPException(403, f"Not authorized to enter scores for golfer {gid}")
        rnd = _round(session, event, gid)
        if rnd is None:
            raise HTTPException(400, f"Golfer {gid} has no round in this event")
        ts = e.get("client_timestamp")
        hs = session.scalar(select(HoleScore).where(HoleScore.round_id == rnd.id, HoleScore.hole_number == hole))
        if hs is None:
            rnd.scores.append(HoleScore(hole_number=hole, gross=gross, putts=e.get("putts"),
                                  fairway_hit=e.get("fairway_hit"), green_in_regulation=e.get("gir"),
                                  entered_by=actor.id, client_timestamp=ts,
                                  client_mutation_id=e.get("client_mutation_id")))
            applied += 1
        else:
            stored = hs.client_timestamp
            if ts and stored and _aware(ts) < _aware(stored):
                ignored += 1
                continue
            hs.gross, hs.entered_by, hs.client_timestamp = gross, actor.id, ts
            hs.client_mutation_id = e.get("client_mutation_id")
            for k_in, k_db in (("putts", "putts"), ("fairway_hit", "fairway_hit"), ("gir", "green_in_regulation")):
                if e.get(k_in) is not None:
                    setattr(hs, k_db, e[k_in])
            applied += 1
        session.flush()
        if len(rnd.scores) >= len(hole_numbers):
            rnd.status = "complete"
    if event.status == "calculated":  # score corrected after calculation: results must be recalculated
        event.status = "live"
    return {"applied": applied, "ignored_stale": ignored}


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def player_rounds(session: Session, event: Event, only: str | None = None) -> list[PlayerRound]:
    """Engine view of the field. only='game' or 'skins' restricts to entrants."""
    rounds = {r.golfer_id: r for r in session.scalars(
        select(Round).where(Round.event_id == event.id).options(selectinload(Round.scores)))}
    out = []
    for reg in event.registrations:
        if reg.status not in ACTIVE_REG:
            continue
        if only == "game" and not reg.in_game or only == "skins" and not reg.in_skins:
            continue
        rnd = rounds.get(reg.golfer_id)
        gross = {s.hole_number: s.gross for s in rnd.scores} if rnd else {}
        out.append(PlayerRound(reg.golfer_id, reg.golfer.full_name, gross, reg.playing_handicap or 0,
                               reg.quota, reg.division, reg.team))
    return out


def scorecard(session: Session, event: Event, golfer_id: int) -> dict:
    """Mobile scorecard data: gross entered; strokes, net, points computed by the engine."""
    reg = next((r for r in event.registrations if r.golfer_id == golfer_id), None)
    if reg is None:
        raise HTTPException(404, "Golfer not registered")
    tee = player_tee(session, event, reg)
    holes = holes_for(event, tee)  # yardages from the golfer's own tees
    pr = next((p for p in player_rounds(session, event) if p.player_id == golfer_id), None)
    cfg = DogfightConfig.from_dict(event.settings.get("dogfight"))
    from ..engine.handicap import strokes_per_hole
    strokes = strokes_per_hole(reg.playing_handicap or 0, holes, cfg.max_strokes_per_hole)
    net = net_scores(pr.gross, pr.playing_handicap, holes, cfg.max_strokes_per_hole) if pr else {}
    pts = score_round(pr, holes, cfg).hole_points if pr else {}
    return {
        "golfer_id": golfer_id, "name": reg.golfer.full_name, "division": reg.division,
        "playing_handicap": reg.playing_handicap, "quota": reg.quota, "tee_id": tee.id, "tee": tee.name,
        "holes": [{"hole": h.number, "par": h.par, "stroke_index": h.stroke_index, "yardage": h.yardage,
                   "strokes": strokes.get(h.number, 0), "gross": pr.gross.get(h.number) if pr else None,
                   "net": net.get(h.number), "points": pts.get(h.number)} for h in holes],
        "total_points": sum(pts.values()),
    }


def leaderboard(session: Session, event: Event) -> dict:
    """Live leaderboards for every competition plus provisional skins."""
    holes = holes_for(event)
    field = player_rounds(session, event)
    boards = []
    for comp in event.competitions:
        engine = get_competition(comp.competition_type, comp.config)
        grouped = engine.results(field, holes, by_division=comp.by_division)
        boards.append({
            "competition_id": comp.id, "type": comp.competition_type, "label": engine.label,
            "divisions": [{"division": d, "rows": [_row(r) for r in rows]}
                          for d, rows in sorted(grouped.items(), key=lambda kv: (kv[0] is None, kv[0] or ""))],
        })
    skins = skins_summary(session, event)
    return {"event_id": event.id, "status": event.status, "competitions": boards, "skins": skins,
            "field": field_to_par(session, event, holes, field), "start_type": event.start_type,
            "updated_at": datetime.now(timezone.utc).isoformat()}


def field_to_par(session: Session, event: Event, holes, field: list[PlayerRound]) -> list[dict]:
    """Everyone playing the date, with their gross score against par for the holes played so far.
    Best to par first; players who have not started yet come last."""
    par = {h.number: h.par for h in holes}
    start = {}
    for p in pairings_for(session, event.id):
        for gid in p.golfer_ids:
            start[gid] = {"group": p.group_number, "label": p.starting_label, "tee_time": p.tee_time}
    rows = []
    for pr in field:
        played = {h: g for h, g in pr.gross.items() if h in par}
        rows.append({"golfer_id": pr.player_id, "name": pr.name, **start.get(pr.player_id, {"group": None}),
                     "thru": len(played), "complete": len(played) == len(par),
                     "gross": sum(played.values()) if played else None,
                     "to_par": sum(g - par[h] for h, g in played.items()) if played else None})
    rows.sort(key=lambda r: (r["to_par"] is None, r["to_par"] or 0, -r["thru"], r["name"]))
    return rows


def _row(r) -> dict:
    return {"golfer_id": r.player_id, "name": r.name, "team": r.team, "division": r.division,
            "position": r.position, "tied": r.tied, "score": r.score, "display": r.display, "thru": r.thru,
            "details": {k: v for k, v in r.details.items() if k != "hole_points"}}


def _skins_groups(event: Event, field: list[PlayerRound], cfg: SkinsConfig) -> dict[str, list[PlayerRound]]:
    if cfg.field == "division":
        groups: dict[str, list[PlayerRound]] = {}
        for p in field:
            groups.setdefault(p.division or "Unassigned", []).append(p)
        return groups
    return {"all": field}


def skins_summary(session: Session, event: Event) -> list[dict]:
    cfg = SkinsConfig.from_dict(event.settings.get("skins"))
    fee = event.settings.get("skins_fee_cents", 0)
    out = []
    for name, players in _skins_groups(event, player_rounds(session, event, "skins"), cfg).items():
        res = calculate_skins(players, holes_for(event), cfg, fee * len(players))
        out.append({
            "field": name, "entrants": len(players), "pool_cents": res.pool_cents,
            "total_skins": res.total_units, "value_per_skin_cents": res.value_per_unit_cents,
            "holes": [{"hole": h.hole, "par": h.par, "status": h.status, "provisional": h.provisional,
                       "winner_id": h.winner_id, "winner": h.winner_name, "score": h.winning_score,
                       "units": h.units, "counts": h.qualifying_counts} for h in res.holes],
            "payouts": [{"golfer_id": pid, "skins": res.skins_won[pid], "amount_cents": amt}
                        for pid, amt in sorted(res.payouts.items(), key=lambda kv: -kv[1])],
            "unawarded_cents": res.unawarded_cents,
            "hole_in_ones": res.hole_in_ones,
        })
    return out


# ---------------- step 9: calculate ----------------

def calculate(session: Session, event: Event, actor: Golfer) -> dict:
    _require_status(event, "live", "calculated")
    incomplete = [p.name for p in player_rounds(session, event) if p.holes_played() < len(event.course.holes)]
    holes = holes_for(event)
    s = event.settings
    # clear previous calculation (recalculation is allowed until approval)
    for model in (CompetitionResult, SkinsResultRow, PayoutRecord, PrizePool):
        session.execute(delete(model).where(model.event_id == event.id))
    field = player_rounds(session, event)

    money_comp = None
    for comp in event.competitions:
        engine = get_competition(comp.competition_type, comp.config)
        for div, rows in engine.results(field, holes, by_division=comp.by_division).items():
            for r in rows:
                session.add(CompetitionResult(
                    event_id=event.id, organization_id=event.organization_id, event_competition_id=comp.id,
                    golfer_id=r.player_id, team=r.team, division=r.division if comp.by_division else None,
                    position=r.position, tied=r.tied, score=r.score, display=r.display,
                    details={k: v for k, v in r.details.items() if k != "hole_points"}))
        if comp.is_money_game and money_comp is None:
            money_comp = (comp, engine)

    pools: list = []
    collected = 0
    report = {"game": [], "skins": []}
    if s.get("plays_for_money", True):
        # ---- game money ----
        if money_comp and s.get("game_fee_cents", 0):
            comp, engine = money_comp
            rule = PayoutRule.from_dict(s.get("game_payout"))
            entrants = [p for p in player_rounds(session, event, "game")]
            by_div = s.get("game_payout_basis", "division") == "division"
            groups = engine.results(entrants, holes, by_division=by_div)
            for div, rows in groups.items():
                gross_pool = s["game_fee_cents"] * len(rows)
                collected += gross_pool
                standings = [Standing(r.player_id, r.position) for r in rows if r.player_id is not None]
                pp = pay_standings(gross_pool, standings, rule)
                pools.append(pp)
                pool = PrizePool(event_id=event.id, organization_id=event.organization_id, kind="game",
                                 division=div, entrants=len(rows), collected_cents=gross_pool,
                                 deduction_cents=pp.deduction_cents, awarded_cents=pp.awarded_cents,
                                 unawarded_cents=pp.unawarded_cents, rule=s.get("game_payout"))
                session.add(pool)
                session.flush()
                pos = {r.player_id: r.position for r in rows}
                for pid, amt in pp.awards.items():
                    session.add(PayoutRecord(event_id=event.id, organization_id=event.organization_id,
                                             prize_pool_id=pool.id, golfer_id=pid, kind="game",
                                             position=pos.get(pid), amount_cents=amt))
                report["game"].append({"division": div, "entrants": len(rows), "pool_cents": gross_pool,
                                       "deduction_cents": pp.deduction_cents, "awards": pp.awards,
                                       "unawarded_cents": pp.unawarded_cents})
        # ---- skins money ----
        cfg = SkinsConfig.from_dict(s.get("skins"))
        fee = s.get("skins_fee_cents", 0)
        for name, players in _skins_groups(event, player_rounds(session, event, "skins"), cfg).items():
            res = calculate_skins(players, holes, cfg, fee * len(players))
            for h in res.holes:
                session.add(SkinsResultRow(event_id=event.id, organization_id=event.organization_id, field=name,
                                           hole_number=h.hole, status=h.status, winner_id=h.winner_id,
                                           winning_score=h.winning_score, units=h.units,
                                           qualifying_counts=h.qualifying_counts))
            if not fee:
                continue
            collected += res.pool_cents
            pool = PrizePool(event_id=event.id, organization_id=event.organization_id, kind="skins",
                             division=None if name == "all" else name, entrants=len(players),
                             collected_cents=res.pool_cents, awarded_cents=sum(res.payouts.values()),
                             unawarded_cents=res.unawarded_cents, rule=s.get("skins"))
            session.add(pool)
            session.flush()
            for pid, amt in res.payouts.items():
                session.add(PayoutRecord(event_id=event.id, organization_id=event.organization_id,
                                         prize_pool_id=pool.id, golfer_id=pid, kind="skins",
                                         position=None, amount_cents=amt))
            from ..engine.payouts import PoolPayout
            pools.append(PoolPayout(res.pool_cents, 0, res.payouts, res.unawarded_cents))
            report["skins"].append({"field": name, "entrants": len(players), "pool_cents": res.pool_cents,
                                    "skins": res.total_units, "value_per_skin_cents": res.value_per_unit_cents,
                                    "awards": res.payouts, "unawarded_cents": res.unawarded_cents})
    rec = reconcile(collected, pools)
    event.status = "calculated"
    audit(session, event.organization_id, actor, "calculate", "event", event.id)
    return {
        "incomplete_rounds": incomplete,
        "payouts": report,
        "reconciliation": {"collected_cents": rec.collected_cents, "paid_cents": rec.paid_cents,
                           "deductions_cents": rec.deductions_cents, "unawarded_cents": rec.unawarded_cents,
                           "balanced": rec.balanced},
    }


# ---------------- steps 10-11: approve ----------------

def approve(session: Session, event: Event, actor: Golfer) -> dict:
    _require_status(event, "calculated")
    payouts = session.scalars(select(PayoutRecord).where(PayoutRecord.event_id == event.id)).all()
    for p in payouts:
        p.approved = True
    for rnd in session.scalars(select(Round).where(Round.event_id == event.id)):
        rnd.status = "verified"
    event.status = "approved"
    audit(session, event.organization_id, actor, "approve", "event", event.id,
          {"payout_total_cents": sum(p.amount_cents for p in payouts)})
    return {"approved_payouts": len(payouts), "total_cents": sum(p.amount_cents for p in payouts)}


def payout_report(session: Session, event: Event) -> list[dict]:
    names = {r.golfer_id: r.golfer.full_name for r in event.registrations}
    rows: dict[int, dict] = {}
    for p in session.scalars(select(PayoutRecord).where(PayoutRecord.event_id == event.id)):
        row = rows.setdefault(p.golfer_id, {"golfer_id": p.golfer_id, "name": names.get(p.golfer_id, "?"),
                                            "game_cents": 0, "skins_cents": 0, "approved": p.approved})
        row["game_cents" if p.kind == "game" else "skins_cents"] += p.amount_cents
    for r in rows.values():
        r["total_cents"] = r["game_cents"] + r["skins_cents"]
    return sorted(rows.values(), key=lambda r: (-r["total_cents"], r["name"]))


# ---------------- step 12: close ----------------

def close_event(session: Session, event: Event, actor: Golfer) -> dict:
    _require_status(event, "approved")
    s = event.settings
    holes = holes_for(event)
    pars = {h.number: h.par for h in holes}
    played_on = event.start_at.date()
    oid = event.organization_id
    payouts = session.scalars(select(PayoutRecord).where(PayoutRecord.event_id == event.id)).all()
    won: dict[int, dict] = {}
    for p in payouts:
        won.setdefault(p.golfer_id, {"game": 0, "skins": 0})[p.kind] += p.amount_cents
    skins_units: dict[int, int] = {}
    for row in session.scalars(select(SkinsResultRow).where(SkinsResultRow.event_id == event.id)):
        if row.winner_id:
            skins_units[row.winner_id] = skins_units.get(row.winner_id, 0) + row.units
    div_winners = {r.golfer_id for r in session.scalars(select(CompetitionResult).join(EventCompetition).where(
        CompetitionResult.event_id == event.id, EventCompetition.is_money_game.is_(True),
        CompetitionResult.position == 1))}

    dcfg = DogfightConfig.from_dict(s.get("dogfight"))
    qcfg = QuotaConfig.from_dict(s.get("quota"))
    plays_money = s.get("plays_for_money", True)
    quota_changes = []
    for pr in player_rounds(session, event):
        reg = next(r for r in event.registrations if r.golfer_id == pr.player_id)
        if not pr.gross:
            reg.status = "no_show"
            continue
        fees = (s.get("game_fee_cents", 0) if reg.in_game else 0) + (s.get("skins_fee_cents", 0) if reg.in_skins else 0)
        if not plays_money:
            fees = 0
        df = score_round(pr, holes, dcfg)
        net = net_scores(pr.gross, pr.playing_handicap, holes)
        session.add(PlayerStatistic(
            golfer_id=pr.player_id, organization_id=oid, event_id=event.id, season_id=event.season_id,
            course_id=event.course_id, played_on=played_on, holes=len(pr.gross),
            gross_total=sum(pr.gross.values()), net_total=sum(net.values()),
            to_par_counts={str(k): v for k, v in tally_to_par(pr.gross, pars).items()},
            handicap_index=reg.handicap_index, division=reg.division, dogfight_points=df.earned,
            quota=reg.quota, skins_won=skins_units.get(pr.player_id, 0),
            game_winnings_cents=won.get(pr.player_id, {}).get("game", 0),
            skins_winnings_cents=won.get(pr.player_id, {}).get("skins", 0),
            entry_fees_cents=fees, division_win=pr.player_id in div_winners))
        # entry fee receipts (externally collected; recorded for the treasurer)
        if plays_money:
            if reg.in_game and s.get("game_fee_cents"):
                session.add(FinancialTransaction(organization_id=oid, golfer_id=pr.player_id, event_id=event.id,
                                                 season_id=event.season_id, category="game_entry",
                                                 amount_cents=s["game_fee_cents"], transaction_date=played_on,
                                                 description=event.name))
            if reg.in_skins and s.get("skins_fee_cents"):
                session.add(FinancialTransaction(organization_id=oid, golfer_id=pr.player_id, event_id=event.id,
                                                 season_id=event.season_id, category="skins_entry",
                                                 amount_cents=s["skins_fee_cents"], transaction_date=played_on,
                                                 description=event.name))
        # quota adjustment
        m = session.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == oid, OrganizationMembership.golfer_id == pr.player_id))
        history = [ps.dogfight_points for ps in session.scalars(
            select(PlayerStatistic).where(PlayerStatistic.organization_id == oid,
                                          PlayerStatistic.golfer_id == pr.player_id,
                                          PlayerStatistic.dogfight_points.is_not(None))
            .order_by(PlayerStatistic.played_on))] + [df.earned]
        season_pts = history if event.season_id is None else [ps.dogfight_points for ps in session.scalars(
            select(PlayerStatistic).where(PlayerStatistic.season_id == event.season_id,
                                          PlayerStatistic.golfer_id == pr.player_id))] + [df.earned]
        old = reg.quota or 0
        new = next_quota(qcfg, old, history, season_pts, reg.course_handicap)
        if m and new != old:
            m.points_quota = new
            session.add(QuotaHistory(golfer_id=pr.player_id, organization_id=oid, event_id=event.id,
                                     old_quota=old, new_quota=new, reason=qcfg.method))
            quota_changes.append({"golfer_id": pr.player_id, "old": old, "new": new})

    for p in payouts:
        session.add(FinancialTransaction(organization_id=oid, golfer_id=p.golfer_id, event_id=event.id,
                                         season_id=event.season_id,
                                         category="game_payout" if p.kind == "game" else "skins_payout",
                                         amount_cents=-p.amount_cents, transaction_date=played_on,
                                         description=event.name))
    # unawarded prize disposition
    for pool in session.scalars(select(PrizePool).where(PrizePool.event_id == event.id)):
        if pool.unawarded_cents <= 0:
            continue
        disposition = (pool.rule or {}).get("unawarded", "carryover") if pool.kind == "game" else s.get("skins_payout_unawarded", "carryover")
        if disposition == "refund":
            entrant_ids = [r.golfer_id for r in event.registrations if r.status == "confirmed" and
                           (r.in_game if pool.kind == "game" else r.in_skins) and
                           (pool.division is None or r.division == pool.division)]
            for gid, amt in zip(entrant_ids, split_evenly(pool.unawarded_cents, len(entrant_ids))):
                if amt:
                    session.add(FinancialTransaction(organization_id=oid, golfer_id=gid, event_id=event.id,
                                                     category="refund", amount_cents=-amt, transaction_date=played_on,
                                                     description=f"Unawarded {pool.kind} refund"))
        else:
            session.add(FinancialTransaction(organization_id=oid, event_id=event.id, category="carryover",
                                             amount_cents=0, transaction_date=played_on,
                                             description=f"{pool.kind} carryover balance {pool.unawarded_cents/100:.2f}"))
    event.status = "closed"
    audit(session, oid, actor, "close", "event", event.id, {"quota_changes": len(quota_changes)})
    return {"closed": True, "quota_changes": quota_changes}
