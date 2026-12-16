"""Golf course master database (architecture section 4)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Country, CourseHole, CourseRequest, CourseTee, GolfCourse, GolfFacility, Golfer, Region
from ..security import current_user

router = APIRouter(prefix="/api/courses", tags=["courses"])


class HoleIn(BaseModel):
    number: int = Field(ge=1, le=18)
    par: int = Field(ge=3, le=6)
    stroke_index: int = Field(ge=1, le=18)


class TeeIn(BaseModel):
    name: str
    color: str | None = None
    gender: str = "M"
    course_rating: float = Field(ge=20, le=85)
    slope: int = Field(ge=55, le=155)
    par: int
    yardages: dict[str, int] = {}


class CourseIn(BaseModel):
    facility_name: str
    country_code: str = "US"
    region_code: str | None = None  # state
    region_name: str | None = None
    city: str | None = None
    address: str | None = None
    phone: str | None = None
    website: str | None = None
    course_name: str
    effective_date: date | None = None
    holes: list[HoleIn]
    tees: list[TeeIn]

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
    return {"id": c.id, "name": c.name, "facility": f.name, "city": f.city, "address": f.address,
            "phone": f.phone, "website": f.website, "holes_count": c.holes_count, "revision": c.revision,
            "effective_date": c.effective_date,
            "holes": [{"number": h.number, "par": h.par, "stroke_index": h.stroke_index} for h in c.holes],
            "tees": [{"id": t.id, "name": t.name, "color": t.color, "gender": t.gender,
                      "course_rating": t.course_rating, "slope": t.slope, "par": t.par, "yardages": t.yardages}
                     for t in c.tees]}


@router.post("")
def create_course(body: CourseIn, user: Golfer = Depends(current_user), session: Session = Depends(get_session)):
    """Add a course (administrators; licensed third-party data loads use the same structure)."""
    from ..models import ADMIN_ROLES, OrganizationMembership
    is_admin = user.is_superadmin or any(set(m.roles or []) & ADMIN_ROLES for m in session.scalars(
        select(OrganizationMembership).where(OrganizationMembership.golfer_id == user.id)))
    if not is_admin:
        raise HTTPException(403, "Only league administrators can add courses")
    country = session.scalar(select(Country).where(Country.code == body.country_code))
    if country is None:
        country = Country(code=body.country_code, name=body.country_code)
        session.add(country)
        session.flush()
    region = None
    if body.region_code:
        region = session.scalar(select(Region).where(Region.country_id == country.id, Region.code == body.region_code))
        if region is None:
            region = Region(country_id=country.id, code=body.region_code, name=body.region_name or body.region_code)
            session.add(region)
            session.flush()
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
    course.tees = [CourseTee(**t.model_dump()) for t in body.tees]
    session.add(course)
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


@router.get("/{course_id}")
def get_course(course_id: int, session: Session = Depends(get_session), user: Golfer = Depends(current_user)):
    c = session.get(GolfCourse, course_id)
    if c is None:
        raise HTTPException(404, "Course not found")
    return _course_dict(c)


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
