import inspect
import json

import pytest

from airport_agent import live
from airport_agent.live import LiveFeed
from airport_agent.tools import make_tools

@pytest.fixture
def tools(con, requests_made):
    evidence = []
    functions = {fn.__name__: fn for fn in make_tools(con, evidence, LiveFeed())}
    return functions, evidence


def call(fn, *args, **kwargs):
    text = fn(*args, **kwargs)
    assert "NaN" not in text
    return json.loads(text)


def codes_of(figures):
    return [row["airport"] for row in figures if row.get("airport") not in (None, "Typical airport")]


def test_five_plain_typed_tools_with_documented_arguments(tools):
    functions, _ = tools
    assert set(functions) == {"top_candidates", "rank_airports", "compare_airports", "airport_profile", "route_mix_for",
                              "current_activity"}
    for fn in functions.values():
        assert "Args:" in fn.__doc__
        assert all(p.annotation is not inspect.Parameter.empty for p in inspect.signature(fn).parameters.values())


def test_top_candidates_lists_the_candidates_best_first_with_the_typical_airport(tools):
    functions, evidence = tools
    result = call(functions["top_candidates"], "new_england")
    assert codes_of(result["figures"]) == ["BOS", "PWM"]
    assert result["figures"][-1]["airport"] == "Typical airport"
    assert result["period"].startswith("Data through September 2026")
    assert len(evidence) == 1 and set(evidence[0]) >= {"title", "figures", "sources", "period", "caveats"}
    assert evidence[0]["figures"] == result["figures"]


def test_a_dip_in_the_latest_year_is_shown_as_a_note(tools):
    functions, _ = tools
    boston = call(functions["top_candidates"], "new_england")["figures"][0]
    assert boston["airport"] == "BOS" and "fell" in boston["Note"]


def test_an_incomplete_airport_is_listed_separately_when_it_is_relevant(tools):
    functions, _ = tools
    result = call(functions["top_candidates"], "new_england")
    assert codes_of(result["also_worth_checking"]) == ["PVD"]
    assert "taxi-out" in result["also_worth_checking"][0]["Why there is no airfield score"]
    assert "PVD" not in codes_of(result["figures"])


def test_the_incomplete_list_is_empty_when_none_qualifies(tools):
    functions, _ = tools
    assert call(functions["top_candidates"], "new_england", 1)["also_worth_checking"] == []
    assert call(functions["top_candidates"], "ct")["also_worth_checking"] == []


def test_limit_caps_the_candidates(tools):
    functions, _ = tools
    assert codes_of(call(functions["top_candidates"], "new_england", 1)["figures"]) == ["BOS"]


def test_a_region_with_no_airports_says_so_without_looking_up_live_data(tools, requests_made):
    functions, evidence = tools
    result = call(functions["top_candidates"], "wy")
    assert result["figures"] == [] and result["caveats"]
    assert requests_made == []


def test_no_qualifying_airport_gives_no_figures_and_a_reason(tools):
    functions, _ = tools
    result = call(functions["top_candidates"], "ct")
    assert result["figures"] == [] and any("no airport" in c.lower() for c in result["caveats"])


def test_an_unknown_region_returns_an_error_that_lists_the_options(tools):
    functions, evidence = tools
    result = call(functions["top_candidates"], "narnia")
    assert "new_england" in result["error"] and evidence == []


def test_compare_airports_accepts_names_and_flags_the_airport_with_legal_limits(tools):
    functions, _ = tools
    result = call(functions["compare_airports"], ["LAX", "santa ana"])
    assert codes_of(result["figures"]) == ["LAX", "SNA"]
    sna = [c for c in result["caveats"] if c.startswith("SNA")]
    assert len(sna) == 1 and not any(c.startswith("LAX") for c in result["caveats"])
    assert not any(ch.isdigit() for ch in sna[0])


def test_compare_airports_names_the_ones_it_could_not_find(tools):
    functions, _ = tools
    result = call(functions["compare_airports"], ["LAX", "the moon"])
    assert codes_of(result["figures"]) == ["LAX"] and result["not_found"] == ["the moon"]


