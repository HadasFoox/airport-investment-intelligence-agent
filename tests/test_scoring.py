import math

import pandas as pd
import pytest

from airport_agent.scoring import partial_candidates, rank_candidates, score_airports, typical

BASE = dict(country="US", passengers=2_000_000, passengers_earlier=1_800_000, flights_per_year=20_000,
            flights_earlier=18_000, growth=0.03, growth_before_latest=0.03, latest_year_growth=0.03, flight_growth=0.03, load_factor=0.8,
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
    assert row.growth_projected == pytest.approx(1.05**5 - 1)
    assert row.extra_passengers_projected == pytest.approx(828_845, abs=1)
    assert row.extra_flights_projected == pytest.approx(10_000 * (1.1**5 - 1))


def test_small_airports_get_no_score_and_do_not_shift_anyone_elses_rank():
    rows = {"A": {"taxi_out_min": 10}, "B": {"taxi_out_min": 30},
            "S": {"passengers": 249_999, "taxi_out_min": 99}}
    scored = score_airports(frame(rows))
    assert (scored.loc["A", "rank_taxi_out_min"], scored.loc["B", "rank_taxi_out_min"]) == (0, 100)
    assert math.isnan(scored.loc["S", "airfield_score"]) and math.isnan(scored.loc["S", "terminal_score"])
    assert "250,000" in scored.loc["S", "no_score_reason"]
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


HOT = {"load_factor": 0.9, "taxi_out_min": 40, "nas_delay_share": 0.4, "flights_per_runway_day": 300}
COLD = {"growth": 0.001, "growth_before_latest": 0.001, "load_factor": 0.1}


def test_a_candidate_needs_both_scores_above_the_middle_and_growth():
    rows = {"BOTH": {**HOT, "growth": 0.05},
            "TERMINAL_ONLY": {"growth": 0.04, "load_factor": 0.85},
            "AIRFIELD_ONLY": {**HOT, "growth": 0.001, "load_factor": 0.1},
            "NO_GROWTH": {**HOT, "growth": 0.0},
            "LOW": {**COLD}}
    scored = score_airports(frame(rows))
    assert scored.loc["BOTH", "airfield_score"] > 50 and scored.loc["BOTH", "terminal_score"] > 50
    assert list(scored.is_candidate) == [True, False, False, False, False]


def test_both_scores_exactly_in_the_middle_is_not_a_candidate():
    assert not score_airports(frame({"A": {}})).loc["A", "is_candidate"]


def test_candidates_are_ordered_by_extra_passengers_and_can_be_limited_to_some_airports():
    scored = score_airports(frame({
        "SMALL_FAST": {**HOT, "passengers": 600_000, "growth": 0.20},   # +149% but only ~0.9M extra
        "BIG_SLOW": {**HOT, "passengers": 40_000_000, "growth": 0.10},  # ~24M extra
        "MID": {**HOT, "passengers": 2_000_000, "growth": 0.15},        # +101% and ~2.0M extra
        "D1": {**COLD}, "D2": {**COLD}, "D3": {**COLD}}))
    assert list(rank_candidates(scored).index) == ["BIG_SLOW", "MID", "SMALL_FAST"]
    assert list(rank_candidates(scored, ["MID", "SMALL_FAST"]).index) == ["MID", "SMALL_FAST"]
    assert rank_candidates(scored, ["D1"]).empty
    assert rank_candidates(scored, ["NOPE"]).empty


def test_airports_missing_a_score_are_listed_separately_not_as_candidates():
    scored = score_airports(frame({
        "FULL": {**HOT, "growth": 0.10},
        "PARTIAL": {"taxi_out_min": None, "growth": 0.09, "load_factor": 0.9, "passengers": 3_000_000},
        "WEAK": {"taxi_out_min": None, **COLD},
        "SMALL": {"taxi_out_min": None, "growth": 0.2, "load_factor": 0.9, "passengers": 100_000},
        "LOW": {**COLD}}))
    assert list(rank_candidates(scored).index) == ["FULL"]
    partial = partial_candidates(scored)
    assert list(partial.index) == ["PARTIAL"]
    assert "taxi-out time" in partial.loc["PARTIAL", "no_score_reason"]
    assert list(partial_candidates(scored, ["FULL", "WEAK"]).index) == []


def test_a_dip_in_the_latest_year_keeps_the_airport_but_adds_a_note():
    scored = score_airports(frame({"BOS": {**HOT, "growth": 0.023, "latest_year_growth": -0.016},
                                   "X": {**COLD}}))
    assert scored.loc["BOS", "is_candidate"]
    assert scored.loc["BOS", "trend_note"] == (
        "Passengers fell 1.6% in the latest year, after growing 2.3% a year over three years")


def test_a_flattening_latest_year_keeps_the_airport_but_adds_a_note():
    scored = score_airports(frame({"HVN": {**HOT, "growth": 0.15, "latest_year_growth": 0.016},
                                   "X": {**COLD}}))
    assert scored.loc["HVN", "is_candidate"]
    assert scored.loc["HVN", "trend_note"] == (
        "Growth slowed to 1.6% in the latest year, against 15.0% a year over three years")


def test_a_sharp_jump_is_flagged_and_the_projection_keeps_the_actual_three_year_rate():
    scored = score_airports(frame({"CAK": {**HOT, "passengers": 1_000_000, "growth": 0.22,
                                           "growth_before_latest": 0.10, "latest_year_growth": 0.50},
                                   "X": {**COLD}}))
    assert scored.loc["CAK", "trend_note"] == (
        "Growth jumped to 50.0% in the latest year, against 10.0% a year on average over the two years before; "
        "the score and the projection use the full three-year rate of 22.0%")
    assert scored.loc["CAK", "growth_projected"] == pytest.approx(1.22**5 - 1)


@pytest.mark.parametrize("latest, before", [(0.12, 0.10), (0.03, 0.01), (0.04, 0.03)])
def test_a_modest_rise_is_not_a_jump(latest, before):
    row = score_airports(frame({"A": {"growth": before,
                                      "growth_before_latest": before, "latest_year_growth": latest}})).loc["A"]
    assert row.trend_note is None


def test_a_healthy_or_unknown_latest_year_has_no_note():
    scored = score_airports(frame({"A": {"growth": 0.05, "latest_year_growth": 0.04},
                                   "B": {"growth": 0.05, "latest_year_growth": None}}))
    assert scored.loc["A", "trend_note"] is None and scored.loc["B", "trend_note"] is None


def test_typical_values_are_medians_of_eligible_airports_only():
    scored = score_airports(frame({"A": {"taxi_out_min": 10}, "B": {"taxi_out_min": 20}, "C": {"taxi_out_min": 60},
                                   "S": {"passengers": 1_000, "taxi_out_min": 500}}))
    assert typical(scored)["taxi_out_min"] == 20


def test_weights_can_be_chosen_for_one_conversation_without_touching_the_defaults():
    rows = {"A": {"taxi_out_min": 10, "nas_delay_share": 0.3}, "B": {"taxi_out_min": 20, "nas_delay_share": 0.2},
            "C": {"taxi_out_min": 30, "nas_delay_share": 0.1}}
    taxi_only = {"taxi_out_min": 1.0, "nas_delay_share": 0.0, "flights_per_runway_day": 0.0}
    custom = score_airports(frame(rows), airfield_weights=taxi_only)
    default = score_airports(frame(rows))
    assert list(custom.airfield_score) == [0, 50, 100]
    assert list(default.airfield_score) != [0, 50, 100]


@pytest.mark.parametrize("weights", [
    {"taxi_out_min": 0.5, "nas_delay_share": 0.4, "flights_per_runway_day": 0.3},   # adds to 1.2
    {"taxi_out_min": 1.0},                                                          # ingredients missing
    {"taxi_out_min": 1.1, "nas_delay_share": -0.1, "flights_per_runway_day": 0.0},  # negative
])
def test_weights_that_do_not_add_up_are_refused(weights):
    with pytest.raises(ValueError, match="weights"):
        score_airports(frame({"A": {}}), airfield_weights=weights)


def test_the_projection_length_comes_from_the_settings(monkeypatch):
    monkeypatch.setattr("airport_agent.scoring.PROJECTION_YEARS", 3)
    row = score_airports(frame({"A": {"growth": 0.05}})).loc["A"]
    assert row.growth_projected == pytest.approx(1.05**3 - 1)


def test_the_candidate_score_threshold_comes_from_the_settings(monkeypatch):
    rows = {"BOTH": {**HOT, "growth": 0.05}, "LOW": {**COLD}}
    assert score_airports(frame(rows)).loc["BOTH", "is_candidate"]
    monkeypatch.setattr("airport_agent.scoring.CANDIDATE_MIN_SCORE", 100)
    assert not score_airports(frame(rows)).loc["BOTH", "is_candidate"]


def _missing(*names):
    return {name: None for name in names}


def test_an_airport_missing_more_than_the_allowed_sources_is_never_listed():
    scored = score_airports(frame({
        "FULL": {**HOT, "growth": 0.10},
        "ONE_MISSING": {**_missing("taxi_out_min"), "growth": 0.09, "load_factor": 0.9},
        "TWO_MISSING": {**_missing("taxi_out_min", "load_factor"), "growth": 0.09},
        "LOW": {**COLD}}))
    assert list(partial_candidates(scored).index) == ["ONE_MISSING"]


def test_a_listed_airport_needs_the_scores_it_has_to_be_high():
    scored = score_airports(frame({
        "FULL": {**HOT, "growth": 0.10},
        "HIGH": {**_missing("taxi_out_min"), "growth": 0.09, "load_factor": 0.9},
        "LOW_SCORE": {**_missing("taxi_out_min"), "growth": 0.002, "load_factor": 0.2},
        "COLD": {**COLD}}))
    assert list(partial_candidates(scored).index) == ["HIGH"]


def test_a_listed_airport_must_rank_among_the_results_being_shown():
    rows = {f"BIG{i}": {**HOT, "passengers": 50_000_000 - i * 1_000_000, "growth": 0.10} for i in range(3)}
    rows["SMALL_GAP"] = {**_missing("taxi_out_min"), "growth": 0.10, "load_factor": 0.9, "passengers": 600_000}
    rows["BIG_GAP"] = {**_missing("taxi_out_min"), "growth": 0.10, "load_factor": 0.9, "passengers": 90_000_000}
    rows["LOW"] = {**COLD}
    scored = score_airports(frame(rows))
    assert len(rank_candidates(scored)) == 3
    assert list(partial_candidates(scored, limit=3).index) == ["BIG_GAP"]       # SMALL_GAP would not make the top 3
    assert set(partial_candidates(scored, limit=5).index) == {"BIG_GAP", "SMALL_GAP"}  # fewer than 5 candidates: any size


def test_the_two_figures_from_the_on_time_data_count_as_one_missing_source():
    scored = score_airports(frame({
        "FULL": {**HOT, "growth": 0.10},
        "NO_ON_TIME": {**_missing("taxi_out_min", "nas_delay_share"), "growth": 0.09, "load_factor": 0.9},
        "LOW": {**COLD}}))
    assert list(partial_candidates(scored).index) == ["NO_ON_TIME"]
