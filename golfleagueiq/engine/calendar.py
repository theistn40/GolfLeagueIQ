"""Master playing calendar: conflict detection and iCalendar export (architecture section 3).

The .ics output imports into Apple Calendar, Google Calendar and Microsoft Outlook.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone


@dataclass
class CalendarEntry:
    uid: str
    title: str
    start: datetime
    duration_minutes: int = 300
    location: str = ""
    description: str = ""

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.duration_minutes)


def find_conflicts(entries: list[CalendarEntry]) -> list[tuple[CalendarEntry, CalendarEntry]]:
    ordered = sorted(entries, key=lambda e: e.start)
    conflicts = []
    for i, a in enumerate(ordered):
        for b in ordered[i + 1 :]:
            if b.start >= a.end:
                break
            conflicts.append((a, b))
    return conflicts


def weekly_dates(first: date, last: date, weekday: int, skip: set[date] | None = None) -> list[date]:
    """Recurring weekly schedule; weekday 0=Monday."""
    skip = skip or set()
    d = first + timedelta(days=(weekday - first.weekday()) % 7)
    out = []
    while d <= last:
        if d not in skip:
            out.append(d)
        d += timedelta(days=7)
    return out


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fmt(dt: datetime) -> str:
    if dt.tzinfo is None:
        return dt.strftime("%Y%m%dT%H%M%S")  # floating local time
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def to_ics(entries: list[CalendarEntry], calendar_name: str = "GolfLeagueIQ") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//GolfLeagueIQ//Calendar//EN",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_esc(calendar_name)}",
    ]
    for e in entries:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{e.uid}@golfleagueiq",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{_fmt(e.start)}",
            f"DTEND:{_fmt(e.end)}",
            f"SUMMARY:{_esc(e.title)}",
            f"LOCATION:{_esc(e.location)}",
            f"DESCRIPTION:{_esc(e.description)}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