def test_compare_airports_with_nothing_found_is_an_error(tools):
    functions, evidence = tools
    assert "error" in call(functions["compare_airports"], ["the moon"]) and evidence == []


def test_an_unscored_airport_shows_the_reason_and_no_zero_score(tools):
    functions, _ = tools
    row = call(functions["airport_profile"], "TNY")["figures"][0]
    assert "not scored" in row["Why there is no score"]
    assert not any("score" in key.lower() and key != "Why there is no score" for key in row)


def test_an_airport_missing_one_ingredient_has_only_the_other_score(tools):
    functions, _ = tools
    row = call(functions["airport_profile"], "PVD")["figures"][0]
    assert "Airfield pressure score (0-100)" not in row and "Terminal pressure score (0-100)" in row
    assert "taxi-out" in row["Why there is no airfield score"]


def test_an_unknown_airport_is_an_error(tools):
    functions, evidence = tools
    assert "error" in call(functions["airport_profile"], "XXX") and evidence == []


def test_route_mix_separates_passenger_flights_from_all_flights(tools):
    functions, _ = tools
    row = call(functions["route_mix_for"], "ANC")["figures"][0]
    assert row["Long-haul share of passenger flights"] == "10.0%"     # 100 of 1,000
    assert row["Long-haul share of all flights"] == "64.0%"           # 1,600 of 2,500 (cargo included)
    assert row["Long haul means"] == "more than 2,500 miles"


def test_live_conditions_come_with_every_answer_that_names_airports(tools):
    functions, _ = tools
    result = call(functions["compare_airports"], ["LAX", "SNA"])
    assert result["right_now"]["LAX"]["aircraft"] == 8 and result["right_now"]["SNA"]["on_ground"] == 6


def test_live_data_is_fetched_once_per_airport_per_conversation(tools, requests_made):
    functions, _ = tools
    call(functions["compare_airports"], ["LAX", "SNA"])
    assert len(requests_made) == 2
    call(functions["airport_profile"], "LAX")
    call(functions["current_activity"], "SNA")
    assert len(requests_made) == 2
    call(functions["airport_profile"], "BOS")
    assert len(requests_made) == 3


def test_candidates_carry_live_conditions_but_the_incomplete_list_does_not(tools, requests_made):
    functions, _ = tools
    result = call(functions["top_candidates"], "new_england")
    assert set(result["right_now"]) == {"BOS", "PWM"} and len(requests_made) == 2


def test_the_live_box_is_kept_in_the_evidence_for_the_panel(tools):
    functions, evidence = tools
    call(functions["current_activity"], "SFO")
    assert evidence[0]["right_now"]["SFO"]["available"] is True


def test_when_live_data_is_down_the_answer_still_arrives(con, monkeypatch):
    def broken(*a, **k):
        raise live.requests.ConnectionError("down")
    monkeypatch.setattr(live.requests, "get", broken)
    evidence = []
    tool = {fn.__name__: fn for fn in make_tools(con, evidence, LiveFeed())}["airport_profile"]
    result = call(tool, "BOS")
    assert result["figures"][0]["airport"] == "BOS"
    assert result["right_now"]["BOS"] == {"available": False, "note": "live data unavailable"}


def test_custom_weights_change_the_scores_for_that_conversation(con, requests_made):
    default = {f.__name__: f for f in make_tools(con, [], LiveFeed())}
    custom = {f.__name__: f for f in make_tools(con, [], LiveFeed(), airfield_weights={
        "taxi_out_min": 1.0, "nas_delay_share": 0.0, "flights_per_runway_day": 0.0})}
    key = "Airfield pressure score (0-100)"
    assert call(default["airport_profile"], "BOS")["figures"][0][key] != call(custom["airport_profile"], "BOS")["figures"][0][key]


def test_a_single_airport_lookup_is_tried_once_when_live_data_is_down(con, monkeypatch):
    attempts = []

    def broken(*a, **k):
        attempts.append(1)
        raise live.requests.Timeout("slow")
    monkeypatch.setattr(live.requests, "get", broken)
    tool = {fn.__name__: fn for fn in make_tools(con, [], LiveFeed())}["current_activity"]
    result = call(tool, "SFO")
    assert len(attempts) == 1
    assert result["period"] == "Live data unavailable" and result["right_now"]["SFO"]["available"] is False


