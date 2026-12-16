"""Roster and handicap import/export for an organization."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..fileio.roster import ImportFormatError, RosterRow, parse_roster_file
from ..fileio.tables import export_table
from ..models import (
    Golfer, GolferGhinAccount, HandicapHistory, Organization, OrganizationMembership,
)
from ..security import audit
from .organizations import check_roster_capacity, set_ghin, set_handicap_index


def _find_golfer(session: Session, org_id: int, row: RosterRow) -> Golfer | None:
    """Match an existing universal golfer: GHIN number, then email, then name within the league."""
    if row.ghin_number:
        acct = session.scalar(select(GolferGhinAccount).where(GolferGhinAccount.ghin_number == row.ghin_number))
        if acct:
            return session.get(Golfer, acct.golfer_id)
    if row.email:
        g = session.scalar(select(Golfer).where(func.lower(Golfer.email) == row.email))
        if g:
            return g
    if row.first_name or row.last_name:
        return session.scalar(
            select(Golfer).join(OrganizationMembership).where(
                OrganizationMembership.organization_id == org_id,
                func.lower(Golfer.first_name) == row.first_name.lower(),
                func.lower(Golfer.last_name) == row.last_name.lower(),
            )
        )
    return None


def import_roster(session: Session, org: Organization, actor, filename: str, data: bytes,
                  dry_run: bool = True, update_existing: bool = True, handicaps_only: bool = False) -> dict:
    """Import players and/or handicaps.

    handicaps_only=True is the maintenance mode: only update handicap index, league
    handicap and quota of golfers already on the roster; unknown golfers are reported.
    """
    try:
        rows = parse_roster_file(filename, data)
    except ImportFormatError as exc:
        raise HTTPException(400, str(exc)) from exc

    results, new_members = [], 0
    seen_ghin: set[str] = set()
    for row in rows:
        entry = {"line": row.line, "name": f"{row.first_name} {row.last_name}".strip(),
                 "ghin_number": row.ghin_number, "handicap_index": row.handicap_index,
                 "errors": list(row.errors), "action": None, "changes": []}
        if row.ghin_number:
            if row.ghin_number in seen_ghin:
                entry["errors"].append("duplicate GHIN number in file")
            seen_ghin.add(row.ghin_number)
        if entry["errors"]:
            entry["action"] = "error"
            results.append(entry)
            continue
        golfer = _find_golfer(session, org.id, row)
        member = golfer and session.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == org.id, OrganizationMembership.golfer_id == golfer.id))
        if handicaps_only and not member:
            entry["action"] = "not_found"
            entry["errors"].append("golfer is not on this roster")
            results.append(entry)
            continue
        if golfer is None and not (row.first_name or row.last_name):
            entry["action"] = "error"
            entry["errors"].append("no matching golfer, and a name is required to add a new one")
            results.append(entry)
            continue
        if golfer is None:
            entry["action"] = "create"
            new_members += 1
        elif member is None:
            entry["action"] = "add_membership"  # existing universal golfer joins this league
            new_members += 1
        else:
            entry["action"] = "update" if update_existing else "skip"

        if not dry_run and entry["action"] != "skip":
            if golfer is None:
                golfer = Golfer(first_name=row.first_name, last_name=row.last_name, email=row.email,
                                phone=row.phone)
                session.add(golfer)
                session.flush()
            elif not handicaps_only:
                for fld in ("email", "phone"):
                    val = getattr(row, fld)
                    if val and getattr(golfer, fld) != val:
                        setattr(golfer, fld, val)
                        entry["changes"].append(fld)
            if not handicaps_only:
                set_ghin(session, golfer, row.ghin_number)
            if set_handicap_index(session, golfer, row.handicap_index, "import"):
                entry["changes"].append("handicap_index")
            if member is None:
                member = OrganizationMembership(organization_id=org.id, golfer_id=golfer.id, roles=["golfer"])
                session.add(member)
            if row.league_handicap is not None and member.league_handicap != row.league_handicap:
                member.league_handicap = row.league_handicap
                session.add(HandicapHistory(golfer_id=golfer.id, organization_id=org.id, kind="league",
                                            value=row.league_handicap, source="import"))
                entry["changes"].append("league_handicap")
            if row.points_quota is not None and member.points_quota != row.points_quota:
                member.points_quota = row.points_quota
                entry["changes"].append("points_quota")
            if not handicaps_only:
                for fld in ("division", "member_category"):
                    val = getattr(row, fld)
                    if val and getattr(member, fld) != val:
                        setattr(member, fld, val)
                        entry["changes"].append(fld)
                if row.status in ("active", "inactive", "guest"):
                    member.status = row.status
            entry["golfer_id"] = golfer.id
        results.append(entry)

    capacity_error = None
    if new_members:
        if not dry_run:
            session.flush()
        try:
            # dry run: nothing written, so add the new members; real run: they are already flushed
            check_roster_capacity(session, org, new_members if dry_run else 0)
        except HTTPException as exc:
            if not dry_run:
                session.rollback()
                raise
            capacity_error = exc.detail
    summary = {a: sum(1 for r in results if r["action"] == a)
               for a in ("create", "add_membership", "update", "skip", "error", "not_found")}
    if not dry_run:
        audit(session, org.id, actor, "import", "roster", None, {"file": filename, **summary})
        session.commit()
    return {"dry_run": dry_run, "rows": len(results), "summary": summary,
            "capacity_error": capacity_error, "results": results}


EXPORT_HEADERS = ["First Name", "Last Name", "Email", "Phone", "GHIN Number", "Handicap Index",
                  "League Handicap", "Points Quota", "Division", "Member Category", "Status"]


def _fmt_hi(v: float | None) -> str:
    if v is None:
        return ""
    return f"+{abs(v):.1f}" if v < 0 else f"{v:.1f}"


def roster_rows(session: Session, org_id: int, include_contact: bool) -> list[list]:
    members = session.scalars(
        select(OrganizationMembership).join(Golfer).where(OrganizationMembership.organization_id == org_id)
        .order_by(Golfer.last_name, Golfer.first_name)
    ).all()
    rows = []
    for m in members:
        g = m.golfer
        rows.append([g.first_name, g.last_name, g.email if include_contact else "",
                     g.phone if include_contact else "", g.ghin.ghin_number if g.ghin else "",
                     _fmt_hi(g.handicap_index), _fmt_hi(m.league_handicap),
                     "" if m.points_quota is None else m.points_quota, m.division or "",
                     m.member_category or "", m.status])
    return rows


def export_roster(session: Session, org: Organization, fmt: str, include_contact: bool = True) -> tuple[bytes, str]:
    rows = roster_rows(session, org.id, include_contact)
    try:
        return export_table(fmt, f"{org.name} — Roster & Handicaps", EXPORT_HEADERS, rows)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
