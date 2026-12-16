"""Daily game money and payout calculations (architecture section 8).

All money is integer cents so payouts reconcile exactly to the cent. Supports
percentage or fixed-dollar payouts, variable payout positions, ties (tied golfers
share the combined prizes of the positions they occupy), unequal divisions and an
administration deduction. GolfLeagueIQ only *accounts* for money; it never moves it.
"""

from __future__ import annotations

from dataclasses import dataclass, field


def split_evenly(total_cents: int, parts: int) -> list[int]:
    if parts <= 0:
        return []
    base, rem = divmod(total_cents, parts)
    return [base + (1 if i < rem else 0) for i in range(parts)]


def split_by_percentages(total_cents: int, percentages: list[float]) -> list[int]:
    """Largest-remainder apportionment; sums to round(total * sum(pct)/100) exactly."""
    if not percentages:
        return []
    raw = [total_cents * p / 100 for p in percentages]
    target = round(total_cents * sum(percentages) / 100)
    floors = [int(r) for r in raw]
    short = target - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: (-(raw[i] - floors[i]), i))
    for i in order[:short]:
        floors[i] += 1
    return floors


@dataclass
class PayoutRule:
    mode: str = "percent"                 # percent | fixed
    places: list[float] = field(default_factory=lambda: [50.0, 30.0, 20.0])  # pct or dollars
    admin_deduction_cents: int = 0        # per-event deduction taken before payouts
    admin_deduction_pct: float = 0.0
    unawarded: str = "carryover"          # carryover | refund

    @classmethod
    def from_dict(cls, data: dict | None) -> "PayoutRule":
        data = data or {}
        rule = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        if rule.mode == "percent" and sum(rule.places) > 100.0001:
            raise ValueError("Payout percentages cannot exceed 100%")
        return rule

    def place_amounts(self, pool_cents: int) -> list[int]:
        if self.mode == "fixed":
            return [round(d * 100) for d in self.places]
        return split_by_percentages(pool_cents, self.places)


@dataclass
class Standing:
    player_id: int
    position: int  # 1-based, ties share a position


@dataclass
class PoolPayout:
    pool_cents: int
    deduction_cents: int
    awards: dict[int, int]          # player_id -> cents
    unawarded_cents: int

    @property
    def awarded_cents(self) -> int:
        return sum(self.awards.values())


def net_pool(gross_cents: int, rule: PayoutRule) -> tuple[int, int]:
    deduction = rule.admin_deduction_cents + round(gross_cents * rule.admin_deduction_pct / 100)
    deduction = min(deduction, gross_cents)
    return gross_cents - deduction, deduction


def pay_standings(gross_pool_cents: int, standings: list[Standing], rule: PayoutRule) -> PoolPayout:
    pool, deduction = net_pool(gross_pool_cents, rule)
    place_amounts = rule.place_amounts(pool)
    if rule.mode == "fixed" and sum(place_amounts) > pool:
        raise ValueError("Fixed payouts exceed the prize pool")
    by_pos: dict[int, list[int]] = {}
    for s in standings:
        by_pos.setdefault(s.position, []).append(s.player_id)
    awards: dict[int, int] = {}
    for pos in sorted(by_pos):
        golfers = sorted(by_pos[pos])
        occupied = range(pos - 1, pos - 1 + len(golfers))
        combined = sum(place_amounts[i] for i in occupied if i < len(place_amounts))
        if combined == 0:
            continue
        for pid, amt in zip(golfers, split_evenly(combined, len(golfers))):
            awards[pid] = awards.get(pid, 0) + amt
    awarded = sum(awards.values())
    return PoolPayout(pool, deduction, awards, pool - awarded)


def division_pools(entry_fee_cents: int, entrants_by_division: dict[str, int]) -> dict[str, int]:
    """Each division's pool is funded by its own entrants (supports unequal sizes)."""
    return {div: entry_fee_cents * n for div, n in entrants_by_division.items()}


@dataclass
class ReconciliationReport:
    collected_cents: int
    paid_cents: int
    deductions_cents: int
    unawarded_cents: int

    @property
    def balanced(self) -> bool:
        return self.collected_cents == self.paid_cents + self.deductions_cents + self.unawarded_cents


def reconcile(collected_cents: int, pools: list[PoolPayout], extra_unawarded: int = 0) -> ReconciliationReport:
    return ReconciliationReport(
        collected_cents=collected_cents,
        paid_cents=sum(p.awarded_cents for p in pools),
        deductions_cents=sum(p.deduction_cents for p in pools),
        unawarded_cents=sum(p.unawarded_cents for p in pools) + extra_unawarded,
    )