@pytest.mark.parametrize("region, shown", [("new_england", "New England"), ("us", "the US"), ("ct", "CT")])
def test_the_region_is_named_as_a_person_would_say_it(tools, region, shown):
    functions, _ = tools
    result = call(functions["top_candidates"], region)
    assert result["title"].endswith(shown) and not any("new_england" in c for c in result["caveats"])


def test_route_figures_older_than_the_rest_say_so(con, tools):
    functions, _ = tools
    record = call(functions["route_mix_for"], "ANC")
    assert not any("older" in c for c in record["caveats"])
    con.execute("insert into build_info values ('routes_through', '2026-06')")
    record = call(functions["route_mix_for"], "ANC")
    assert record["period"] == "Route figures through June 2026 (latest 12 months)"
    assert any("older than the rest" in c and "June 2026" in c for c in record["caveats"])


def test_the_sources_shown_are_the_ones_the_data_comes_from(tools):
    functions, evidence = tools
    call(functions["airport_profile"], "BOS")
    listed = " ".join(evidence[-1]["sources"])
    assert "FAA" in listed and "OurAirports" not in listed.split("Runways")[1]


def test_airports_can_be_ranked_by_one_figure(tools):
    functions, evidence = tools
    record = call(functions["rank_airports"], "departing_passengers", "us", "highest", 3)
    assert [r["airport"] for r in record["figures"]] == ["LAX", "SFO", "BOS", "Typical airport"]
    assert record["figures"][0]["Departing passengers a year"] == "70,000,000"
    assert any("not a recommendation" in c for c in record["caveats"]) and evidence


def test_a_ranking_can_be_lowest_first_and_leaves_out_small_airports(tools):
    functions, _ = tools
    record = call(functions["rank_airports"], "departing_passengers", "new_england", "lowest", 10)
    codes = [r["airport"] for r in record["figures"]]
    assert "TNY" not in codes and codes[0] != "BOS" and codes[-2] == "BOS"


def test_a_ranking_says_how_many_airports_lack_the_figure(tools):
    functions, _ = tools
    record = call(functions["rank_airports"], "taxi_out_time", "new_england")
    assert "PVD" not in [r["airport"] for r in record["figures"]]
    assert any("1 airport" in c and "left out" in c for c in record["caveats"])


@pytest.mark.parametrize("arguments", [("beauty", "us"), ("growth", "narnia"), ("growth", "us", "sideways")])
def test_a_ranking_it_cannot_do_is_an_error_not_a_guess(tools, arguments):
    functions, evidence = tools
    assert "error" in call(functions["rank_airports"], *arguments) and evidence == []


def test_the_weights_can_be_changed_for_one_question(tools):
    functions, _ = tools
    standard = call(functions["top_candidates"], "new_england")
    changed = call(functions["top_candidates"], "new_england", 5, 100)
    again = call(functions["top_candidates"], "new_england")
    assert "your weights" in changed["title"] and "your weights" not in again["title"]
    assert any("passenger growth 100%" in c and "seats filled 0%" in c for c in changed["caveats"])
    assert again["figures"] == standard["figures"] != changed["figures"]


@pytest.mark.parametrize("weights", [{"growth_percent": 120}, {"taxi_out_percent": 50},
                                     {"taxi_out_percent": 50, "delay_percent": 50, "runway_use_percent": 50}])
def test_weights_that_make_no_sense_are_an_error(tools, weights):
    functions, evidence = tools
    assert "error" in json.loads(functions["top_candidates"]("us", **weights)) and evidence == []


def test_changed_weights_say_who_became_or_stopped_being_a_candidate(tools):
    functions, _ = tools
    standard = [r["airport"] for r in call(functions["top_candidates"], "us", 10)["figures"][:-1]]
    changed = call(functions["top_candidates"], "us", 10, 100)
    new = [r["airport"] for r in changed["figures"][:-1]]
    note = next(c for c in changed["caveats"] if c.startswith("Against the standard weights"))
    for code in set(standard) ^ set(new):
        assert code in note
