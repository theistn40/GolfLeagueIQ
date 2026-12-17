"""Server-side administration commands.

    python -m golfleagueiq.manage make-superadmin EMAIL [FIRST LAST]   grant Super Administrator
    python -m golfleagueiq.manage revoke-superadmin EMAIL
    python -m golfleagueiq.manage list-superadmins
    python -m golfleagueiq.manage load-courses [FILE]      load the US golf course database (OpenGolfAPI release)

The first Super Administrator can only be created here (on the server), never through the API.
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import func, select

from .db import SessionLocal, init_db
from .models import Golfer
from .services import course_directory


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("make-superadmin", "revoke-superadmin", "list-superadmins", "load-courses"):
        print(__doc__)
        return 1
    init_db()
    s = SessionLocal()
    if argv[0] == "load-courses":
        data, release = (Path(argv[1]).read_bytes(), Path(argv[1]).name[:40]) if len(argv) > 1 else course_directory.fetch_release()
        n = course_directory.load_directory(s, data, release)
        s.commit()
        print(f"Loaded {n:,} courses from OpenGolfAPI {release}. {course_directory.ATTRIBUTION}")
        return 0
    if argv[0] == "list-superadmins":
        for g in s.scalars(select(Golfer).where(Golfer.is_superadmin.is_(True))):
            print(f"{g.id}\t{g.full_name}\t{g.email}")
        return 0
    if len(argv) < 2:
        print("An email address is required")
        return 1
    email = argv[1].strip().lower()
    g = s.scalar(select(Golfer).where(func.lower(Golfer.email) == email))
    if argv[0] == "revoke-superadmin":
        if not g:
            print("No golfer with that email")
            return 1
        g.is_superadmin = False
    else:
        if g is None:
            if len(argv) < 4:
                print("No golfer with that email; give FIRST and LAST name to create one")
                return 1
            g = Golfer(first_name=argv[2], last_name=argv[3], email=email)
            s.add(g)
        g.is_superadmin = True
    s.commit()
    print(f"{g.full_name} <{g.email}> (golfer id {g.id}): Super Administrator = {g.is_superadmin}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
