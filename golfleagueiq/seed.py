"""Demo data: one league, one course, 48 golfers and a scheduled Dogfight day.

    python -m golfleagueiq.seed            # create demo data (idempotent)
    python -m golfleagueiq.seed --play     # also lock, pair, start and score the round
"""

from __future__ import annotations

import random
import sys
from datetime import date, datetime, timedelta

from sqlalchemy import select

from .db import SessionLocal, init_db
from .models import CourseHole, CourseTee, GolfCourse, GolfFacility, Golfer, Organization, OrganizationMembership, Season
from .services import league_day, organizations as org_svc

FIRST = ["John", "Bob", "Dave", "Jim", "Mike", "Steve", "Tom", "Bill", "Gary", "Rick", "Paul", "Mark"]
LAST = ["Johnson", "Williams", "Smith", "Miller", "Davis", "Brown", "Wilson", "Moore", "Taylor", "Anderson",
        "Thomas", "Jackson", "White", "Harris", "Martin", "Thompson"]
PARS = [4, 4, 3, 5, 4, 4, 3, 4, 5, 4, 4, 3, 5, 4, 4, 3, 4, 5]
SI = [7, 1, 15, 11, 3, 13, 17, 5, 9, 8, 2, 16, 12, 4, 14, 18, 6, 10]
YARDS = [365, 410, 165, 520, 395, 350, 150, 420, 540, 380, 430, 175, 510, 400, 360, 140, 415, 530]


def seed(play: bool = False) -> None:
    init_db()
    s = SessionLocal()
    rng = random.Random(7)
    admin = s.scalar(select(Golfer).where(Golfer.email == "admin@example.com"))
    if admin:
        print(f"Demo data already present. Sign in as golfer id {admin.id} (admin).")
        return
    admin = Golfer(first_name="League", last_name="Admin", email="admin@example.com", handicap_index=10.2)
    s.add(admin)
    s.flush()
    superadmin = Golfer(first_name="Super", last_name="Administrator", email="super@example.com", is_superadmin=True)
    s.add(superadmin)
    s.flush()
    org = org_svc.create_organization(s, admin, "Saturday Dogfight League", "league", "golf_association")
    s.flush()
    org.rules.divisions = [
        {"name": "A Division", "minimum": None, "maximum": 9.9},
        {"name": "B Division", "minimum": 10.0, "maximum": 15.9},
        {"name": "C Division", "minimum": 16.0, "maximum": 54.0},
    ]
    org.rules.dogfight = {**org.rules.dogfight, "scoring_basis": "gross", "method": "per_hole"}
    org.rules.quota = {"method": "performance", "increase_factor": 0.5, "decrease_factor": 0.5, "max_adjustment": 2}

    fac = GolfFacility(name="Pine Valley Municipal", city="Springfield", address="100 Fairway Dr",
                       phone="555-0142", website="https://example.com")
    course = GolfCourse(facility=fac, name="Championship 18", holes_count=18, effective_date=date(2026, 1, 1))
    course.holes = [CourseHole(number=i + 1, par=PARS[i], stroke_index=SI[i]) for i in range(18)]
    course.tees = [
        CourseTee(name="White", color="white", course_rating=70.1, slope=124, par=72,
                  yardages={str(i + 1): y for i, y in enumerate(YARDS)}),
        CourseTee(name="Gold", color="gold", course_rating=67.8, slope=116, par=72,
                  yardages={str(i + 1): y - 40 for i, y in enumerate(YARDS)}),
    ]
    s.add(course)
    s.flush()
    season = Season(organization_id=org.id, name="2027 Season", start_date=date(2027, 1, 1), end_date=date(2027, 12, 31))
    s.add(season)

    golfers = []
    for i in range(47):
        last = f"{LAST[i % len(LAST)]}{'' if i < 16 else i // 16 + 1}"
        first = FIRST[i % len(FIRST)]
        g = Golfer(first_name=first, last_name=last, email=f"{first}.{last}@example.com".lower(),
                   phone=f"555-01{i:02d}", handicap_index=round(rng.uniform(2, 26), 1))
        s.add(g)
        s.flush()
        s.add(OrganizationMembership(organization_id=org.id, golfer_id=g.id, roles=["golfer"],
                                     # with par = 1 point, a scratch golfer averages ~18 gross points
                                     points_quota=max(2, 19 - round(g.handicap_index * 0.75))))
        golfers.append(g)
    m = s.scalar(select(OrganizationMembership).where(OrganizationMembership.golfer_id == admin.id))
    m.points_quota = 11
    s.flush()

    start = datetime.combine(date.today() + timedelta(days=(5 - date.today().weekday()) % 7), datetime.min.time()).replace(hour=8)
    ev = league_day.create_event(s, org, admin, {
        "name": "Saturday Dogfight", "course_id": course.id, "tee_id": course.tees[0].id, "start_at": start,
        "season_id": season.id,
        "competitions": [{"competition_type": "dogfight", "is_money_game": True, "by_division": True},
                         {"competition_type": "net_stroke", "by_division": False}]})
    s.flush()
    league_day.register(s, ev, [admin.id] + [g.id for g in golfers])
    s.commit()
    if play:
        league_day.lock_event(s, ev, admin)
        league_day.generate_pairings(s, ev, "balanced", seed=1)
        league_day.start_event(s, ev, admin)
        s.flush()
        entries = []
        for reg in ev.registrations:
            hi = reg.handicap_index or 10
            for i in range(18):
                diff = rng.choices([-2, -1, 0, 1, 2, 3], weights=[1, 8 + (20 - hi) / 2, 35, 30 + hi, 12 + hi, 4 + hi / 2])[0]
                entries.append({"golfer_id": reg.golfer_id, "hole": i + 1, "gross": max(1, PARS[i] + diff)})
        league_day.record_scores(s, ev, admin, entries)
        s.commit()
    print(f"Demo league created (organization {org.id}, event {ev.id}).")
    print(f"Sign in as golfer id {admin.id} (League Administrator), {superadmin.id} (Super Administrator), "
          f"or {golfers[0].id} (a player).")


if __name__ == "__main__":
    seed(play="--play" in sys.argv)
