"""Correct a saved course without changing rounds that were already played.

Scorecards read pars, hole handicaps and ratings from the course, so a correction that matters to scoring
must not reach a round that has started. In that case the old version is retired (its rounds keep it) and a
new revision is created; dates that have not started move to the new one. Otherwise the course is edited in place.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CourseHole, CourseSource, CourseTee, Event, GolfCourse, Golfer, Pairing, RecurringSchedule
from ..security import audit, has_capability
from .schedule import EDITABLE

TEE_SCORING = ("course_rating", "slope", "par", "gender")


def update_course(session: Session, course: GolfCourse, actor: Golfer, holes: list[dict], tees: list[dict], name: str) -> dict:
    if course.status != "active":
        raise HTTPException(409, "This is an old version of the course. Edit the current one.")
    events = list(session.scalars(select(Event).where(Event.course_id == course.id)))
    schedules = list(session.scalars(select(RecurringSchedule).where(RecurringSchedule.course_id == course.id)))
    for org_id in {x.organization_id for x in [*events, *schedules]}:
        if not has_capability(session, actor, org_id, "manage_events"):
            raise HTTPException(403, "Another league also plays this course, so only the Super Administrator can change it")
    if len(holes) != len(course.holes):
        raise HTTPException(400, "The number of holes cannot change. Add it as a separate course instead.")
    old_tees = {t.id: t for t in course.tees}
    kept = [t["id"] for t in tees if t.get("id")]
    if set(kept) - set(old_tees) or len(set(kept)) < len(kept):
        raise HTTPException(400, "A tee does not belong to this course")

    upcoming = [e for e in events if e.status in EDITABLE]
    removed = set(old_tees) - set(kept)
    for x in [*upcoming, *schedules]:
        if x.tee_id in removed:
            raise HTTPException(409, f"The {old_tees[x.tee_id].name} tees are used by {x.name}. Choose other tees there first.")
    holes_changed = {h.number: (h.par, h.stroke_index) for h in course.holes} != \
        {h["number"]: (h["par"], h["stroke_index"]) for h in holes}
    changed_tees = {t["id"] for t in tees if t.get("id") and any(t[k] != getattr(old_tees[t["id"]], k) for k in TEE_SCORING)}
    started = len(upcoming) < len(events)
    reopen = [e for e in upcoming if holes_changed or e.tee_id in changed_tees
              or any(r.tee_id in changed_tees for r in e.registrations)]
    # a golfer whose chosen tees are removed goes back to their roster tees, or the date's tees
    for e in upcoming:
        for r in e.registrations:
            if r.tee_id in removed:
                r.tee_id = None

    if started and (holes_changed or changed_tees or removed):
        new = GolfCourse(facility_id=course.facility_id, name=name, holes_count=len(holes), revision=course.revision + 1,
                         effective_date=course.effective_date)
        new.holes = [CourseHole(**h) for h in holes]
        pairs = [(t.get("id"), CourseTee(**{k: v for k, v in t.items() if k != "id"})) for t in tees]
        new.tees = [t for _, t in pairs]
        session.add(new)
        course.status = "retired"
        session.flush()
        tee_for = {old: t for old, t in pairs if old}
        for x in [*upcoming, *schedules]:
            tee = tee_for[x.tee_id]
            x.course_id, x.tee_id = new.id, tee.id
            if isinstance(x, Event):
                x.course, x.tee = new, tee
                for r in x.registrations:  # golfers' chosen tees move to the new version of the course
                    if r.tee_id in tee_for:
                        r.tee_id = tee_for[r.tee_id].id
        source = session.get(CourseSource, course.id)
        if source:
            values = {"source": source.source, "source_id": source.source_id, "attribution": source.attribution}
            session.delete(source)
            session.flush()
            session.add(CourseSource(course_id=new.id, **values))
    else:
        new = course
        new.name = name
        by_number = {h.number: h for h in course.holes}
        for h in holes:
            by_number[h["number"]].par, by_number[h["number"]].stroke_index = h["par"], h["stroke_index"]
        for t in tees:
            values = {k: v for k, v in t.items() if k != "id"}
            if t.get("id"):
                for k, v in values.items():
                    setattr(old_tees[t["id"]], k, v)
            else:
                course.tees.append(CourseTee(**values))
        for tee_id in removed:
            course.tees.remove(old_tees[tee_id])

    reopened = 0
    for e in reopen:  # handicaps were worked out from the old numbers: lock again to recalculate
        if e.status == "locked":
            e.status = "registration_open"
            reopened += 1
            for p in session.scalars(select(Pairing).where(Pairing.event_id == e.id)):
                session.delete(p)
    audit(session, None, actor, "update", "golf_course", new.id,
          {"name": name, "revision": new.revision, "replaces": course.id if new is not course else None})
    session.flush()
    return {"course": new, "new_revision": new is not course, "dates_reopened": reopened}
