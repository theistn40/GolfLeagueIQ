"""Master database architecture (architecture section 18).

Money is stored as integer cents. Every organization-owned row carries
``organization_id`` so PostgreSQL Row Level Security (see supabase/rls_policies.sql)
and the API layer can isolate league data. Competition settings are copied onto each
event when it is created (``config`` snapshots) and day-of-play handicaps, quotas and
divisions are frozen on the registration, so later rule changes never alter history.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------------- golfers ----------------

class Golfer(TimestampMixin, Base):
    """Universal golfer profile: one permanent account across all leagues and groups."""

    __tablename__ = "golfers"
    id: Mapped[int] = mapped_column(primary_key=True)
    auth_user_id: Mapped[str | None] = mapped_column(String(64), unique=True)  # Supabase auth uid
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str | None] = mapped_column(String(200), unique=True)
    phone: Mapped[str | None] = mapped_column(String(40))
    birth_date: Mapped[date | None] = mapped_column(Date)
    handicap_index: Mapped[float | None] = mapped_column(Float)  # official GHIN index (plus = negative)
    handicap_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_guest: Mapped[bool] = mapped_column(Boolean, default=False)
    is_superadmin: Mapped[bool] = mapped_column(Boolean, default=False)

    ghin: Mapped["GolferGhinAccount | None"] = relationship(
        back_populates="golfer", uselist=False, cascade="all, delete-orphan")
    memberships: Mapped[list["OrganizationMembership"]] = relationship(back_populates="golfer")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class GolferGhinAccount(Base):
    __tablename__ = "golfer_ghin_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    golfer_id: Mapped[int] = mapped_column(ForeignKey("golfers.id", ondelete="CASCADE"), unique=True)
    ghin_number: Mapped[str] = mapped_column(String(20), unique=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    golfer: Mapped[Golfer] = relationship(back_populates="ghin")


# ---------------- organizations ----------------

class Organization(TimestampMixin, Base):
    __tablename__ = "organizations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(20), default="league")  # league | group | association
    timezone: Mapped[str] = mapped_column(String(64), default="America/New_York")
    plays_for_money: Mapped[bool] = mapped_column(Boolean, default=True)
    plan: Mapped[str] = mapped_column(String(40), default="golf_association")
    memberships: Mapped[list["OrganizationMembership"]] = relationship(back_populates="organization")
    rules: Mapped["OrganizationRules | None"] = relationship(uselist=False, back_populates="organization")


ROLES = (
    "league_admin", "tournament_admin", "handicap_admin", "treasurer",
    "scorekeeper", "golfer", "guest", "spectator",
)
ADMIN_ROLES = {"league_admin", "tournament_admin", "handicap_admin", "treasurer"}


class OrganizationMembership(TimestampMixin, Base):
    """A golfer's membership in one league: league handicap, quota and division are per league."""

    __tablename__ = "organization_memberships"
    __table_args__ = (UniqueConstraint("organization_id", "golfer_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    golfer_id: Mapped[int] = mapped_column(ForeignKey("golfers.id", ondelete="CASCADE"), index=True)
    roles: Mapped[list] = mapped_column(JSON, default=lambda: ["golfer"])  # organization_roles
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | inactive | guest
    member_category: Mapped[str | None] = mapped_column(String(40))
    league_handicap: Mapped[float | None] = mapped_column(Float)
    points_quota: Mapped[int | None] = mapped_column(Integer)
    division: Mapped[str | None] = mapped_column(String(60))
    # the tees this golfer usually plays, by name ("White"), so it fits whichever course a date uses
    tee_name: Mapped[str | None] = mapped_column(String(40))
    organization: Mapped[Organization] = relationship(back_populates="memberships")
    golfer: Mapped[Golfer] = relationship(back_populates="memberships")


class OrganizationRules(TimestampMixin, Base):
    """League-specific defaults. Versioned: each save increments version; events snapshot it."""

    __tablename__ = "organization_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), unique=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    handicap_allowance_pct: Mapped[float] = mapped_column(Float, default=100.0)
    dogfight: Mapped[dict] = mapped_column(JSON, default=dict)        # DogfightConfig
    quota: Mapped[dict] = mapped_column(JSON, default=dict)           # QuotaConfig
    skins: Mapped[dict] = mapped_column(JSON, default=dict)           # SkinsConfig
    game_payout: Mapped[dict] = mapped_column(JSON, default=dict)     # PayoutRule
    divisions: Mapped[list] = mapped_column(JSON, default=list)       # [{name, minimum, maximum}]
    division_basis: Mapped[str] = mapped_column(String(20), default="handicap")  # handicap|quota|manual
    game_fee_cents: Mapped[int] = mapped_column(Integer, default=1000)
    skins_fee_cents: Mapped[int] = mapped_column(Integer, default=500)
    game_payout_basis: Mapped[str] = mapped_column(String(20), default="division")  # division | field
    organization: Mapped[Organization] = relationship(back_populates="rules")


# ---------------- course database ----------------

class Country(Base):
    __tablename__ = "countries"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(2), unique=True)
    name: Mapped[str] = mapped_column(String(80))


class Region(Base):
    __tablename__ = "regions"
    __table_args__ = (UniqueConstraint("country_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    country_id: Mapped[int] = mapped_column(ForeignKey("countries.id"))
    code: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(80))


class GolfFacility(Base):
    __tablename__ = "golf_facilities"
    id: Mapped[int] = mapped_column(primary_key=True)
    region_id: Mapped[int | None] = mapped_column(ForeignKey("regions.id"))
    name: Mapped[str] = mapped_column(String(160))
    city: Mapped[str | None] = mapped_column(String(80))
    address: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(40))
    website: Mapped[str | None] = mapped_column(String(200))
    courses: Mapped[list["GolfCourse"]] = relationship(back_populates="facility")
    region: Mapped[Region | None] = relationship()


class GolfCourse(Base):
    __tablename__ = "golf_courses"
    id: Mapped[int] = mapped_column(primary_key=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("golf_facilities.id"))
    name: Mapped[str] = mapped_column(String(120))
    holes_count: Mapped[int] = mapped_column(Integer, default=18)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    effective_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | requested | retired
    facility: Mapped[GolfFacility] = relationship(back_populates="courses")
    tees: Mapped[list["CourseTee"]] = relationship(back_populates="course", cascade="all, delete-orphan")
    holes: Mapped[list["CourseHole"]] = relationship(
        back_populates="course", cascade="all, delete-orphan", order_by="CourseHole.number")


class CourseTee(Base):
    __tablename__ = "course_tees"
    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("golf_courses.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(40))
    color: Mapped[str | None] = mapped_column(String(20))
    gender: Mapped[str] = mapped_column(String(1), default="M")
    course_rating: Mapped[float] = mapped_column(Float)
    slope: Mapped[int] = mapped_column(Integer)
    par: Mapped[int] = mapped_column(Integer)
    yardages: Mapped[dict] = mapped_column(JSON, default=dict)  # {"1": 365, ...}
    course: Mapped[GolfCourse] = relationship(back_populates="tees")


class CourseHole(Base):
    __tablename__ = "course_holes"
    __table_args__ = (UniqueConstraint("course_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("golf_courses.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    par: Mapped[int] = mapped_column(Integer)
    stroke_index: Mapped[int] = mapped_column(Integer)
    course: Mapped[GolfCourse] = relationship(back_populates="holes")


class CourseRequest(TimestampMixin, Base):
    """Administrators can request missing courses and submit corrections."""

    __tablename__ = "course_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id"))
    course_id: Mapped[int | None] = mapped_column(ForeignKey("golf_courses.id"))
    kind: Mapped[str] = mapped_column(String(20))  # missing | correction
    details: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")


class CourseDirectoryEntry(Base):
    """Searchable list of US courses loaded from the OpenGolfAPI GitHub release (reference data, ODbL 1.0)."""

    __tablename__ = "course_directory"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    city: Mapped[str | None] = mapped_column(String(80))
    state: Mapped[str | None] = mapped_column(String(10), index=True)
    kind: Mapped[str | None] = mapped_column(String(40))
    holes_count: Mapped[int | None] = mapped_column(Integer)
    par: Mapped[int | None] = mapped_column(Integer)
    address: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(40))
    website: Mapped[str | None] = mapped_column(String(200))
    scorecard: Mapped[list] = mapped_column(JSON, default=list)  # [{"hole", "par", "handicap_index"}]
    release: Mapped[str] = mapped_column(String(40))
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CourseSource(Base):
    """Where a course came from, so it is credited and is not added twice."""

    __tablename__ = "course_sources"
    __table_args__ = (UniqueConstraint("source", "source_id"),)
    course_id: Mapped[int] = mapped_column(ForeignKey("golf_courses.id", ondelete="CASCADE"), primary_key=True)
    source: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[str] = mapped_column(String(64))
    attribution: Mapped[str] = mapped_column(String(200))


# ---------------- scheduling ----------------

class Season(Base):
    __tablename__ = "seasons"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    standings_config: Mapped[dict] = mapped_column(JSON, default=dict)  # minimum_rounds, dropped_rounds


class RecurringSchedule(Base):
    __tablename__ = "recurring_schedules"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    season_id: Mapped[int | None] = mapped_column(ForeignKey("seasons.id"))
    name: Mapped[str] = mapped_column(String(120))
    weekday: Mapped[int] = mapped_column(Integer)  # 0 = Monday
    start_time: Mapped[str] = mapped_column(String(5))  # "08:00"
    course_id: Mapped[int | None] = mapped_column(ForeignKey("golf_courses.id"))
    tee_id: Mapped[int | None] = mapped_column(ForeignKey("course_tees.id"))


EVENT_STATUSES = ("scheduled", "registration_open", "locked", "live", "calculated", "approved", "closed", "cancelled")


class Event(TimestampMixin, Base):
    """An individual playing date (League Day)."""

    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    season_id: Mapped[int | None] = mapped_column(ForeignKey("seasons.id"))
    schedule_id: Mapped[int | None] = mapped_column(ForeignKey("recurring_schedules.id"))
    name: Mapped[str] = mapped_column(String(160))
    course_id: Mapped[int] = mapped_column(ForeignKey("golf_courses.id"))
    tee_id: Mapped[int] = mapped_column(ForeignKey("course_tees.id"))
    start_at: Mapped[datetime] = mapped_column(DateTime)  # local time at the course
    registration_deadline: Mapped[datetime | None] = mapped_column(DateTime)
    start_type: Mapped[str] = mapped_column(String(20), default="tee_times")  # tee_times | shotgun
    # shotgun holes chosen when the date was scheduled: the first group starts on the first hole listed, and so on
    start_holes: Mapped[list | None] = mapped_column(JSON)
    tee_interval_minutes: Mapped[int] = mapped_column(Integer, default=10)
    status: Mapped[str] = mapped_column(String(20), default="registration_open")
    rules_version: Mapped[int] = mapped_column(Integer, default=1)
    # day-of-play snapshot of all money / competition settings (overrides season defaults)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    max_players: Mapped[int | None] = mapped_column(Integer)
    course: Mapped[GolfCourse] = relationship()
    tee: Mapped[CourseTee] = relationship()
    registrations: Mapped[list["EventRegistration"]] = relationship(back_populates="event", cascade="all, delete-orphan")
    competitions: Mapped[list["EventCompetition"]] = relationship(back_populates="event", cascade="all, delete-orphan")


class EventRegistration(TimestampMixin, Base):
    __tablename__ = "event_registrations"
    __table_args__ = (UniqueConstraint("event_id", "golfer_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    golfer_id: Mapped[int] = mapped_column(ForeignKey("golfers.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="confirmed")  # confirmed|waitlist|cancelled|withdrawn|no_show
    in_game: Mapped[bool] = mapped_column(Boolean, default=True)
    in_skins: Mapped[bool] = mapped_column(Boolean, default=True)
    # values frozen for the day of play
    handicap_index: Mapped[float | None] = mapped_column(Float)
    course_handicap: Mapped[int | None] = mapped_column(Integer)
    playing_handicap: Mapped[int | None] = mapped_column(Integer)
    quota: Mapped[int | None] = mapped_column(Integer)
    division: Mapped[str | None] = mapped_column(String(60))
    team: Mapped[str | None] = mapped_column(String(40))
    # tees chosen for this date; empty = the golfer's roster tees, or else the date's tees
    tee_id: Mapped[int | None] = mapped_column(ForeignKey("course_tees.id", ondelete="SET NULL"))
    # players who asked to play together share this key (up to 4 a group); pairings keep them together
    play_with: Mapped[str | None] = mapped_column(String(40))
    event: Mapped[Event] = relationship(back_populates="registrations")
    golfer: Mapped[Golfer] = relationship()


class Pairing(Base):
    """A playing group, with its tee time or shotgun starting hole (pairings + tee_times)."""

    __tablename__ = "pairings"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    group_number: Mapped[int] = mapped_column(Integer)
    tee_time: Mapped[datetime | None] = mapped_column(DateTime)
    starting_hole: Mapped[int] = mapped_column(Integer, default=1)
    starting_label: Mapped[str] = mapped_column(String(8), default="1")
    golfer_ids: Mapped[list] = mapped_column(JSON, default=list)
    scorekeeper_id: Mapped[int | None] = mapped_column(ForeignKey("golfers.id"))


class ScoringLink(Base):
    """Private phone-scoring link for one playing group. Ends with the pairing it belongs to."""

    __tablename__ = "scoring_links"
    pairing_id: Mapped[int] = mapped_column(ForeignKey("pairings.id", ondelete="CASCADE"), primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SubstituteRequest(TimestampMixin, Base):
    """A signed-up player who cannot play asks for a substitute; a member or substitute takes the spot."""

    __tablename__ = "substitute_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    golfer_id: Mapped[int] = mapped_column(ForeignKey("golfers.id", ondelete="CASCADE"))
    note: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | filled | cancelled
    filled_by: Mapped[int | None] = mapped_column(ForeignKey("golfers.id", ondelete="SET NULL"))
    event: Mapped[Event] = relationship()


class LeagueMessage(TimestampMixin, Base):
    """A post on the league's message board."""

    __tablename__ = "league_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    golfer_id: Mapped[int | None] = mapped_column(ForeignKey("golfers.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text)


class LeaguePhoto(TimestampMixin, Base):
    """A photo shared with the league, stored re-saved as JPEG without location data."""

    __tablename__ = "league_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    golfer_id: Mapped[int | None] = mapped_column(ForeignKey("golfers.id", ondelete="SET NULL"))
    caption: Mapped[str | None] = mapped_column(String(200))
    image: Mapped[bytes] = mapped_column(LargeBinary)
    thumb: Mapped[bytes] = mapped_column(LargeBinary)


# ---------------- handicaps & quotas ----------------

class HandicapHistory(Base):
    __tablename__ = "handicap_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    golfer_id: Mapped[int] = mapped_column(ForeignKey("golfers.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id"))  # None = official index
    kind: Mapped[str] = mapped_column(String(20), default="index")  # index | league
    value: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | import | ghin
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class QuotaHistory(Base):
    __tablename__ = "quota_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    golfer_id: Mapped[int] = mapped_column(ForeignKey("golfers.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id"))
    old_quota: Mapped[int | None] = mapped_column(Integer)
    new_quota: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(40))
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------- competitions & scoring ----------------

class EventCompetition(Base):
    """A game played on an event, with its configuration snapshot (versioned rules)."""

    __tablename__ = "event_competitions"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    competition_type: Mapped[str] = mapped_column(String(30))  # registry code
    by_division: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    is_money_game: Mapped[bool] = mapped_column(Boolean, default=True)
    event: Mapped[Event] = relationship(back_populates="competitions")


class Round(TimestampMixin, Base):
    __tablename__ = "rounds"
    __table_args__ = (UniqueConstraint("event_id", "golfer_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    golfer_id: Mapped[int] = mapped_column(ForeignKey("golfers.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="in_progress")  # in_progress|complete|verified
    ghin_posted: Mapped[bool] = mapped_column(Boolean, default=False)
    scores: Mapped[list["HoleScore"]] = relationship(back_populates="round", cascade="all, delete-orphan")


class HoleScore(Base):
    """The single source of verified hole scores. Unique per (round, hole) so offline
    re-sync is idempotent: replays update the same row instead of duplicating."""

    __tablename__ = "hole_scores"
    __table_args__ = (UniqueConstraint("round_id", "hole_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("rounds.id", ondelete="CASCADE"), index=True)
    hole_number: Mapped[int] = mapped_column(Integer)
    gross: Mapped[int] = mapped_column(Integer)
    putts: Mapped[int | None] = mapped_column(Integer)
    fairway_hit: Mapped[bool | None] = mapped_column(Boolean)
    green_in_regulation: Mapped[bool | None] = mapped_column(Boolean)
    entered_by: Mapped[int | None] = mapped_column(ForeignKey("golfers.id"))
    client_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    client_mutation_id: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    round: Mapped[Round] = relationship(back_populates="scores")


class CompetitionResult(Base):
    __tablename__ = "competition_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    event_competition_id: Mapped[int] = mapped_column(ForeignKey("event_competitions.id", ondelete="CASCADE"))
    golfer_id: Mapped[int | None] = mapped_column(ForeignKey("golfers.id"))
    team: Mapped[str | None] = mapped_column(String(40))
    division: Mapped[str | None] = mapped_column(String(60))
    position: Mapped[int] = mapped_column(Integer)
    tied: Mapped[bool] = mapped_column(Boolean, default=False)
    score: Mapped[float] = mapped_column(Float)
    display: Mapped[str] = mapped_column(String(20))
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class SkinsResultRow(Base):
    __tablename__ = "skins_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    field: Mapped[str] = mapped_column(String(60), default="all")
    hole_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    winner_id: Mapped[int | None] = mapped_column(ForeignKey("golfers.id"))
    winning_score: Mapped[int | None] = mapped_column(Integer)
    units: Mapped[int] = mapped_column(Integer, default=0)
    qualifying_counts: Mapped[dict] = mapped_column(JSON, default=dict)


# ---------------- money ----------------

class PrizePool(Base):
    __tablename__ = "prize_pools"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # game | skins
    division: Mapped[str | None] = mapped_column(String(60))
    entrants: Mapped[int] = mapped_column(Integer)
    collected_cents: Mapped[int] = mapped_column(Integer)
    deduction_cents: Mapped[int] = mapped_column(Integer, default=0)
    awarded_cents: Mapped[int] = mapped_column(Integer, default=0)
    unawarded_cents: Mapped[int] = mapped_column(Integer, default=0)
    rule: Mapped[dict] = mapped_column(JSON, default=dict)


class PayoutRecord(Base):
    __tablename__ = "payout_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    prize_pool_id: Mapped[int] = mapped_column(ForeignKey("prize_pools.id", ondelete="CASCADE"))
    golfer_id: Mapped[int] = mapped_column(ForeignKey("golfers.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # game | skins
    position: Mapped[int | None] = mapped_column(Integer)
    amount_cents: Mapped[int] = mapped_column(Integer)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)


class FinancialTransaction(TimestampMixin, Base):
    """Receipts (+) and disbursements (-). Externally settled accounting records only:
    GolfLeagueIQ never holds player funds."""

    __tablename__ = "financial_transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    golfer_id: Mapped[int | None] = mapped_column(ForeignKey("golfers.id"), index=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id"))
    season_id: Mapped[int | None] = mapped_column(ForeignKey("seasons.id"))
    category: Mapped[str] = mapped_column(String(30))
    # dues|game_entry|skins_entry|greens_fee|cart_fee|game_payout|skins_payout|expense|sponsorship|refund|carryover|admin_fee
    amount_cents: Mapped[int] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(String(200))
    transaction_date: Mapped[date] = mapped_column(Date, default=date.today)


# ---------------- statistics / standings ----------------

class PlayerStatistic(Base):
    """One closed round's locked figures, aggregated for personal dashboards and standings."""

    __tablename__ = "player_statistics"
    __table_args__ = (UniqueConstraint("event_id", "golfer_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    golfer_id: Mapped[int] = mapped_column(ForeignKey("golfers.id"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    season_id: Mapped[int | None] = mapped_column(ForeignKey("seasons.id"))
    course_id: Mapped[int | None] = mapped_column(ForeignKey("golf_courses.id"))
    played_on: Mapped[date] = mapped_column(Date)
    holes: Mapped[int] = mapped_column(Integer)
    gross_total: Mapped[int] = mapped_column(Integer)
    net_total: Mapped[int | None] = mapped_column(Integer)
    to_par_counts: Mapped[dict] = mapped_column(JSON, default=dict)
    handicap_index: Mapped[float | None] = mapped_column(Float)
    division: Mapped[str | None] = mapped_column(String(60))
    dogfight_points: Mapped[int | None] = mapped_column(Integer)
    quota: Mapped[int | None] = mapped_column(Integer)
    skins_won: Mapped[int] = mapped_column(Integer, default=0)
    game_winnings_cents: Mapped[int] = mapped_column(Integer, default=0)
    skins_winnings_cents: Mapped[int] = mapped_column(Integer, default=0)
    entry_fees_cents: Mapped[int] = mapped_column(Integer, default=0)
    division_win: Mapped[bool] = mapped_column(Boolean, default=False)


# ---------------- SaaS / admin ----------------

class Subscription(TimestampMixin, Base):
    __tablename__ = "subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), unique=True)
    plan: Mapped[str] = mapped_column(String(40))
    billing: Mapped[str] = mapped_column(String(10), default="monthly")
    status: Mapped[str] = mapped_column(String(20), default="trialing")
    stripe_customer_id: Mapped[str | None] = mapped_column(String(64))
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(64))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entitlements: Mapped[dict] = mapped_column(JSON, default=dict)  # overrides of plan limits


class Notification(TimestampMixin, Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    golfer_id: Mapped[int | None] = mapped_column(ForeignKey("golfers.id"))  # None = whole organization
    channel: Mapped[str] = mapped_column(String(10), default="in_app")  # in_app | email | sms
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id"), index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("golfers.id"))
    action: Mapped[str] = mapped_column(String(60))
    entity: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
