"""Master Golf Scoring Engine (architecture section 16).

Pure-Python, database-free calculation modules. Every competition reads the same
verified hole scores, so one scorecard entry produces Dogfight, stroke play,
skins, division standings and statistics simultaneously.
"""

from .types import HoleInfo, PlayerRound  # noqa: F401
