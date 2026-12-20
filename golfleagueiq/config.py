"""Runtime settings, read from environment variables and the project's private .env file.

Values already set in the environment win over .env. Empty lines in .env are ignored.

DATABASE_URL  - SQLAlchemy URL. Defaults to a local SQLite file (golfleagueiq.db).
SUPABASE_DB_URL - the Supabase "Session pooler" connection string (postgresql://...).
USE_SUPABASE  - "yes" to run GolfLeagueIQ on SUPABASE_DB_URL instead of the local file.
SUPABASE_URL, SUPABASE_ANON_KEY - project address and publishable key, for the sign-in page.
AUTH_MODE     - "dev" (sign in by golfer ID; accepted only from the computer running the server) or "supabase"
                (email and password, checked by your Supabase project). Hosted copies must use "supabase".
PUBLIC_URL    - address players' phones use, e.g. https://golf.example.com (python main.py --phones sets it;
                on Render it defaults to the site's own address; on Heroku set it to the app's address).
CORS_ORIGINS  - comma-separated other websites allowed to call the API. Default: none.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def load_env_file(path: Path = ENV_FILE) -> None:
    """Read KEY=value lines. Never overrides a variable that is already set; skips blank values."""
    if os.getenv("GOLFLEAGUEIQ_NO_ENV_FILE") or not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (s.strip() for s in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and value:
            os.environ.setdefault(key, value)


load_env_file()


def _database_url() -> str:
    if os.getenv("USE_SUPABASE", "no").lower() in ("yes", "true", "1"):
        if not os.getenv("SUPABASE_DB_URL"):
            raise RuntimeError("USE_SUPABASE=yes but SUPABASE_DB_URL is empty in .env")
        return os.environ["SUPABASE_DB_URL"]
    return os.getenv("DATABASE_URL", "sqlite:///./golfleagueiq.db")


@dataclass(frozen=True)
class Settings:
    database_url: str = _database_url()
    supabase_db_url: str | None = os.getenv("SUPABASE_DB_URL")
    supabase_url: str | None = os.getenv("SUPABASE_URL")
    supabase_anon_key: str | None = os.getenv("SUPABASE_ANON_KEY")
    auth_mode: str = os.getenv("AUTH_MODE", "dev")
    public_url: str | None = os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL")
    cors_origins: tuple[str, ...] = tuple(o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip())
    cash_games_enabled: bool = os.getenv("CASH_GAMES_ENABLED", "true").lower() == "true"


settings = Settings()

# Hosted copies must not offer the ID sign-in: behind a web host's proxy the "this computer" check can be fooled.
if (os.getenv("RENDER") or os.getenv("DYNO")) and settings.auth_mode != "supabase":
    raise RuntimeError("This copy is running on a web host: set AUTH_MODE=supabase")

# Proposed SaaS plans (architecture section 20). Prices are proposed, not validated.
PLANS = {
    "golf_group": {"label": "Golf Group", "monthly": 14.95, "annual": 149, "max_golfers": 25, "max_admins": 2, "financial_reporting": "basic"},
    "golf_league": {"label": "Golf League", "monthly": 29.95, "annual": 299, "max_golfers": 100, "max_admins": 5, "financial_reporting": "full"},
    "golf_association": {"label": "Golf Association", "monthly": 59.95, "annual": 599, "max_golfers": 200, "max_admins": 10, "financial_reporting": "full"},
}
