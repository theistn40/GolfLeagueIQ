"""Statistics, standings, finances, calendar and report tables."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..engine.calendar import CalendarEntry, find_conflicts
from ..engine.statistics import RoundRecord, golfer_stats, season_standings
from ..models import (
    Event, EventRegistration, FinancialTransaction, Golfer, Organization, OrganizationMembership,
    PlayerStatistic, Season,
)


def _records(stats: list[PlayerStatistic], names: dict[int, str]) -> list[RoundRecord]:
    return [RoundRecord(
        golfer_id=s.golfer_id, name=names.get(s.golfer_id, str(s.golfer_id)), organization_id=s.organization_id,
        event_id=s.event_id, course_id=s.course_id, gross_total=s.gross_total, net_total=s.net_total,
        holes=s.holes, to_par_counts={int(k): v for k, v in (s.to_par_counts or {}).items()},
        dogfight_points=s.dogfight_points, quota=s.quota, skins_won=s.skins_won,
        game_winnings_cents=s.game_winnings_cents, skins_winnings_cents=s.skins_winnings_cents,
        entry_fees_cents=s.entry_fees_cents, handicap_index=s.handicap_index, division=s.division,
        division_win=s.division_win) for s in stats]


def personal_stats(session: Session, golfer: Golfer, year: int | None = None, org_id: int | None = None) -> dict:
    """Golfer's own statistics (private to the golfer): one league, or all of them when org_id is None."""
    q = select(PlayerStatistic).where(PlayerStatistic.golfer_id == golfer.id)
    if org_id:
        q = q.where(PlayerStatistic.organization_id == org_id)
    stats = list(session.scalars(q))
    if year:
        stats = [s for s in stats if s.played_on.year == year]
    st = golfer_stats(_records(stats, {golfer.id: golfer.full_name}))
    orgs = {o.id: o.name for o in session.scalars(select(Organization).where(
        Organization.id.in_(list(st.by_organization) or [0])))}
    return {
        "rounds": st.rounds, "gross_average": st.gross_average, "net_average": st.net_average,
        "eagles_or_better": st.eagles_or_better, "birdies": st.birdies, "pars": st.pars, "bogeys": st.bogeys,
        "double_or_worse": st.double_or_worse, "dogfight_points": st.dogfight_points,
        "points_vs_quota": st.points_vs_quota, "skins_won": st.skins_won,
        "division_championships": st.division_championships,
        "financial": {"entry_fees_cents": st.entry_fees_cents, "game_winnings_cents": st.game_winnings_cents,
                      "skins_winnings_cents": st.skins_winnings_cents, "net_cents": st.net_financial_cents},
        "by_organization": [{"organization_id": k, "name": orgs.get(k), **v} for k, v in st.by_organization.items()],
        "handicap_trend": [{"date": s.played_on.isoformat(), "index": s.handicap_index}
                           for s in sorted(stats, key=lambda s: s.played_on) if s.handicap_index is not None],
    }


def standings(session: Session, season: Season, basis: str, division: str | None = None) -> list[dict]:
    stats = list(session.scalars(select(PlayerStatistic).where(PlayerStatistic.season_id == season.id)))
    names = {g.id: g.full_name for g in session.scalars(select(Golfer).where(
        Golfer.id.in_({s.golfer_id for s in stats} or {0})))}
    cfg = season.standings_config or {}
    rows = season_standings(_records(stats, names), basis, cfg.get("minimum_rounds", 0),
                            cfg.get("dropped_rounds", 0), division)
    return [r.__dict__ for r in rows]


CATEGORY_LABELS = {
    "dues": "Membership dues", "game_entry": "Daily game money", "skins_entry": "Skins money",
    "greens_fee": "Greens fees", "cart_fee": "Cart fees", "game_payout": "Game prize payouts",
    "skins_payout": "Skins prize payouts", "expense": "League expenses", "sponsorship": "Sponsorships",
    "refund": "Refunds", "carryover": "Carryover", "admin_fee": "Administration",
}


def treasurer_report(session: Session, org_id: int, start: date | None, end: date | None) -> dict:
    txs = list(session.scalars(select(FinancialTransaction).where(FinancialTransaction.organization_id == org_id)))
    opening = sum(t.amount_cents for t in txs if start and t.transaction_date < start)
    period = [t for t in txs if (not start or t.transaction_date >= start) and (not end or t.transaction_date <= end)]
    by_cat: dict[str, dict] = {}
    for t in period:
        c = by_cat.setdefault(t.category, {"category": t.category, "label": CATEGORY_LABELS.get(t.category, t.category),
                                           "receipts_cents": 0, "disbursements_cents": 0})
        if t.amount_cents >= 0:
            c["receipts_cents"] += t.amount_cents
        else:
            c["disbursements_cents"] += -t.amount_cents
    receipts = sum(c["receipts_cents"] for c in by_cat.values())
    disb = sum(c["disbursements_cents"] for c in by_cat.values())
    return {"opening_balance_cents": opening, "receipts_cents": receipts, "disbursements_cents": disb,
            "closing_balance_cents": opening + receipts - disb, "categories": sorted(by_cat.values(), key=lambda c: c["label"])}


def golfer_calendar(session: Session, golfer: Golfer, include_open: bool = True) -> tuple[list[CalendarEntry], list]:
    """Personal master calendar: registered events across all leagues, plus open events."""
    regs = session.scalars(select(EventRegistration).where(EventRegistration.golfer_id == golfer.id,
                                                           EventRegistration.status.in_(("confirmed", "waitlist")))).all()
    event_ids = {r.event_id for r in regs}
    events = list(session.scalars(select(Event).where(Event.id.in_(event_ids or {0}))))
    if include_open:
        org_ids = [m.organization_id for m in session.scalars(select(OrganizationMembership).where(
            OrganizationMembership.golfer_id == golfer.id, OrganizationMembership.status != "inactive"))]
        events += [e for e in session.scalars(select(Event).where(
            Event.organization_id.in_(org_ids or [0]), Event.status.in_(("scheduled", "registration_open")),
            Event.start_at >= datetime.now())) if e.id not in event_ids]
    orgs = {o.id: o.name for o in session.scalars(select(Organization))}
    entries = []
    for e in sorted(events, key=lambda e: e.start_at):
        registered = e.id in event_ids
        entries.append(CalendarEntry(
            uid=f"event-{e.id}", title=f"{'' if registered else '[Open] '}{e.name} — {orgs.get(e.organization_id, '')}",
            start=e.start_at, location=e.course.facility.name if e.course else "",
            description=f"{e.course.name} · {e.tee.name} tees · status {e.status}"))
    conflicts = find_conflicts([en for en in entries if not en.title.startswith("[Open]")])
    return entries, conflicts
