"""League day: events, registration, pairings, live scoring, leaderboards, results, payouts, reports."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..engine.dogfight import DogfightConfig
from ..fileio.tables import export_table
from ..models import CompetitionResult, CourseTee, Event, EventCompetition, GolfCourse, Golfer, Pairing, RecurringSchedule
from ..security import current_user, has_capability, require
from ..services import league_day
from ..services import schedule as sched_svc
from ..services.notify import notify
from .common import file_response, get_event, get_org, money

router = APIRouter(prefix="/api", tags=["league day"])


class CompetitionIn(BaseModel):
    competition_type: str = "dogfight"
    by_division: bool = True
    is_money_game: bool = False
    config: dict | None = None


class EventIn(BaseModel):
    name: str
    course_id: int
    tee_id: int
    start_at: datetime
    registration_deadline: datetime | None = None
    season_id: int | None = None
    start_type: str = Field("tee_times", pattern="^(tee_times|shotgun)$")
    start_holes: list[int] | None = Field(None, max_length=72)  # shotgun: group 1's starting hole, group 2's, ...
    tee_interval_minutes: int = Field(10, ge=5, le=20)
    max_players: int | None = Field(None, ge=1)
    competitions: list[CompetitionIn] | None = None
    settings: dict | None = Field(None, description="Overrides of league defaults for this date (fees, payouts, skins...)")


@router.post("/organizations/{org_id}/events")
def create_event(org_id: int, body: EventIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    org = get_org(session, user, org_id, "manage_events")
    tee = session.get(CourseTee, body.tee_id)
    if tee is None or tee.course_id != body.course_id or session.get(GolfCourse, body.course_id) is None:
        raise HTTPException(400, "Tee set does not belong to the course")
    data = body.model_dump()
    data["competitions"] = [c.model_dump() for c in body.competitions] if body.competitions else None
    ev = league_day.create_event(session, org, user, data)
    session.commit()
    return event_detail(ev.id, user, session)


def tee_options(e: Event) -> list[dict]:
    """The tees on a date's course, longest first, for the tee boxes."""
    return [{"id": t.id, "name": t.name, "par": t.par, "slope": t.slope, "course_rating": t.course_rating}
            for t in sorted(e.course.tees, key=lambda t: -(sum((t.yardages or {}).values()) or t.course_rating))]


@router.get("/events/{event_id}")
def event_detail(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id)
    show_money = has_capability(session, user, e.organization_id, "view_finances")
    settings = dict(e.settings)
    return {
        "id": e.id, "organization_id": e.organization_id, "name": e.name, "status": e.status,
        "start_at": e.start_at, "start_type": e.start_type, "start_holes": e.start_holes, "course": {"id": e.course.id, "name": e.course.name,
        "facility": e.course.facility.name}, "tee": {"id": e.tee.id, "name": e.tee.name, "slope": e.tee.slope,
        "course_rating": e.tee.course_rating, "par": e.tee.par},
        "settings": settings, "rules_version": e.rules_version, "max_players": e.max_players,
        "competitions": [{"id": c.id, "type": c.competition_type, "by_division": c.by_division,
                          "is_money_game": c.is_money_game, "config": c.config} for c in e.competitions],
        "tees": tee_options(e),
        "registrations": [{"golfer_id": r.golfer_id, "name": r.golfer.full_name, "status": r.status,
                           "in_game": r.in_game, "in_skins": r.in_skins, "handicap_index": r.handicap_index,
                           "course_handicap": r.course_handicap, "playing_handicap": r.playing_handicap,
                           "quota": r.quota, "division": r.division, "team": r.team,
                           "tee_id": (t := league_day.player_tee(session, e, r)).id, "tee": t.name,
                           "play_with": r.play_with}
                          for r in sorted(e.registrations, key=lambda r: r.golfer.last_name)],
        "holes": len(e.course.holes),
        "pairings": [{"group": p.group_number, "tee_time": p.tee_time, "starting_hole": p.starting_hole,
                      "label": p.starting_label, "golfer_ids": p.golfer_ids, "scorekeeper_id": p.scorekeeper_id}
                     for p in league_day.pairings_for(session, e.id)],
        "can_manage": has_capability(session, user, e.organization_id, "manage_events"),
        "show_money": show_money,
    }


