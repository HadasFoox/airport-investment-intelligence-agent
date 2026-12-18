"""Fixtures shared by the tool and agent tests: a small database of airports and a fake OpenSky."""
import json
from pathlib import Path

import pandas as pd
import pytest

from airport_agent import live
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
    db.execute("insert into build_info values ('data_through', '2026-09'), ('min_runway_ft', '5000'), ('traffic_source', 'bts_api')")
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
