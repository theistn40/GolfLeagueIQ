"""Calendar playing schedule maintenance: change and delete playing dates and recurring schedules.

Only dates that have not started play can be changed or deleted, so completed results
and their history are never altered.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CourseTee, Event, Golfer, Pairing, RecurringSchedule, Season
from ..security import audit
from .notify import notify

EDITABLE = ("scheduled", "registration_open", "locked")
DELETABLE = ("scheduled", "registration_open", "locked", "cancelled")


def _registered_ids(event: Event) -> list[int]:
    return [r.golfer_id for r in event.registrations if r.status in ("confirmed", "waitlist")]


def update_event(session: Session, event: Event, actor: Golfer, changes: dict) -> Event:
    if event.status not in EDITABLE:
        raise HTTPException(409, f"A playing date that is '{event.status}' can no longer be changed")
    course_id = changes.get("course_id", event.course_id)
    tee_id = changes.get("tee_id", event.tee_id)
    if (course_id, tee_id) != (event.course_id, event.tee_id):
        tee = session.get(CourseTee, tee_id)
        if tee is None or tee.course_id != course_id:
            raise HTTPException(400, "Tee set does not belong to the course")
        if event.status == "locked":
            # handicaps were calculated for the old tees: reopen so they are recalculated
            event.status = "registration_open"
            for p in session.scalars(select(Pairing).where(Pairing.event_id == event.id)):
                session.delete(p)
    old_start = event.start_at
    for k, v in changes.items():
        setattr(event, k, v)
    if "start_at" in changes and changes["start_at"] != old_start:
        delta = changes["start_at"] - old_start
        for p in session.scalars(select(Pairing).where(Pairing.event_id == event.id)):
            if p.tee_time:
                p.tee_time = p.tee_time + delta
        notify(session, event.organization_id, _registered_ids(event), f"Schedule change: {event.name}",
               f"{event.name} has moved to {event.start_at:%A %B %d, %Y at %I:%M %p}.")
    audit(session, event.organization_id, actor, "update", "event", event.id,
          {k: str(v) for k, v in changes.items()})
    return event


def delete_event(session: Session, event: Event, actor: Golfer) -> None:
    if event.status not in DELETABLE:
        raise HTTPException(409, f"A playing date that is '{event.status}' has scores or results and cannot be deleted")
    notify(session, event.organization_id, _registered_ids(event), f"Cancelled: {event.name}",
           f"{event.name} on {event.start_at:%A %B %d, %Y} has been removed from the schedule.")
    audit(session, event.organization_id, actor, "delete", "event", event.id,
          {"name": event.name, "start_at": event.start_at.isoformat()})
    for p in session.scalars(select(Pairing).where(Pairing.event_id == event.id)):
        session.delete(p)
    session.delete(event)


def future_events(session: Session, sched: RecurringSchedule) -> list[Event]:
    return list(session.scalars(select(Event).where(
        Event.schedule_id == sched.id, Event.status.in_(("scheduled", "registration_open")),
        Event.start_at >= datetime.now()).order_by(Event.start_at)))


def update_schedule(session: Session, sched: RecurringSchedule, actor: Golfer, changes: dict) -> dict:
    """Change a recurring schedule; every future, unstarted date follows the change.

    Dates stay in their own week. A date the new weekday pushes outside the season is deleted, but only after
    confirmation; one that would land in the past stays where it is.
    """
    confirmed = changes.pop("remove_outside_season", False)
    if "course_id" in changes or "tee_id" in changes:
        tee = session.get(CourseTee, changes.get("tee_id", sched.tee_id))
        if tee is None or tee.course_id != changes.get("course_id", sched.course_id):
            raise HTTPException(400, "Tee set does not belong to the course")
    day_shift = (changes["weekday"] - sched.weekday) if "weekday" in changes else 0
    hh, mm = map(int, changes.get("start_time", sched.start_time).split(":"))
    season = session.get(Season, sched.season_id) if sched.season_id else None
    moves = [(ev, (ev.start_at + timedelta(days=day_shift)).replace(hour=hh, minute=mm)) for ev in future_events(session, sched)]
    outside = [ev for ev, start in moves if day_shift and season and not season.start_date <= start.date() <= season.end_date]
    if outside and not confirmed:
        dates = ", ".join(f"{ev.start_at:%b} {ev.start_at.day}" for ev in outside)
        raise HTTPException(409, {"confirm": "remove_outside_season", "message":
                                  f"The new day falls outside the season ({season.start_date:%b} {season.start_date.day} to "
                                  f"{season.end_date:%b} {season.end_date.day}, {season.end_date.year}) for the week of: {dates}."})
    for k, v in changes.items():
        setattr(sched, k, v)
    for ev in outside:
        delete_event(session, ev, actor)
    updated = kept = 0
    for ev, new_start in moves:
        if ev in outside:
            continue
        if new_start < datetime.now():
            kept += 1
            continue
        ev_changes = {"start_at": new_start}
        if "course_id" in changes or "tee_id" in changes:
            ev_changes.update(course_id=sched.course_id, tee_id=sched.tee_id)
        if "name" in changes:
            ev_changes["name"] = f"{sched.name} — {new_start:%b %d}"
        update_event(session, ev, actor, ev_changes)
        updated += 1
    audit(session, sched.organization_id, actor, "update", "recurring_schedule", sched.id,
          {k: str(v) for k, v in changes.items()})
    return {"schedule_id": sched.id, "dates_updated": updated, "dates_removed": len(outside), "dates_kept": kept}


def delete_schedule(session: Session, sched: RecurringSchedule, actor: Golfer, delete_future_dates: bool) -> dict:
    deleted = 0
    if delete_future_dates:
        for ev in future_events(session, sched):
            delete_event(session, ev, actor)
            deleted += 1
    session.flush()
    for ev in session.scalars(select(Event).where(Event.schedule_id == sched.id)):
        ev.schedule_id = None  # played or kept dates stay on the calendar
    audit(session, sched.organization_id, actor, "delete", "recurring_schedule", sched.id, {"dates_deleted": deleted})
    session.delete(sched)
    return {"dates_deleted": deleted}
