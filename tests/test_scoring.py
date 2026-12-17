import math

import pandas as pd
import pytest

from airport_agent.scoring import rank_candidates, score_airports, typical

BASE = dict(country="US", passengers=2_000_000, passengers_earlier=1_800_000, flights_per_year=20_000,
            flights_earlier=18_000, growth=0.03, latest_year_growth=0.03, flight_growth=0.03, load_factor=0.8,
            taxi_out_min=15.0, nas_delay_share=0.1, flights_per_runway_day=100.0)


def frame(rows: dict) -> pd.DataFrame:
    """rows maps code -> overrides of BASE."""
    return pd.DataFrame({code: {**BASE, **row} for code, row in rows.items()}).T.infer_objects()


def test_ingredients_are_ranked_zero_to_one_hundred_among_eligible_airports():
    scored = score_airports(frame({"A": {"taxi_out_min": 10}, "B": {"taxi_out_min": 20}, "C": {"taxi_out_min": 30}}))
    assert list(scored.rank_taxi_out_min) == [0, 50, 100]


def test_a_single_eligible_airport_ranks_in_the_middle():
    assert score_airports(frame({"A": {}})).loc["A", "rank_taxi_out_min"] == 50


def test_airfield_score_is_the_weighted_sum_of_ranks():
    codes = [f"C{i}" for i in range(11)]
    rows = {c: {"taxi_out_min": i, "nas_delay_share": (i - 2) % 11, "flights_per_runway_day": (i + 1) % 11}
            for i, c in enumerate(codes)}
    row = score_airports(frame(rows)).loc["C8"]
    assert (row.rank_taxi_out_min, row.rank_nas_delay_share, row.rank_flights_per_runway_day) == (80, 60, 90)
    assert row.airfield_score == pytest.approx(76)  # .35*80 + .35*60 + .30*90


def test_terminal_score_is_the_weighted_sum_of_ranks():
    rows = {"A": {"growth": 0.01, "load_factor": 0.9}, "B": {"growth": 0.02, "load_factor": 0.8},
            "C": {"growth": 0.03, "load_factor": 0.7}}
    scored = score_airports(frame(rows))
    assert scored.loc["A", "terminal_score"] == pytest.approx(0.6 * 0 + 0.4 * 100)
    assert scored.loc["C", "terminal_score"] == pytest.approx(0.6 * 100 + 0.4 * 0)


def test_five_year_payoff_projects_the_yearly_growth():
    row = score_airports(frame({"A": {"passengers": 3_000_000, "growth": 0.05,
                                      "flights_per_year": 10_000, "flight_growth": 0.1}})).loc["A"]
    assert row.growth_5y == pytest.approx(1.05**5 - 1)
    assert row.extra_passengers_5y == pytest.approx(828_845, abs=1)
    assert row.extra_flights_5y == pytest.approx(10_000 * (1.1**5 - 1))


def test_small_airports_get_no_score_and_do_not_shift_anyone_elses_rank():
    rows = {"A": {"taxi_out_min": 10}, "B": {"taxi_out_min": 30},
            "S": {"passengers": 499_999, "taxi_out_min": 99}}
    scored = score_airports(frame(rows))
    assert (scored.loc["A", "rank_taxi_out_min"], scored.loc["B", "rank_taxi_out_min"]) == (0, 100)
    assert math.isnan(scored.loc["S", "airfield_score"]) and math.isnan(scored.loc["S", "terminal_score"])
    assert "500,000" in scored.loc["S", "no_score_reason"]
    assert not scored.loc["S", "is_candidate"]


def test_foreign_airports_get_no_score():
    scored = score_airports(frame({"A": {}, "F": {"country": "GB", "passengers": 9_000_000}}))
    assert math.isnan(scored.loc["F", "airfield_score"])
    assert "50 states" in scored.loc["F", "no_score_reason"]


def test_a_missing_ingredient_removes_only_its_own_score_and_says_why():
    scored = score_airports(frame({"A": {"taxi_out_min": None}, "B": {}}))
    assert math.isnan(scored.loc["A", "airfield_score"])
    assert not math.isnan(scored.loc["A", "terminal_score"])
    assert "taxi-out time" in scored.loc["A", "no_score_reason"]
    assert scored.loc["B", "no_score_reason"] is None


