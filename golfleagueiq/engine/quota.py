"""Automatic Dogfight points quota management (architecture section 7)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

MANUAL = "manual"
FIXED = "fixed"
HANDICAP_BASED = "handicap_based"
ROLLING_AVERAGE = "rolling_average"
SEASON_AVERAGE = "season_average"
PERFORMANCE = "performance"

METHODS = (MANUAL, FIXED, HANDICAP_BASED, ROLLING_AVERAGE, SEASON_AVERAGE, PERFORMANCE)


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass
class QuotaConfig:
    method: str = MANUAL
    # handicap_based: quota = base_points - course_handicap   (classic "36 minus handicap")
    base_points: int = 36
    # rolling_average: number of most recent rounds
    rolling_rounds: int = 5
    # performance: move quota by this fraction of the amount over/under quota
    increase_factor: float = 0.5
    decrease_factor: float = 0.5
    # applied by every automatic method
    max_adjustment: int | None = 2
    min_quota: int | None = 0
    max_quota: int | None = 45

    @classmethod
    def from_dict(cls, data: dict | None) -> "QuotaConfig":
        data = data or {}
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        cfg = cls(**known)
        if cfg.method not in METHODS:
            raise ValueError(f"Unknown quota method {cfg.method!r}; choose from {METHODS}")
        return cfg


def _clamp(value: int, cfg: QuotaConfig) -> int:
    if cfg.min_quota is not None:
        value = max(cfg.min_quota, value)
    if cfg.max_quota is not None:
        value = min(cfg.max_quota, value)
    return value


def _limit_move(current: int, target: int, cfg: QuotaConfig) -> int:
    if cfg.max_adjustment is None:
        return target
    delta = max(-cfg.max_adjustment, min(cfg.max_adjustment, target - current))
    return current + delta


def initial_quota(cfg: QuotaConfig, course_handicap: int | None) -> int | None:
    if cfg.method == HANDICAP_BASED and course_handicap is not None:
        return _clamp(cfg.base_points - course_handicap, cfg)
    return None


def next_quota(
    cfg: QuotaConfig,
    current_quota: int,
    points_history: list[int],
    season_points: list[int] | None = None,
    course_handicap: int | None = None,
) -> int:
    """Return the quota to use for the golfer's next round.

    ``points_history`` holds the points earned in completed rounds, oldest first,
    and already includes the round just closed.
    """
    if cfg.method in (MANUAL, FIXED):
        return current_quota
    if cfg.method == HANDICAP_BASED:
        if course_handicap is None:
            return current_quota
        target = cfg.base_points - course_handicap
        return _clamp(target, cfg)  # follows the handicap; not limited by max_adjustment
    if cfg.method == ROLLING_AVERAGE:
        recent = points_history[-cfg.rolling_rounds :]
        if not recent:
            return current_quota
        target = _round(Decimal(sum(recent)) / Decimal(len(recent)))
    elif cfg.method == SEASON_AVERAGE:
        season = season_points or []
        if not season:
            return current_quota
        target = _round(Decimal(sum(season)) / Decimal(len(season)))
    elif cfg.method == PERFORMANCE:
        if not points_history:
            return current_quota
        diff = points_history[-1] - current_quota
        factor = cfg.increase_factor if diff > 0 else cfg.decrease_factor
        target = current_quota + _round(Decimal(diff) * Decimal(str(factor)))
    else:  # pragma: no cover - guarded by from_dict
        return current_quota
    return _clamp(_limit_move(current_quota, target, cfg), cfg)
