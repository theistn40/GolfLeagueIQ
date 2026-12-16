"""Engine tests built from the worked examples in GolfLeagueIQ.txt."""

from datetime import datetime

import pytest

from golfleagueiq.engine import HoleInfo, PlayerRound
from golfleagueiq.engine import divisions, pairings, payouts, quota
from golfleagueiq.engine.calendar import CalendarEntry, find_conflicts, to_ics, weekly_dates
from golfleagueiq.engine.competitions import get_competition
from golfleagueiq.engine.dogfight import DogfightConfig, DogfightPoints, double_compensation_warning, score_round
from golfleagueiq.engine.handicap import course_handicap, playing_handicap, strokes_per_hole
from golfleagueiq.engine.skins import SkinsConfig, calculate_skins
from golfleagueiq.engine.statistics import RoundRecord, golfer_stats, season_standings

PARS = [4, 4, 3, 5, 4, 4, 3, 4, 5, 4, 4, 3, 5, 4, 4, 3, 4, 5]
SI = [7, 1, 15, 11, 3, 13, 17, 5, 9, 8, 2, 16, 12, 4, 14, 18, 6, 10]
HOLES = [HoleInfo(i + 1, PARS[i], SI[i]) for i in range(18)]


# ---------------- handicaps ----------------

def test_course_and_playing_handicap():
    assert course_handicap(12.4, 130, 71.2, 72) == 13  # 14.265 - 0.8 = 13.465 -> 13
    assert playing_handicap(20, 90) == 18


def test_course_handicap_plus():
    assert course_handicap(-2.0, 113, 72.0, 72) == -2


def test_strokes_allocation():
    alloc = strokes_per_hole(20, HOLES)
    assert sum(alloc.values()) == 20
    assert alloc[2] == 2 and alloc[11] == 2  # SI 1 and 2 get a second stroke
    plus = strokes_per_hole(-2, HOLES)
    assert sum(plus.values()) == -2
    assert plus[16] == -1 and plus[7] == -1  # SI 18 and 17 give strokes back


def test_nine_hole_allocation():
    nine = [HoleInfo(i + 1, 4, si) for i, si in enumerate([1, 3, 5, 7, 9, 11, 13, 15, 17])]
    alloc = strokes_per_hole(5, nine)
    assert [alloc[h] for h in range(1, 10)] == [1, 1, 1, 1, 1, 0, 0, 0, 0]


# ---------------- dogfight ----------------

def test_dogfight_example_round_is_14_points():
    """Doc: 4 doubles, 4 bogeys, 7 pars, 2 birdies, 1 eagle = 14."""
    pts = DogfightPoints()
    rels = [2] * 4 + [1] * 4 + [0] * 7 + [-1] * 2 + [-2]
    assert sum(pts.for_relative(r) for r in rels) == 14


def test_dogfight_net_table_is_8_points():
    holes = [HoleInfo(1, 4, 1), HoleInfo(2, 4, 2), HoleInfo(3, 3, 6), HoleInfo(4, 5, 3), HoleInfo(5, 4, 5), HoleInfo(6, 4, 4)]
    p = PlayerRound(1, "Test", gross={1: 5, 2: 4, 3: 3, 4: 4, 5: 6, 6: 4}, playing_handicap=3)
    r = score_round(p, holes, DogfightConfig(DogfightPoints(), scoring_basis="net"))
    assert r.hole_points == {1: 1, 2: 2, 3: 1, 4: 3, 5: 0, 6: 1}
    assert r.earned == 8


def test_dogfight_leaderboard_ranks_by_result_not_points():
    rows = []
    data = [("Johnson", 18, 24), ("Williams", 20, 24), ("Brown", 21, 18)]
    players = []
    for i, (name, q, earned) in enumerate(data, start=1):
        # build a gross card worth exactly `earned` points: pars (1pt) + birdies (2pt)
        birdies = earned - 18
        gross = {h.number: h.par - (1 if idx < birdies else 0) for idx, h in enumerate(HOLES)}
        players.append(PlayerRound(i, name, gross=gross, quota=q))
    rows = get_competition("dogfight").compute(players, HOLES)
    assert [(r.name, r.score) for r in rows] == [("Johnson", 6), ("Williams", 4), ("Brown", -3)]


