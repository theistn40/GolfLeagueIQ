"""Golf course master database (architecture section 4)."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import (
    ADMIN_ROLES, Country, CourseHole, CourseRequest, CourseSource, CourseTee, GolfCourse, GolfFacility, Golfer,
    OrganizationMembership, Region,
)
from ..security import audit, current_user
from ..services import course_directory, course_edit

router = APIRouter(prefix="/api/courses", tags=["courses"])


def course_admin(user: Golfer = Depends(current_user), session: Session = Depends(get_session)) -> Golfer:
    """Administrators of any league may add courses; the course list is shared by all leagues."""
    if not user.is_superadmin and not any(set(m.roles or []) & ADMIN_ROLES for m in session.scalars(
            select(OrganizationMembership).where(OrganizationMembership.golfer_id == user.id,
                                                 OrganizationMembership.status != "inactive"))):
        raise HTTPException(403, "Only league administrators can add courses")
    return user


class HoleIn(BaseModel):
    number: int = Field(ge=1, le=18)
    par: int = Field(ge=3, le=6)
    stroke_index: int = Field(ge=1, le=18)


class TeeIn(BaseModel):
    id: int | None = None  # an existing tee, when editing a course
    name: str = Field(min_length=1, max_length=40)
    color: str | None = Field(None, max_length=20)
    gender: str = Field("M", pattern="^[MF]$")
    course_rating: float = Field(ge=20, le=85)
    slope: int = Field(ge=55, le=155)
    par: int = Field(ge=27, le=80)
    yardages: dict[str, int] = {}


class CourseIn(BaseModel):
    facility_name: str = Field(min_length=2, max_length=160)
    country_code: str = "US"
    region_code: str | None = Field(None, max_length=10)  # state
    region_name: str | None = None
    city: str | None = Field(None, max_length=80)
    address: str | None = Field(None, max_length=200)
    phone: str | None = Field(None, max_length=40)
    website: str | None = Field(None, max_length=200)
    course_name: str = Field(min_length=1, max_length=120)
    source_id: UUID | None = None  # set when the course came from the directory
    effective_date: date | None = None
    holes: list[HoleIn]
    tees: list[TeeIn] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self):
        n = len(self.holes)
        if n not in (9, 18):
            raise ValueError("A course layout must have 9 or 18 holes")
        if sorted(h.number for h in self.holes) != list(range(1, n + 1)):
            raise ValueError("Hole numbers must be 1..N")
        if n == 18 and sorted(h.stroke_index for h in self.holes) != list(range(1, 19)):
            raise ValueError("Stroke indexes must be 1..18, each used once")
        if len({h.stroke_index for h in self.holes}) != n:
            raise ValueError("Stroke indexes must be unique")
        return self


def _course_dict(c: GolfCourse) -> dict:
    f = c.facility
    return {"id": c.id, "name": c.name, "facility": f.name, "city": f.city, "region_code": f.region.code if f.region else None, "address": f.address,
            "phone": f.phone, "website": f.website, "holes_count": c.holes_count, "revision": c.revision,
            "effective_date": c.effective_date,
            "holes": [{"number": h.number, "par": h.par, "stroke_index": h.stroke_index} for h in c.holes],
            "tees": [{"id": t.id, "name": t.name, "color": t.color, "gender": t.gender,
                      "course_rating": t.course_rating, "slope": t.slope, "par": t.par, "yardages": t.yardages}
                     for t in c.tees]}


def _region(session: Session, body: CourseIn) -> Region | None:
    country = session.scalar(select(Country).where(Country.code == body.country_code))
    if country is None:
        country = Country(code=body.country_code, name=body.country_code)
        session.add(country)
        session.flush()
    if not body.region_code:
        return None
    region = session.scalar(select(Region).where(Region.country_id == country.id, Region.code == body.region_code))
    if region is None:
        region = Region(country_id=country.id, code=body.region_code, name=body.region_name or body.region_code)
        session.add(region)
        session.flush()
    return region


@router.post("")
def create_course(body: CourseIn, user: Golfer = Depends(course_admin), session: Session = Depends(get_session)):
    """Add a course (administrators; licensed third-party data loads use the same structure)."""
    source_id = str(body.source_id) if body.source_id else None
    if source_id and session.scalar(select(CourseSource).where(
            CourseSource.source == course_directory.SOURCE, CourseSource.source_id == source_id)):
        raise HTTPException(409, "That course has already been added")
    region = _region(session, body)
    facility = session.scalar(select(GolfFacility).where(GolfFacility.name == body.facility_name,
                                                         GolfFacility.city == body.city))
    if facility is None:
        facility = GolfFacility(region_id=region.id if region else None, name=body.facility_name, city=body.city,
                                address=body.address, phone=body.phone, website=body.website)
        session.add(facility)
        session.flush()
    course = GolfCourse(facility_id=facility.id, name=body.course_name, holes_count=len(body.holes),
                        effective_date=body.effective_date)
    course.holes = [CourseHole(**h.model_dump()) for h in body.holes]
    course.tees = [CourseTee(**t.model_dump(exclude={"id"})) for t in body.tees]
    session.add(course)
    session.flush()
    if source_id:
        session.add(CourseSource(course_id=course.id, source=course_directory.SOURCE, source_id=source_id,
                                 attribution=course_directory.ATTRIBUTION))
    audit(session, None, user, "create", "golf_course", course.id, {"name": body.facility_name, "source_id": source_id})
    session.commit()
    return _course_dict(course)


@router.get("")
def search_courses(q: str | None = None, state: str | None = None, session: Session = Depends(get_session),
                   user: Golfer = Depends(current_user)):
    stmt = select(GolfCourse).join(GolfFacility).where(GolfCourse.status == "active")
    if q:
        like = f"%{q.lower()}%"
        from sqlalchemy import func, or_
        stmt = stmt.where(or_(func.lower(GolfFacility.name).like(like), func.lower(GolfCourse.name).like(like),
                              func.lower(GolfFacility.city).like(like)))
    if state:
        stmt = stmt.join(Region, GolfFacility.region_id == Region.id).where(Region.code == state)
    return [_course_dict(c) for c in session.scalars(stmt.limit(100))]


@router.get("/directory")
def search_directory(q: str = Query("", max_length=100), state: str | None = Query(None, max_length=10), online: bool = False,
                     limit: int = Query(25, ge=1, le=50), offset: int = Query(0, ge=0),
                     user: Golfer = Depends(course_admin), session: Session = Depends(get_session)):
    """Find a course to add: the loaded OpenGolfAPI release, or the live service with ?online=true."""
    info = course_directory.status(session)
    if not q.strip() and not state:
        return {**info, "total": 0, "results": []}
    if online and not q.strip():
        raise HTTPException(400, "Enter a course name to search online")
    found = (course_directory.search_live if online else course_directory.search)(session, q, state, limit, offset)
    return {**info, "total": found["total"], "results": found["courses"]}


@router.get("/directory/{source_id}")
def directory_course(source_id: UUID, user: Golfer = Depends(course_admin), session: Session = Depends(get_session)):
    """One course with tees, ratings and slopes, ready to review and save with POST /api/courses."""
    return course_directory.draft(session, str(source_id))


@router.post("/directory/load")
def load_directory(user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Download the newest OpenGolfAPI GitHub release into the course directory (Super Administrator)."""
    if not user.is_superadmin:
        raise HTTPException(403, "GolfLeagueIQ Super Administrator only")
    try:
        data, release = course_directory.fetch_release()
        n = course_directory.load_directory(session, data, release)
    except (OSError, ValueError, KeyError) as e:
        session.rollback()
        raise HTTPException(502, f"The course database could not be loaded: {e}") from e
    audit(session, None, user, "load", "course_directory", None, {"release": release, "courses": n})
    session.commit()
    return course_directory.status(session)


