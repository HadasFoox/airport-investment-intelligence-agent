import json
from pathlib import Path

import pytest
import requests

from airport_agent import live
from airport_agent.live import LiveFeed

SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "opensky_states.json").read_text())
SFO = {"SFO": (37.62, -122.38)}


class FakeResponse:
    def __init__(self, payload=None, status=200, bad_json=False):
        self.payload, self.status_code, self.bad_json = payload, status, bad_json

    def json(self):
        if self.bad_json:
            raise ValueError("not json")
        return self.payload


@pytest.fixture
def calls(monkeypatch):
    log = []

    def fake_get(url, params=None, timeout=None):
        log.append({"url": url, "params": params, "timeout": timeout})
        return FakeResponse(SAMPLE)
    monkeypatch.setattr(live.requests, "get", fake_get)
    return log


def test_counts_aircraft_on_the_ground_and_in_the_air(calls):
    result = LiveFeed().status(SFO)["SFO"]
    assert result["available"] is True
    assert (result["aircraft"], result["on_ground"], result["airborne"]) == (8, 6, 2)
    assert result["as_of"].endswith("UTC")


def test_the_request_searches_a_box_around_the_airport(calls):
    LiveFeed().status(SFO)
    sent = calls[0]
    assert sent["url"].endswith("/api/states/all") and sent["timeout"] == 5
    assert sent["params"] == {"lamin": pytest.approx(37.37), "lamax": pytest.approx(37.87),
                              "lomin": pytest.approx(-122.63), "lomax": pytest.approx(-122.13)}


def test_no_aircraft_reported_is_zero_not_unavailable(monkeypatch):
    monkeypatch.setattr(live.requests, "get", lambda *a, **k: FakeResponse({"time": 1797507618, "states": None}))
    result = LiveFeed().status(SFO)["SFO"]
    assert result["available"] is True and result["aircraft"] == 0


def test_each_airport_costs_one_request_and_a_repeat_costs_none(calls):
    feed = LiveFeed()
    places = {"SFO": (37.62, -122.38), "LAX": (33.94, -118.41), "BOS": (42.36, -71.01)}
    feed.status(places)
    assert len(calls) == 3
    feed.status({"SFO": places["SFO"]})
    assert len(calls) == 3
    feed.status({**places, "SNA": (33.68, -117.87)})
    assert len(calls) == 4


def test_data_older_than_the_limit_is_fetched_again(calls):
    now = [1000.0]
    feed = LiveFeed(max_age_minutes=30, clock=lambda: now[0])
    feed.status(SFO)
    now[0] += 29 * 60
    feed.status(SFO)
    assert len(calls) == 1
    now[0] += 2 * 60
    feed.status(SFO)
    assert len(calls) == 2


def test_each_conversation_has_its_own_cache(calls):
    LiveFeed().status(SFO)
    LiveFeed().status(SFO)
    assert len(calls) == 2


@pytest.mark.parametrize("failure", [
    requests.Timeout("slow"), requests.ConnectionError("down"),
    FakeResponse(status=403), FakeResponse(status=429), FakeResponse(status=500),
    FakeResponse(bad_json=True), FakeResponse({"unexpected": 1})])
def test_a_failure_makes_that_airport_unavailable_and_is_not_cached(monkeypatch, failure):
    attempts = []

    def fake_get(*a, **k):
        attempts.append(1)
        if isinstance(failure, Exception):
            raise failure
        return failure
    monkeypatch.setattr(live.requests, "get", fake_get)
    feed = LiveFeed()
    result = feed.status(SFO)["SFO"]
    assert result["available"] is False and result["aircraft"] is None
    feed.status(SFO)
    assert len(attempts) == 2  # a failure is retried on the next question


def test_one_failing_airport_does_not_hide_the_others(monkeypatch):
    def fake_get(url, params=None, timeout=None):
        if params["lamin"] < 35:
            raise requests.Timeout("slow")
        return FakeResponse(SAMPLE)
    monkeypatch.setattr(live.requests, "get", fake_get)
    result = LiveFeed().status({"SFO": (37.62, -122.38), "LAX": (33.94, -118.41)})
    assert result["SFO"]["available"] is True and result["LAX"]["available"] is False


@pytest.mark.parametrize("failure", [requests.Timeout("slow"), FakeResponse(status=429), FakeResponse(status=403)])
def test_after_a_connection_or_quota_failure_the_rest_of_the_lookup_is_not_attempted(monkeypatch, failure):
    attempts = []

    def fake_get(*a, **k):
        attempts.append(1)
        if isinstance(failure, Exception):
            raise failure
        return failure
    monkeypatch.setattr(live.requests, "get", fake_get)
    places = {"SFO": (37.62, -122.38), "LAX": (33.94, -118.41), "BOS": (42.36, -71.01)}
    result = LiveFeed().status(places)
    assert len(attempts) == 1
    assert all(not value["available"] for value in result.values()) and set(result) == set(places)
