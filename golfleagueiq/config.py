"""Runtime settings, read from environment variables.

DATABASE_URL  - SQLAlchemy URL. Defaults to a local SQLite file for development.
                Production: the Supabase PostgreSQL connection string, e.g.
                postgresql+psycopg://postgres:<password>@db.<project>.supabase.co:5432/postgres
AUTH_MODE     - "dev" (sign in by golfer ID; accepted only from the computer running the server) or "supabase".
PUBLIC_URL    - address players' phones use, e.g. https://golf.example.com (python main.py --phones sets it).
CORS_ORIGINS  - comma-separated other websites allowed to call the API. Default: none.
SUPABASE_JWT_SECRET - required when AUTH_MODE=supabase.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./golfleagueiq.db")
    auth_mode: str = os.getenv("AUTH_MODE", "dev")
    supabase_jwt_secret: str | None = os.getenv("SUPABASE_JWT_SECRET")
    public_url: str | None = os.getenv("PUBLIC_URL")
    cors_origins: tuple[str, ...] = tuple(o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip())
    cash_games_enabled: bool = os.getenv("CASH_GAMES_ENABLED", "true").lower() == "true"


settings = Settings()

# Proposed SaaS plans (architecture section 20). Prices are proposed, not validated.
PLANS = {
    "golf_group": {"label": "Golf Group", "monthly": 14.95, "annual": 149, "max_golfers": 25, "max_admins": 2, "financial_reporting": "basic"},
    "golf_league": {"label": "Golf League", "monthly": 29.95, "annual": 299, "max_golfers": 100, "max_admins": 5, "financial_reporting": "full"},
    "golf_association": {"label": "Golf Association", "monthly": 59.95, "annual": 599, "max_golfers": 200, "max_admins": 10, "financial_reporting": "full"},
}
