import pytest

from airport_agent.airports import codes_in_region, resolve_code
from tests.helpers import airport, new_db, traffic


@pytest.fixture
def con():
    db = new_db()
    airport(db, "LAX", state="CA", city="Los Angeles", name="Los Angeles International Airport")
    airport(db, "SNA", state="CA", city="Santa Ana", name="John Wayne Airport-Orange County Airport")
    airport(db, "ORD", state="IL", city="Chicago", name="Chicago O'Hare International Airport")
    airport(db, "PDX", state="OR", city="Portland", name="Portland International Airport")
    airport(db, "PWM", state="ME", city="Portland", name="Portland International Jetport Airport")
    airport(db, "BOS", state="MA", city="Boston", name="General Edward Lawrence Logan International Airport")
    airport(db, "BDL", state="CT", city="Windsor Locks", name="Bradley International Airport")
    airport(db, "LHR", country="GB", state="ENG", city="London", name="London Heathrow Airport")
    traffic(db, "PDX", "LAX", pax=9000)
    traffic(db, "PWM", "LAX", pax=1000)
    return db


@pytest.mark.parametrize("text, expected", [
    ("SFO", None), ("LAX", "LAX"), ("lax", "LAX"), (" Lax ", "LAX"),
    ("la", "LAX"), ("LA", "LAX"), ("Los Angeles", "LAX"),
    ("Santa Ana", "SNA"), ("santa ana", "SNA"),
    ("O'Hare", "ORD"), ("Boston", "BOS"),
    ("XXX", None), ("", None), ("the moon", None)])
def test_resolve_code(con, text, expected):
    assert resolve_code(con, text) == expected


def test_a_name_shared_by_two_airports_resolves_to_the_busier_one(con):
    assert resolve_code(con, "Portland") == "PDX"


def test_the_alias_for_la_does_not_apply_when_that_airport_is_not_in_the_data():
    assert resolve_code(new_db(), "la") is None


def test_new_england_is_six_states(con):
    assert sorted(codes_in_region(con, "new_england")) == ["BDL", "BOS", "PWM"]


def test_a_state_code_in_any_case_and_us_wide(con):
    assert sorted(codes_in_region(con, "ca")) == ["LAX", "SNA"]
    assert "LHR" not in codes_in_region(con, "us") and "LAX" in codes_in_region(con, "US")


def test_an_unknown_region_is_an_error_that_lists_what_is_allowed(con):
    with pytest.raises(ValueError, match="new_england"):
        codes_in_region(con, "narnia")


BUSY = [
    ("DFW", "Dallas-Fort Worth", "Dallas Fort Worth International Airport", 40_000_000),
    ("DAL", "Dallas", "Dallas Love Field", 8_000_000),
    ("CVG", "Cincinnati / Covington", "Cincinnati Northern Kentucky International Airport", 4_000_000),
    ("LUK", "Cincinnati", "Cincinnati Municipal Airport Lunken Field", 1_700),
    ("BOS", "Boston", "General Edward Lawrence Logan International Airport", 20_000_000),
    ("LGU", "Logan", "Logan-Cache Airport", 1_400),
    ("LAS", "Las Vegas", "Harry Reid International Airport", 25_000_000),
    ("VGT", "Las Vegas", "North Las Vegas Airport", 40),
    ("HNL", "Honolulu, Oahu", "Daniel K Inouye International Airport", 10_000_000),
    ("PVD", "Providence/Warwick", "T F Green International Airport", 2_000_000),
    ("DCA", "Washington", "Ronald Reagan Washington National Airport", 11_000_000),
    ("BWI", "Baltimore", "Baltimore/Washington International Airport", 13_000_000)]


@pytest.mark.parametrize("text, expected", [
    ("Dallas", "DFW"), ("Fort Worth", "DFW"), ("Cincinnati", "CVG"), ("Logan", "BOS"), ("Vegas", "LAS"),
    ("Honolulu", "HNL"), ("Providence", "PVD"), ("Washington", "DCA")])
def test_a_city_name_means_the_airport_people_travel_through(text, expected):
    db = new_db()
    for code, city, name, pax in BUSY:
        airport(db, code, city=city, name=name)
        traffic(db, code, "XXX", months=[(2026, 9)], pax=pax)
    assert resolve_code(db, text) == expected
