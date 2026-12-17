import inspect
import json
from pathlib import Path

import pandas as pd
import pytest

from airport_agent import live
from airport_agent.live import LiveFeed
from airport_agent.tools import make_tools
from tests.helpers import airport, new_db, traffic

SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "opensky_states.json").read_text())

BASE = dict(country="US", passengers=2_000_000, passengers_year_ago=1_900_000, passengers_earlier=1_700_000,
            flights_per_year=20_000, flights_earlier=18_000, load_factor=0.6, taxi_out_min=10.0,
            nas_delay_share=0.02, growth=0.01, growth_before_latest=0.01, latest_year_growth=0.01,
            flight_growth=0.01, flights_per_runway_day=50.0, open_runways=2)
HOT = dict(load_factor=0.9, taxi_out_min=25.0, nas_delay_share=0.2, growth=0.06, growth_before_latest=0.06,
           latest_year_growth=0.06, flight_growth=0.05, flights_per_runway_day=300.0)

AIRPORTS = {  # code: (state, city, name, overrides)
    "BOS": ("MA", "Boston", "General Edward Lawrence Logan International Airport",
            {**HOT, "passengers": 42_000_000, "latest_year_growth": -0.016, "growth": 0.023, "open_runways": 5}),
    "PWM": ("ME", "Portland", "Portland International Jetport Airport", {**HOT, "growth": 0.05}),
    "PVD": ("RI", "Providence", "T F Green International Airport",
            {**HOT, "growth": 0.05, "taxi_out_min": float("nan")}),
    "BDL": ("CT", "Windsor Locks", "Bradley International Airport", {}),
    "LAX": ("CA", "Los Angeles", "Los Angeles International Airport", {"passengers": 70_000_000}),
    "SNA": ("CA", "Santa Ana", "John Wayne Airport-Orange County Airport", {"passengers": 11_000_000, "open_runways": 1}),
    "ANC": ("AK", "Anchorage", "Ted Stevens Anchorage International Airport", {"passengers": 5_000_000}),
    "SFO": ("CA", "San Francisco", "San Francisco International Airport", {**HOT, "passengers": 53_000_000}),
    "TNY": ("MA", "Tiny", "Tiny Field", {"passengers": 100_000}),
}


@pytest.fixture
def con():
    db = new_db()
    rows = {}
    for code, (state, city, name, overrides) in AIRPORTS.items():
        runways = overrides.get("open_runways", BASE["open_runways"])
        airport(db, code, state=state, city=city, name=name, runways=runways, lat=40.0 + len(rows), lon=-100.0)
        rows[code] = {"name": name, "city": city, "state": state, **BASE, **overrides}
    metrics = pd.DataFrame(rows).T.infer_objects()
    metrics.index.name = "code"
    metrics = metrics.reset_index()
    db.register("metrics", metrics)
    db.execute("create table airport_metrics as select * from metrics")
    db.execute("create table build_info(key varchar, value varchar)")
    db.execute("insert into build_info values ('data_through', '2026-09'), ('min_runway_ft', '5000')")
    traffic(db, "ANC", "SEA", cls="F", dep=900, dist=1400)
    traffic(db, "ANC", "ORD", cls="F", dep=100, dist=2800)
    traffic(db, "ANC", "ORD", cls="P", dep=1500, dist=2800)
    return db


@pytest.fixture
def requests_made(monkeypatch):
    log = []

    class Response:
        status_code = 200

        def json(self):
            return SAMPLE

    def fake_get(url, params=None, timeout=None):
        log.append(params)
        return Response()
    monkeypatch.setattr(live.requests, "get", fake_get)
    return log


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
    assert set(functions) == {"top_candidates", "compare_airports", "airport_profile", "route_mix_for", "current_activity"}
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