@router.get("/{course_id}")
def get_course(course_id: int, session: Session = Depends(get_session), user: Golfer = Depends(current_user)):
    c = session.get(GolfCourse, course_id)
    if c is None:
        raise HTTPException(404, "Course not found")
    return _course_dict(c)


@router.put("/{course_id}")
def edit_course(course_id: int, body: CourseIn, user: Golfer = Depends(course_admin), session: Session = Depends(get_session)):
    """Correct a saved course. Rounds already started keep the numbers they were played with."""
    c = session.get(GolfCourse, course_id)
    if c is None:
        raise HTTPException(404, "Course not found")
    out = course_edit.update_course(session, c, user, [h.model_dump() for h in body.holes],
                                    [t.model_dump() for t in body.tees], body.course_name)
    region = _region(session, body)
    c.facility.name, c.facility.city, c.facility.region_id = body.facility_name, body.city, region.id if region else None
    session.commit()
    session.refresh(c.facility)
    return {**_course_dict(out["course"]), "new_revision": out["new_revision"], "dates_reopened": out["dates_reopened"]}


class CourseRequestIn(BaseModel):
    kind: str = Field(pattern="^(missing|correction)$")
    details: str = Field(min_length=5)
    course_id: int | None = None
    organization_id: int | None = None


@router.post("/requests")
def request_course(body: CourseRequestIn, session: Session = Depends(get_session), user: Golfer = Depends(current_user)):
    r = CourseRequest(**body.model_dump())
    session.add(r)
    session.commit()
    return {"id": r.id, "status": r.status}