def test_double_compensation_warning():
    assert double_compensation_warning("net", "handicap_based")
    assert double_compensation_warning("gross", "handicap_based") is None


# ---------------- quotas ----------------

def test_quota_methods():
    perf = quota.QuotaConfig(method="performance", increase_factor=0.5, max_adjustment=2)
    assert quota.next_quota(perf, 20, [26]) == 22  # +6 * .5 = +3, limited to +2
    assert quota.next_quota(perf, 20, [18]) == 19
    roll = quota.QuotaConfig(method="rolling_average", rolling_rounds=3, max_adjustment=None)
    assert quota.next_quota(roll, 20, [10, 30, 24, 21]) == 25
    hb = quota.QuotaConfig(method="handicap_based", base_points=36)
    assert quota.next_quota(hb, 20, [], course_handicap=14) == 22
    assert quota.next_quota(quota.QuotaConfig(method="fixed"), 20, [40]) == 20
    with pytest.raises(ValueError):
        quota.QuotaConfig.from_dict({"method": "bogus"})


# ---------------- skins ----------------

def test_skins_eagle_beats_birdies_and_ties_cut():
    holes = HOLES[:4]
    # hole1: 2 birdies -> cut; hole2: 1 birdie -> win; hole3: eagle beats birdie; hole4: no birdies
    a = PlayerRound(1, "A", gross={1: 3, 2: 3, 3: 2, 4: 5})
    b = PlayerRound(2, "B", gross={1: 3, 2: 4, 3: 1, 4: 5})
    c = PlayerRound(3, "C", gross={1: 4, 2: 5, 3: 2, 4: 6})
    res = calculate_skins([a, b, c], holes, SkinsConfig(), pool_cents=9000)
    assert [h.status for h in res.holes] == ["cut", "won", "won", "no_skin"]
    assert res.holes[1].winner_id == 1 and res.holes[2].winner_id == 2
    assert res.payouts == {1: 4500, 2: 4500}
    assert res.hole_in_ones == [(2, 3)]


def test_skins_doc_example_six_skins_240():
    """Six unique skins from a $240 pool = $40 each, Johnson $80."""
    players = [PlayerRound(i, n, gross={h.number: h.par for h in HOLES}) for i, n in
               enumerate(["Johnson", "Williams", "Smith", "Davis", "Brown", "X"], start=1)]
    wins = {2: 1, 4: 2, 6: 3, 11: 4, 14: 1, 17: 5}
    for hole, pid in wins.items():
        players[pid - 1].gross[hole] -= 1
    players[5].gross[1] -= 1
    players[4].gross[1] -= 1  # tie on hole 1 -> cut
    res = calculate_skins(players, HOLES, SkinsConfig(), pool_cents=24000)
    assert res.total_units == 6
    assert res.value_per_unit_cents == 4000
    assert res.payouts[1] == 8000 and sum(res.payouts.values()) == 24000


def test_skins_provisional_and_carryover():
    holes = HOLES[:2]
    a = PlayerRound(1, "A", gross={1: 3, 2: 3})
    b = PlayerRound(2, "B", gross={1: 3})
    res = calculate_skins([a, b], holes, SkinsConfig(carryover=True), pool_cents=1000)
    assert res.holes[0].status == "cut" and not res.holes[0].provisional
    assert res.holes[1].provisional and res.holes[1].units == 2


def test_net_skins_cap_strokes():
    p = PlayerRound(1, "A", gross={2: 4}, playing_handicap=36)  # 2 strokes on hole 2, capped at 1
    q = PlayerRound(2, "B", gross={2: 4}, playing_handicap=0)
    res = calculate_skins([p, q], HOLES, SkinsConfig(scoring_basis="net", max_strokes_per_hole=1))
    assert res.holes[1].winner_id == 1 and res.holes[1].winning_score == 3


# ---------------- payouts ----------------