def test_candidates_need_growth_and_a_score_above_the_middle_and_say_what_to_renovate():
    rows = {"T": {"growth": 0.05, "load_factor": 0.9, "taxi_out_min": 20, "nas_delay_share": 0.2, "flights_per_runway_day": 50},
            "L": {"growth": 0.02, "load_factor": 0.6, "taxi_out_min": 10, "nas_delay_share": 0.1, "flights_per_runway_day": 50},
            "A": {"growth": 0.01, "load_factor": 0.7, "taxi_out_min": 30, "nas_delay_share": 0.3, "flights_per_runway_day": 150},
            "Z": {"growth": 0.0, "load_factor": 0.95, "taxi_out_min": 40, "nas_delay_share": 0.4, "flights_per_runway_day": 200}}
    scored = score_airports(frame(rows))
    assert list(scored.is_candidate) == [True, False, True, False]  # Z has zero growth
    assert scored.loc["T", "needs"] == "Terminal"
    assert scored.loc["A", "needs"] == "Airfield"
    assert scored.loc["L", "needs"] is None


def test_both_scores_exactly_in_the_middle_is_not_a_candidate():
    assert not score_airports(frame({"A": {}})).loc["A", "is_candidate"]


def test_candidates_are_ordered_by_extra_passengers_and_can_be_limited_to_some_airports():
    hot = {"load_factor": 0.9, "taxi_out_min": 40, "nas_delay_share": 0.4, "flights_per_runway_day": 300}
    scored = score_airports(frame({
        "SMALL_FAST": {**hot, "passengers": 600_000, "growth": 0.20},   # +149% but only ~0.9M extra
        "BIG_SLOW": {**hot, "passengers": 40_000_000, "growth": 0.02},  # +10% but ~4.2M extra
        "MID": {**hot, "passengers": 2_000_000, "growth": 0.10},        # +61% and ~1.2M extra
        "D": {"growth": 0.001, "load_factor": 0.1}}))
    assert list(rank_candidates(scored).index) == ["BIG_SLOW", "MID", "SMALL_FAST"]
    assert list(rank_candidates(scored, ["MID", "SMALL_FAST"]).index) == ["MID", "SMALL_FAST"]
    assert rank_candidates(scored, ["D"]).empty
    assert rank_candidates(scored, ["NOPE"]).empty


def test_a_dip_in_the_latest_year_keeps_the_airport_but_adds_a_note():
    hot = {"load_factor": 0.9, "taxi_out_min": 40, "nas_delay_share": 0.4, "flights_per_runway_day": 300}
    scored = score_airports(frame({"BOS": {**hot, "growth": 0.023, "latest_year_growth": -0.016}, "X": {}}))
    assert scored.loc["BOS", "is_candidate"]
    assert scored.loc["BOS", "trend_note"] == (
        "Passengers fell 1.6% in the latest year, after growing 2.3% a year over three years")


def test_a_flattening_latest_year_keeps_the_airport_but_adds_a_note():
    hot = {"load_factor": 0.9, "taxi_out_min": 40, "nas_delay_share": 0.4, "flights_per_runway_day": 300}
    scored = score_airports(frame({"HVN": {**hot, "growth": 0.15, "latest_year_growth": 0.016}, "X": {}}))
    assert scored.loc["HVN", "is_candidate"]
    assert scored.loc["HVN", "trend_note"] == (
        "Growth slowed to 1.6% in the latest year, against 15.0% a year over three years")


def test_a_healthy_or_unknown_latest_year_has_no_note():
    scored = score_airports(frame({"A": {"growth": 0.05, "latest_year_growth": 0.04},
                                   "B": {"growth": 0.05, "latest_year_growth": None}}))
    assert scored.loc["A", "trend_note"] is None and scored.loc["B", "trend_note"] is None


def test_typical_values_are_medians_of_eligible_airports_only():
    scored = score_airports(frame({"A": {"taxi_out_min": 10}, "B": {"taxi_out_min": 20}, "C": {"taxi_out_min": 60},
                                   "S": {"passengers": 1_000, "taxi_out_min": 500}}))
    assert typical(scored)["taxi_out_min"] == 20
