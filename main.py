"""Run GolfLeagueIQ locally:  python main.py   then open http://127.0.0.1:8000
API documentation: http://127.0.0.1:8000/docs
"""

import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run("golfleagueiq.app:app", host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")),
                reload=os.getenv("RELOAD", "false") == "true")
