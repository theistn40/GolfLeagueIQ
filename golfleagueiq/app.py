from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import admin, courses, events, golfers, league, organizations, play
from .config import settings
from .db import init_db

WEB_DIR = Path(__file__).parent / "web"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="GolfLeagueIQ", version=__version__, lifespan=lifespan,
                  description="Golf league, group & competition management API")
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])
    for r in (organizations.router, courses.router, events.router, golfers.router, admin.router, play.router, league.router):
        app.include_router(r)

    @app.middleware("http")
    async def revalidate_web_files(request, call_next):
        """Make browsers check for updated pages, styles and scripts instead of showing old copies."""
        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.get("/api/health", tags=["system"])
    def health():
        return {"status": "ok", "version": __version__}

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/play/{token}", include_in_schema=False)
    def phone_scoring(token: str):
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/play/{token}/app.webmanifest", include_in_schema=False)
    def phone_manifest(token: str):
        """Adding the page to a phone's home screen must reopen this group's scorecard, not the sign-in page."""
        data = json.loads((WEB_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))
        data.update(start_url=f"/play/{quote(token)}", scope="/play/", name="GolfLeagueIQ Scorecard", short_name="Scorecard")
        return JSONResponse(data, media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(WEB_DIR / "sw.js", media_type="application/javascript")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(WEB_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    return app


app = create_app()