class EventPatch(BaseModel):
    name: str | None = Field(None, min_length=1)
    start_at: datetime | None = None
    course_id: int | None = None
    tee_id: int | None = None
    registration_deadline: datetime | None = None
    start_type: str | None = Field(None, pattern="^(tee_times|shotgun)$")
    tee_interval_minutes: int | None = Field(None, ge=5, le=20)
    max_players: int | None = Field(None, ge=1)


@router.patch("/events/{event_id}")
def change_playing_date(event_id: int, body: EventPatch, user: Golfer = Depends(current_user),
                        session: Session = Depends(get_session)):
    """Change a scheduled playing date (date, time, course, tees, limits). Registered golfers are notified."""
    e = get_event(session, user, event_id, "manage_events")
    sched_svc.update_event(session, e, user, body.model_dump(exclude_unset=True))
    session.commit()
    return event_detail(e.id, user, session)


@router.delete("/events/{event_id}")
def delete_playing_date(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Delete a playing date from the schedule (only before play starts)."""
    e = get_event(session, user, event_id, "manage_events")
    sched_svc.delete_event(session, e, user)
    session.commit()
    return {"deleted": event_id}


class SchedulePatch(BaseModel):
    name: str | None = Field(None, min_length=1)
    weekday: int | None = Field(None, ge=0, le=6)
    start_time: str | None = Field(None, pattern=r"^\d{2}:\d{2}$")
    course_id: int | None = None
    tee_id: int | None = None
    remove_outside_season: bool = False  # confirm deleting dates the new weekday pushes out of the season


def _get_schedule(session: Session, user: Golfer, schedule_id: int) -> RecurringSchedule:
    s = session.get(RecurringSchedule, schedule_id)
    if s is None:
        raise HTTPException(404, "Schedule not found")
    require(session, user, s.organization_id, "manage_events")
    return s


@router.patch("/schedules/{schedule_id}")
def change_schedule(schedule_id: int, body: SchedulePatch, user: Golfer = Depends(current_user),
                    session: Session = Depends(get_session)):
    """Change a recurring schedule; all future dates not yet started follow the change."""
    s = _get_schedule(session, user, schedule_id)
    out = sched_svc.update_schedule(session, s, user, body.model_dump(exclude_unset=True))
    session.commit()
    return out


@router.delete("/schedules/{schedule_id}")
def delete_schedule(schedule_id: int, delete_future_dates: bool = True, user: Golfer = Depends(current_user),
                    session: Session = Depends(get_session)):
    s = _get_schedule(session, user, schedule_id)
    out = sched_svc.delete_schedule(session, s, user, delete_future_dates)
    session.commit()
    return out


class SettingsPatch(BaseModel):
    settings: dict


@router.patch("/events/{event_id}/settings")
def patch_settings(event_id: int, body: SettingsPatch, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Override money/competition settings for this playing date only."""
    e = get_event(session, user, event_id, "manage_events")
    if e.status in ("approved", "closed"):
        raise HTTPException(409, "Settings are frozen after approval")
    e.settings = {**e.settings, **body.settings}
    session.commit()
    return e.settings


class RegisterIn(BaseModel):
    golfer_ids: list[int] | None = None  # omitted = register myself
    in_game: bool = True
    in_skins: bool = True
    tee_id: int | None = None  # omitted = the golfer's roster tees, or the date's tees


@router.post("/events/{event_id}/registrations")
def register(event_id: int, body: RegisterIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id, "register")
    ids = body.golfer_ids or [user.id]
    # League and Super Administrators sign players up at any time until play starts, even after sign-up closes
    if ids != [user.id]:
        require(session, user, e.organization_id, "manage_events")
    elif not has_capability(session, user, e.organization_id, "manage_events"):
        league_day.check_signup_open(e)
    regs = league_day.register(session, e, ids, body.in_game, body.in_skins, body.tee_id)
    if e.status == "locked":
        session.flush()
        league_day.add_late_players(session, e, regs)
    session.commit()
    return [{"golfer_id": r.golfer_id, "status": r.status} for r in regs]


@router.delete("/events/{event_id}/registrations/{golfer_id}")
def withdraw(event_id: int, golfer_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id)
    if golfer_id != user.id:
        require(session, user, e.organization_id, "manage_events")
    elif not has_capability(session, user, e.organization_id, "manage_events"):
        league_day.check_signup_open(e)
    if e.status not in ("scheduled", "registration_open", "locked"):
        raise HTTPException(409, "Play has started: the field can no longer change")
    league_day.withdraw(session, e, golfer_id)
    if e.status == "locked":
        league_day.remove_from_groups(session, e, golfer_id)
    session.commit()
    return {"ok": True}


class TeeIn(BaseModel):
    tee_id: int | None = None  # empty = back to the golfer's roster tees, or the date's tees


@router.put("/events/{event_id}/registrations/{golfer_id}/tee")
def change_tee(event_id: int, golfer_id: int, body: TeeIn, user: Golfer = Depends(current_user),
               session: Session = Depends(get_session)):
    """A golfer changes their own tees while sign-up is open; administrators change anyone's until results
    are calculated (Sign Up and Live Scoring). After locking, that golfer's handicap is worked out again."""
    e = get_event(session, user, event_id)
    if not has_capability(session, user, e.organization_id, "manage_events"):
        if golfer_id != user.id:
            raise HTTPException(403, "Only administrators can change another golfer's tees")
        league_day.check_signup_open(e)
        if e.status not in ("scheduled", "registration_open"):
            raise HTTPException(409, "Handicaps are locked. Ask your league administrator to change your tees.")
    reg = next((r for r in e.registrations if r.golfer_id == golfer_id and r.status in ("confirmed", "waitlist")), None)
    if reg is None:
        raise HTTPException(404, "Not signed up for this date")
    tee = league_day.set_player_tee(session, e, reg, body.tee_id, user)
    session.commit()
    return {"golfer_id": golfer_id, "tee_id": tee.id, "tee": tee.name, "course_handicap": reg.course_handicap,
            "playing_handicap": reg.playing_handicap}


@router.post("/events/{event_id}/lock")
def lock(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id, "manage_events")
    out = league_day.lock_event(session, e, user)
    session.commit()
    return out


class FlightsIn(BaseModel):
    count: int = Field(ge=1, le=12)
    basis: str = Field("handicap", pattern="^(handicap|quota)$")
    names: list[str] | None = None


@router.post("/events/{event_id}/flights")
def auto_flights(event_id: int, body: FlightsIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id, "manage_events")
    if body.names and len(body.names) != body.count:
        raise HTTPException(400, "Provide one name per flight")
    out = league_day.set_auto_flights(session, e, body.count, body.basis, body.names)
    session.commit()
    return out


class RegistrationPatch(BaseModel):
    division: str | None = None
    team: str | None = None
    quota: int | None = None
    playing_handicap: int | None = None
    in_game: bool | None = None
    in_skins: bool | None = None


@router.patch("/events/{event_id}/registrations/{golfer_id}")
def patch_registration(event_id: int, golfer_id: int, body: RegistrationPatch, user: Golfer = Depends(current_user),
                       session: Session = Depends(get_session)):
    """Manual day-of-play adjustments (division, team, quota, handicap) before scoring starts."""
    e = get_event(session, user, event_id, "manage_events")
    if e.status not in ("registration_open", "scheduled", "locked"):
        raise HTTPException(409, "Registrations are frozen once play starts")
    reg = next((r for r in e.registrations if r.golfer_id == golfer_id), None)
    if reg is None:
        raise HTTPException(404, "Not registered")
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(reg, k, v)
    if "quota" in changes and "division" not in changes and e.status == "locked":
        league_day.set_flight(session, e, reg)
    session.commit()
    return {"ok": True}


class PairingsIn(BaseModel):
    mode: str = Field("random", pattern="^(random|similar|balanced)$")
    seed: int | None = None
    group_size: int = Field(4, ge=2, le=5)


@router.post("/events/{event_id}/pairings")
def pairings(event_id: int, body: PairingsIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id, "manage_events")
    ps = league_day.generate_pairings(session, e, body.mode, body.seed, body.group_size)
    session.commit()
    return [{"group": p.group_number, "tee_time": p.tee_time, "label": p.starting_label, "golfer_ids": p.golfer_ids} for p in ps]


class StartTypeIn(BaseModel):
    start_type: str = Field(pattern="^(tee_times|shotgun)$")


@router.put("/events/{event_id}/start-type")
def change_start_type(event_id: int, body: StartTypeIn, user: Golfer = Depends(current_user),
                      session: Session = Depends(get_session)):
    """Tee times or a shotgun start. Groups keep their players; a shotgun gives each group a starting hole."""
    e = get_event(session, user, event_id, "manage_events")
    league_day.set_start_type(session, e, body.start_type)
    session.commit()
    return event_detail(e.id, user, session)


class StartHoleIn(BaseModel):
    hole: int


@router.put("/events/{event_id}/pairings/{group}/start")
def change_starting_hole(event_id: int, group: int, body: StartHoleIn, user: Golfer = Depends(current_user),
                         session: Session = Depends(get_session)):
    """Shotgun start: send one group to its starting hole. Live Scoring opens that group on it."""
    e = get_event(session, user, event_id, "manage_events")
    league_day.set_starting_hole(session, e, group, body.hole)
    session.commit()
    return event_detail(e.id, user, session)


class PlayingGroupIn(BaseModel):
    golfer_ids: list[int] = Field(default_factory=list, max_length=3)  # the others; empty = leave my group


@router.put("/events/{event_id}/my-playing-group")
def my_playing_group(event_id: int, body: PlayingGroupIn, user: Golfer = Depends(current_user),
                     session: Session = Depends(get_session)):
    """A signed-up player picks up to 3 others to play with while sign-up is open. Pairings keep them together."""
    e = get_event(session, user, event_id, "register")
    if not has_capability(session, user, e.organization_id, "manage_events"):
        league_day.check_signup_open(e)
    group = league_day.set_playing_group(session, e, user.id, body.golfer_ids)
    session.commit()
    return {"golfer_ids": group}


class GroupSignUpIn(BaseModel):
    golfer_ids: list[int] = Field(min_length=1, max_length=3)  # the others: 1 = twosome, 2 = threesome, 3 = foursome
    tee_id: int | None = None  # my tees


@router.post("/events/{event_id}/group-signup")
def group_sign_up(event_id: int, body: GroupSignUpIn, user: Golfer = Depends(current_user),
                  session: Session = Depends(get_session)):
    """Sign up as a twosome, threesome or foursome in one step. The other players are told, and can cancel."""
    e = get_event(session, user, event_id, "register")
    if not has_capability(session, user, e.organization_id, "manage_events"):
        league_day.check_signup_open(e)
    added = league_day.group_sign_up(session, e, user.id, body.golfer_ids, body.tee_id)
    notify(session, e.organization_id, added, f"You're signed up: {e.name}",
           f"{user.full_name} signed you up to play together on {e.start_at:%A %b %d at %I:%M %p}. "
           "Open the Sign Up page to change your tees or cancel.")
    session.commit()
    return {"golfer_ids": [user.id, *body.golfer_ids], "added": added}


class AssignGroupIn(BaseModel):
    golfer_ids: list[int] = Field(min_length=1, max_length=4)
    to: str = Field(min_length=1, max_length=40)  # a group, "new", or "none" (before pairings are made)


@router.put("/events/{event_id}/assign-group")
def assign_group(event_id: int, body: AssignGroupIn, user: Golfer = Depends(current_user),
                 session: Session = Depends(get_session)):
    """The administrator puts individuals, twosomes or threesomes into a group before play starts."""
    e = get_event(session, user, event_id, "manage_events")
    league_day.assign_group(session, e, user, body.golfer_ids, body.to)
    session.commit()
    return event_detail(e.id, user, session)


@router.post("/events/{event_id}/start")
def start(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id, "manage_events")
    league_day.start_event(session, e, user)
    session.commit()
    return {"status": e.status}


class ScoreIn(BaseModel):
    golfer_id: int
    hole: int
    gross: int
    putts: int | None = None
    fairway_hit: bool | None = None
    gir: bool | None = None
    client_timestamp: datetime | None = None
    client_mutation_id: str | None = None


class ScoresIn(BaseModel):
    scores: list[ScoreIn] = Field(max_length=400)


@router.put("/events/{event_id}/scores")
def put_scores(event_id: int, body: ScoresIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Batch score entry. Safe to replay (offline sync): never duplicates scores."""
    e = get_event(session, user, event_id)
    out = league_day.record_scores(session, e, user, [s.model_dump() for s in body.scores])
    session.commit()
    return out


@router.get("/events/{event_id}/scorecard/{golfer_id}")
def scorecard(event_id: int, golfer_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id)
    return league_day.scorecard(session, e, golfer_id)


def group_cards(session: Session, e: Event, pairing: Pairing, groups: list[int]) -> dict:
    """One group's scorecards, with the scoring rules so a phone can total them without a connection."""
    return {"group": pairing.group_number, "label": pairing.starting_label, "tee_time": pairing.tee_time, "all_groups": groups,
            "starting_hole": pairing.starting_hole, "shotgun": e.start_type == "shotgun",
            "scoring": DogfightConfig.from_dict(e.settings.get("dogfight")).to_dict(), "tees": tee_options(e),
            "cards": [league_day.scorecard(session, e, gid) for gid in pairing.golfer_ids]}


@router.get("/events/{event_id}/my-group")
def my_group(event_id: int, group: int | None = None, user: Golfer = Depends(current_user),
             session: Session = Depends(get_session)):
    """The caller's playing group with scorecards: the mobile scoring screen's data.
    Scorekeepers and administrators may open any group with ?group=N."""
    e = get_event(session, user, event_id)
    pairings = league_day.pairings_for(session, e.id)
    scorer = has_capability(session, user, e.organization_id, "enter_scores")
    if group is not None:
        if not scorer:
            raise HTTPException(403, "Only scorekeepers can open other groups")
        found = next((p for p in pairings if p.group_number == group), None)
    else:
        found = next((p for p in pairings if user.id in p.golfer_ids), None)
        if found is None and scorer and pairings:
            found = pairings[0]
    if found is None:
        raise HTTPException(404, "You are not in a playing group for this event")
    return group_cards(session, e, found, [p.group_number for p in pairings] if scorer else [found.group_number])


@router.get("/events/{event_id}/leaderboard")
def leaderboard(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id)
    board = league_day.leaderboard(session, e)
    if not has_capability(session, user, e.organization_id, "view_finances") and not e.settings.get("public_money", True):
        for s in board["skins"]:
            s["payouts"] = [{**p, "amount_cents": None} for p in s["payouts"]]
    return board


@router.post("/events/{event_id}/calculate")
def calculate(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id, "manage_events")
    out = league_day.calculate(session, e, user)
    session.commit()
    return out


@router.post("/events/{event_id}/approve")
def approve(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id, "manage_events")
    if e.settings.get("plays_for_money"):  # money settlement needs the treasurer / league admin
        require(session, user, e.organization_id, "manage_finances")
    out = league_day.approve(session, e, user)
    session.commit()
    return out


@router.put("/events/{event_id}/approved-scores")
def change_approved_scores(event_id: int, body: ScoresIn, user: Golfer = Depends(current_user),
                           session: Session = Depends(get_session)):
    """Correct scores after approval (before the date is closed). Payouts are worked out again and stay approved."""
    e = get_event(session, user, event_id, "manage_events")
    if e.settings.get("plays_for_money"):  # it approves the new payouts, so it needs the same right as approving
        require(session, user, e.organization_id, "manage_finances")
    out = league_day.correct_scores(session, e, user, [s.model_dump() for s in body.scores])
    session.commit()
    return out


@router.post("/events/{event_id}/close")
def close(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id, "manage_events")
    out = league_day.close_event(session, e, user)
    session.commit()
    return out


@router.get("/events/{event_id}/payouts")
def payouts(event_id: int, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    e = get_event(session, user, event_id)
    return league_day.payout_report(session, e)


# ---------------- reports (PDF / Excel / CSV / TXT) ----------------

REPORTS = ("registrations", "pairings", "results", "skins", "payouts")


@router.get("/events/{event_id}/reports/{kind}")
def event_report(event_id: int, kind: str, format: str = Query("pdf", pattern="^(csv|xlsx|txt|pdf)$"),
                 user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    if kind not in REPORTS:
        raise HTTPException(404, f"Unknown report; choose from {REPORTS}")
    e = get_event(session, user, event_id)
    names = {r.golfer_id: r.golfer.full_name for r in e.registrations}
    title = f"{e.name} — {kind.title()}"
    if kind == "registrations":
        headers = ["Golfer", "Status", "HI", "Course Hcp", "Playing Hcp", "Quota", "Division", "Game", "Skins"]
        rows = [[r.golfer.full_name, r.status, r.handicap_index, r.course_handicap, r.playing_handicap, r.quota,
                 r.division, "Y" if r.in_game else "", "Y" if r.in_skins else ""]
                for r in sorted(e.registrations, key=lambda r: r.golfer.last_name)]
    elif kind == "pairings":
        headers = ["Group", "Start", "Tee time", "Players"]
        rows = [[p.group_number, p.starting_label, p.tee_time.strftime("%I:%M %p") if p.tee_time else "",
                 ", ".join(names.get(g, "?") for g in p.golfer_ids)] for p in league_day.pairings_for(session, e.id)]
    elif kind == "results":
        headers = ["Competition", "Division", "Pos", "Golfer", "Score", "Details"]
        rows = []
        q = select(CompetitionResult, EventCompetition).join(EventCompetition).where(CompetitionResult.event_id == e.id) \
            .order_by(EventCompetition.id, CompetitionResult.division, CompetitionResult.position)
        for res, comp in session.execute(q):
            det = res.details or {}
            extra = f"quota {det['quota']} / earned {det['earned']}" if "quota" in det else ""
            rows.append([comp.competition_type, res.division or "Field", f"{'T' if res.tied else ''}{res.position}",
                         names.get(res.golfer_id, res.team or ""), res.display, extra])
        if not rows:
            raise HTTPException(409, "No calculated results yet")
    elif kind == "skins":
        headers = ["Field", "Hole", "Par", "Birdies", "Eagles", "Result", "Skins"]
        rows = []
        for s in league_day.skins_summary(session, e):
            for h in s["holes"]:
                result = h["winner"] if h["status"] == "won" else {"cut": "Cut", "no_skin": "No skin", "pending": "Pending"}[h["status"]]
                rows.append([s["field"], h["hole"], h["par"], h["counts"].get("birdie", 0),
                             h["counts"].get("eagle", 0) + h["counts"].get("albatross", 0),
                             result + (" (prov.)" if h["provisional"] and h["status"] != "pending" else ""), h["units"] or ""])
            for p in s["payouts"]:
                rows.append([s["field"], "", "", "", "", names.get(p["golfer_id"], "?"), f"{p['skins']} = {money(p['amount_cents'])}"])
    else:  # payouts
        headers = ["Golfer", "Game", "Skins", "Total", "Approved"]
        rep = league_day.payout_report(session, e)
        rows = [[r["name"], money(r["game_cents"]), money(r["skins_cents"]), money(r["total_cents"]),
                 "Yes" if r["approved"] else "Pending"] for r in rep]
        rows.append(["Total", money(sum(r["game_cents"] for r in rep)), money(sum(r["skins_cents"] for r in rep)),
                     money(sum(r["total_cents"] for r in rep)), ""])
    data, media = export_table(format, title, headers, rows, f"{e.course.facility.name} · {e.start_at:%A %b %d, %Y}")
    return file_response(data, media, f"{e.name}-{kind}.{format}")
