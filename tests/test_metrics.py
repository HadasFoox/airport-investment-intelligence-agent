import math

import pytest

from airport_agent.metrics import airport_metrics, latest_window, route_mix
from tests.helpers import EARLIER, LATEST, YEAR_AGO, airport, new_db, ontime, traffic


@pytest.fixture
def con():
    db = new_db()
    airport(db, "AAA", runways=2)
    airport(db, "BBB", runways=1)
    return db


def test_latest_window_is_the_newest_month_in_the_traffic_data(con):
    traffic(con, "AAA", "BBB")
    assert latest_window(con) == (2026, 9)


def test_passengers_are_those_departing_from_the_airport(con):
    traffic(con, "AAA", "BBB", pax=800)
    traffic(con, "BBB", "AAA", pax=500)
    assert airport_metrics(con).loc["AAA", "passengers"] == 800 * 12


def _three_years(con, earlier, year_ago, latest):
    traffic(con, "AAA", "BBB", months=[EARLIER[-1]], pax=earlier)
    traffic(con, "AAA", "BBB", months=[YEAR_AGO[-1]], pax=year_ago)
    traffic(con, "AAA", "BBB", months=[LATEST[-1]], pax=latest)
    return airport_metrics(con).loc["AAA"]


def test_growth_is_the_yearly_rate_over_three_years(con):
    row = _three_years(con, 1_000_000, 1_102_500, 1_157_625)   # +5% a year, three years running
    assert row.growth == pytest.approx(0.05)


def test_no_earlier_traffic_means_no_growth(con):
    traffic(con, "AAA", "BBB")
    assert math.isnan(airport_metrics(con).loc["AAA", "growth"])


def test_flights_per_runway_day_counts_departures_of_all_classes(con):
    traffic(con, "AAA", "BBB", months=[LATEST[0]], dep=600)
    traffic(con, "AAA", "BBB", months=[LATEST[1]], dep=130, cls="G", seats=0, pax=0)
    traffic(con, "BBB", "AAA", months=[LATEST[0]], dep=999)
    row = airport_metrics(con).loc["AAA"]
    assert row.flights_per_year == 730
    assert row.flights_per_runway_day == pytest.approx(1.0)  # 730 / 365 days / 2 runways


def test_an_airport_without_a_counted_runway_has_no_per_runway_figure(con):
    airport(con, "CCC", runways=0)
    traffic(con, "CCC", "BBB")
    assert math.isnan(airport_metrics(con).loc["CCC", "flights_per_runway_day"])


def test_load_factor_uses_departing_flights_with_seats(con):
    traffic(con, "AAA", "BBB", pax=800, seats=1000)
    traffic(con, "AAA", "BBB", cls="G", pax=0, seats=0)
    traffic(con, "BBB", "AAA", pax=100, seats=1000)
    assert airport_metrics(con).loc["AAA", "load_factor"] == pytest.approx(0.8)


def test_delay_share_is_by_arrival_airport_and_taxi_time_by_departure_airport(con):
    traffic(con, "AAA", "BBB")
    ontime(con, "BBB", arrivals=10, nas_late=2, taxi_total=300, taxi_flights=10)
    row = airport_metrics(con).loc["BBB"]
    assert row.nas_delay_share == pytest.approx(0.2)
    assert row.taxi_out_min == pytest.approx(30.0)


def test_no_on_time_rows_means_no_taxi_figure(con):
    traffic(con, "AAA", "BBB")
    assert math.isnan(airport_metrics(con).loc["AAA", "taxi_out_min"])


def test_route_mix_splits_passenger_and_all_flights(con):
    airport(con, "LHR", country="GB")
    airport(con, "CCC")
    traffic(con, "AAA", "CCC", months=[LATEST[0]], dep=60, dist=2500)   # exactly 2500: not long haul
    traffic(con, "AAA", "LHR", months=[LATEST[0]], dep=40, dist=3500)   # long haul and international
    traffic(con, "AAA", "CCC", months=[LATEST[0]], dep=100, dist=2600, cls="G", seats=0, pax=0)
    mix = route_mix(con, "AAA")
    assert mix["passenger_flights"] == {"departures": 100, "long_haul_share": 0.4, "international_share": 0.4}
    assert mix["all_flights"] == {"departures": 200, "long_haul_share": 0.7, "international_share": 0.2}


def test_route_mix_for_an_airport_with_no_departures_has_no_shares(con):
    assert route_mix(con, "AAA")["all_flights"] == {
        "departures": 0, "long_haul_share": None, "international_share": None}


def test_latest_year_growth_compares_with_the_year_before(con):
    traffic(con, "AAA", "BBB", months=[LATEST[-1]], pax=1_100_000)
    traffic(con, "AAA", "BBB", months=[YEAR_AGO[-1]], pax=1_000_000)
    assert airport_metrics(con).loc["AAA", "latest_year_growth"] == pytest.approx(0.10)


def test_no_traffic_a_year_ago_means_no_latest_year_growth(con):
    traffic(con, "AAA", "BBB")
    assert math.isnan(airport_metrics(con).loc["AAA", "latest_year_growth"])


def test_a_surge_in_the_latest_year_stays_in_the_growth_rate_and_the_earlier_rate_is_kept_for_the_warning(con):
    row = _three_years(con, 1_000_000, 1_210_000, 1_815_000)   # +10% a year, then +50%
    assert row.growth == pytest.approx(1.815 ** (1 / 3) - 1)
    assert row.growth_before_latest == pytest.approx(0.10)
    assert row.latest_year_growth == pytest.approx(0.50)


def test_a_dip_in_the_latest_year_stays_in_the_growth_rate(con):
    row = _three_years(con, 1_000_000, 1_210_000, 1_100_000)   # +10% a year, then -9%
    assert row.growth == pytest.approx(1.1 ** (1 / 3) - 1)


def test_flights_to_us_territories_are_not_international(con):
    airport(con, "SJU", country="PR")
    airport(con, "LHR", country="GB")
    traffic(con, "AAA", "SJU", months=[LATEST[0]], dep=60)
    traffic(con, "AAA", "LHR", months=[LATEST[0]], dep=40)
    assert route_mix(con, "AAA")["all_flights"]["international_share"] == 0.4