def test_doc_payout_example_reconciles_to_720():
    rule = payouts.PayoutRule(places=[50, 30, 20])
    pools = payouts.division_pools(1000, {"A": 16, "B": 16, "C": 16})
    results = []
    for div, pool in pools.items():
        standings = [payouts.Standing(i, i) for i in range(1, 17)]
        pp = payouts.pay_standings(pool, standings, rule)
        assert [pp.awards[1], pp.awards[2], pp.awards[3]] == [8000, 4800, 3200]
        results.append(pp)
    rec = payouts.reconcile(48 * 1000, results)
    assert rec.balanced and rec.paid_cents == 48000


def test_ties_share_positions_exactly():
    rule = payouts.PayoutRule(places=[50, 30, 20])
    standings = [payouts.Standing(1, 1), payouts.Standing(2, 2), payouts.Standing(3, 2), payouts.Standing(4, 4)]
    pp = payouts.pay_standings(10001, standings, rule)
    # 2nd and 3rd prizes (3000 + 2000) are pooled and shared by the two tied golfers
    assert pp.awards == {1: 5001, 2: 2500, 3: 2500}
    assert pp.awarded_cents + pp.unawarded_cents == 10001
    assert 4 not in pp.awards


def test_fixed_payouts_and_deduction():
    rule = payouts.PayoutRule(mode="fixed", places=[50, 25], admin_deduction_cents=500)
    pp = payouts.pay_standings(10000, [payouts.Standing(7, 1), payouts.Standing(8, 2)], rule)
    assert pp.awards == {7: 5000, 8: 2500}
    assert pp.deduction_cents == 500 and pp.unawarded_cents == 2000


def test_percent_split_exact():
    assert sum(payouts.split_by_percentages(1001, [33.33, 33.33, 33.34])) == 1001


# ---------------- divisions & pairings ----------------

def test_division_ranges_and_flights():
    vals = {1: -1.2, 2: 8.0, 3: 15.5, 4: 30.0}
    assert divisions.assign_by_ranges(vals, divisions.HANDICAP_EXAMPLE) == {
        1: "Championship", 2: "A Division", 3: "B Division", 4: "D Division"}
    flights = divisions.auto_flights({i: float(i) for i in range(1, 11)}, 3)
    sizes = sorted(list(flights.values()).count(f) for f in set(flights.values()))
    assert sizes == [3, 3, 4] and flights[1] == "A Flight"


def test_group_sizes_and_balanced():
    assert pairings.group_sizes(10) == [4, 3, 3]
    assert pairings.group_sizes(200) == [4] * 50
    groups = pairings.make_groups({i: float(i) for i in range(1, 9)}, mode="balanced")
    assert groups == [[1, 4, 5, 8], [2, 3, 6, 7]]
    shot = pairings.assign_shotgun([[1]] * 20, datetime(2026, 5, 1, 8))
    assert shot[0].starting_label == "1A" and shot[18].starting_label == "1B"


# ---------------- calendar / stats ----------------

def test_calendar():
    a = CalendarEntry("1", "Mon league", datetime(2026, 5, 4, 8), 240)
    b = CalendarEntry("2", "Other", datetime(2026, 5, 4, 11), 240)
    assert len(find_conflicts([a, b])) == 1
    assert "BEGIN:VEVENT" in to_ics([a])
    from datetime import date
    assert len(weekly_dates(date(2026, 1, 1), date(2026, 12, 31), 2)) == 52


def test_stats_and_standings():
    recs = [
        RoundRecord(1, "A", 10, 1, None, 80, 70, 18, {0: 10, 1: 6, -1: 2}, 20, 18, 1, 2000, 4000, 1500),
        RoundRecord(1, "A", 11, 2, None, 84, 72, 18, {0: 8, 1: 10}, 15, 18, 0, 0, 0, 1500),
        RoundRecord(2, "B", 10, 1, None, 90, 70, 18, {0: 5}, 22, 20, 0, 0, 0, 1500),
    ]
    s = golfer_stats([r for r in recs if r.golfer_id == 1])
    assert s.rounds == 2 and s.birdies == 2 and s.net_financial_cents == 3000
    st = season_standings(recs, "dogfight_cumulative")
    assert [(r.golfer_id, r.value) for r in st] == [(2, 2), (1, -1)]
    st = season_standings(recs, "dogfight_cumulative", minimum_rounds=2)
    assert st[0].golfer_id == 1 and not st[1].qualified
