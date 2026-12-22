"""Test setup helpers."""

from golfleagueiq.db import get_session
from golfleagueiq.models import Golfer
from golfleagueiq.services.organizations import create_organization


def make_league(client, headers, name, plan="golf_association", kind="league", dogfight="per_hole"):
    """Create a league with the given golfer as its League Administrator, straight in the database.
    (Through the API only the Super Administrator can create leagues.) Returns the league id.
    dogfight: the scoring method; new leagues start with "make_points"."""
    gen = client.app.dependency_overrides[get_session]()
    s = next(gen)
    try:
        owner = s.get(Golfer, int(headers["X-User-Id"]))
        org = create_organization(s, owner, name, kind, plan)
        s.flush()
        s.refresh(org)
        org.rules.dogfight = {**org.rules.dogfight, "method": dogfight}
        s.commit()
        return org.id
    finally:
        gen.close()
