import zipfile

import duckdb
import pandas as pd
import pytest

from airport_agent.load import build_database
from airport_agent.metrics import StaleDatabase, airport_metrics, build_info, stored_metrics

LATEST = [(2025, m) for m in range(9, 13)] + [(2026, m) for m in range(1, 9)]
YEAR_AGO = [(year - 1, month) for year, month in LATEST]
EARLIER = [(year - 3, month) for year, month in LATEST]


def airport_rows():
    base = {"type": "large_airport", "iso_country": "US", "iso_region": "US-MA",
            "municipality": "Boston", "latitude_deg": 42.4, "longitude_deg": -71.0,
            "scheduled_service": "yes"}
    return [
        {**base, "ident": "KAAA", "iata_code": "AAA", "name": "Alpha"},
        {**base, "ident": "KBBB", "iata_code": "BBB", "name": "Beta"},
    ]


def runway(ident, length, closed=0, le_ident="09"):
    return {"airport_ident": ident, "length_ft": length, "closed": closed, "le_ident": le_ident}


def t100_rows(months):
    return [{"YEAR": y, "MONTH": m, "ORIGIN": "AAA", "DEST": "BBB", "CLASS": "F",
             "DEPARTURES_PERFORMED": 10, "SEATS": 1000, "PASSENGERS": 800, "DISTANCE": 300}
            for y, m in months]


def flight(month_year, late=0, nas=None, taxi=10, cancelled=0):
    year, month = month_year
    return {"Year": year, "Month": month, "Origin": "AAA", "Dest": "BBB",
            "TaxiOut": None if cancelled else taxi, "ArrDel15": None if cancelled else late,
            "NASDelay": nas, "Cancelled": cancelled}


def write_raw(raw, *, runways=None, t100=None, ontime=None):
    (raw / "t100").mkdir(parents=True)
    (raw / "ontime").mkdir()
    pd.DataFrame(airport_rows()).to_csv(raw / "airports.csv", index=False)
    pd.DataFrame(runways or [runway("KAAA", 9000)]).to_csv(raw / "runways.csv", index=False)
    t100 = t100 if t100 is not None else t100_rows(EARLIER + YEAR_AGO + LATEST)
    pd.DataFrame(t100).to_csv(raw / "t100" / "t100.csv", index=False)
    flights = pd.DataFrame(ontime or [flight(m) for m in LATEST])
    # BTS ships one zip per month holding the CSV and a readme page.
    with zipfile.ZipFile(raw / "ontime" / "ontime.zip", "w") as archive:
        archive.writestr("flights.csv", flights.to_csv(index=False))
        archive.writestr("readme.html", "<html></html>")


def build(tmp_path, **kwargs):
    write_raw(tmp_path / "raw", **kwargs)
    build_database(tmp_path / "raw", tmp_path / "db.duckdb")
    return duckdb.connect(str(tmp_path / "db.duckdb"), read_only=True)


def test_open_runways(tmp_path):
    runways = [runway("KAAA", 9000), runway("KAAA", 5000), runway("KAAA", 9000, closed=1),
               runway("KAAA", 9000, le_ident="H1"), runway("KAAA", 2886)]
    con = build(tmp_path, runways=runways)
    assert con.execute("select open_runways from airports where code='AAA'").fetchone() == (2,)
    assert con.execute("select state from airports where code='AAA'").fetchone() == ("MA",)


def test_ontime_totals(tmp_path):
    first = LATEST[0]
    flights = ([flight(first, late=1, nas=20)] * 2 + [flight(first)] * 8
               + [flight(first, cancelled=1)] + [flight(m) for m in LATEST[1:]])
    con = build(tmp_path, ontime=flights)
    where = f"year={first[0]} and month={first[1]}"
    assert con.execute(
        f"select arrivals, nas_late_arrivals from ontime where airport='BBB' and {where}"
    ).fetchone() == (10, 2)
    assert con.execute(
        f"select taxi_out_total, taxi_out_flights from ontime where airport='AAA' and {where}"
    ).fetchone() == (100, 10)


def test_traffic_is_summed_and_limited_to_the_three_windows(tmp_path):
    outside = t100_rows([(2024, 1)])
    second_carrier = t100_rows([LATEST[0]])
    con = build(tmp_path, t100=t100_rows(EARLIER + YEAR_AGO + LATEST) + outside + second_carrier)
    assert con.execute("select count(*) from segments").fetchone() == (36,)
    assert con.execute(
        "select departures, passengers from segments where year=2025 and month=9"
    ).fetchone() == (20, 1600)


@pytest.mark.parametrize("missing", [EARLIER[3], YEAR_AGO[3], LATEST[3]])
def test_missing_month_is_an_error(tmp_path, missing):
    months = [m for m in EARLIER + YEAR_AGO + LATEST if m != missing]
    with pytest.raises(ValueError, match=f"{missing[0]}-{missing[1]:02d}"):
        build(tmp_path, t100=t100_rows(months))
    assert not (tmp_path / "db.duckdb").exists()


def test_missing_ontime_month_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="2026-08"):
        build(tmp_path, ontime=[flight(m) for m in LATEST[:-1]])


def test_missing_column_is_an_error(tmp_path):
    rows = [{k: v for k, v in row.items() if k != "SEATS"} for row in t100_rows(EARLIER + YEAR_AGO + LATEST)]
    with pytest.raises(ValueError, match="SEATS"):
        build(tmp_path, t100=rows)


def test_codes_without_a_match_are_reported_largest_first(tmp_path):
    unknown = [{**row, "ORIGIN": "ZZZ", "PASSENGERS": 5000} for row in t100_rows(LATEST)]
    unknown += [{**row, "DEST": "YYY", "PASSENGERS": 100} for row in t100_rows(LATEST)]
    write_raw(tmp_path / "raw", t100=t100_rows(EARLIER + YEAR_AGO + LATEST) + unknown)

    unmatched = build_database(tmp_path / "raw", tmp_path / "db.duckdb")

    assert unmatched == [("ZZZ", 60000), ("YYY", 1200)]


def test_code_override_lets_traffic_match_a_renamed_airport(tmp_path, monkeypatch):
    monkeypatch.setattr("airport_agent.load.CODE_OVERRIDES", {"KAAA": "OLD"})
    write_raw(tmp_path / "raw", t100=[{**row, "ORIGIN": "OLD"} for row in t100_rows(EARLIER + YEAR_AGO + LATEST)])

    unmatched = build_database(tmp_path / "raw", tmp_path / "db.duckdb")

    con = duckdb.connect(str(tmp_path / "db.duckdb"), read_only=True)
    assert con.execute("select name from airports where code='OLD'").fetchone() == ("Alpha",)
    assert con.execute("select count(*) from airports where code='AAA'").fetchone() == (0,)
    assert unmatched == []


def test_an_airport_that_changed_code_mid_window_is_one_airport(tmp_path, monkeypatch):
    monkeypatch.setattr("airport_agent.load.CODE_OVERRIDES", {"KAAA": "OLD"})
    monkeypatch.setattr("airport_agent.load.BTS_CODE_ALIASES", {"NEW": "OLD"})
    t100 = [{**row, "ORIGIN": "NEW" if row["MONTH"] > 6 else "OLD"} for row in t100_rows(EARLIER + YEAR_AGO + LATEST)]
    flights = [{**flight(m), "Origin": "NEW"} for m in LATEST]

    con = build(tmp_path, t100=t100, ontime=flights)

    assert con.execute("select count(*) from segments where origin='NEW'").fetchone() == (0,)
    assert con.execute("select count(distinct month) from segments where origin='OLD' and year=2026").fetchone()[0] == 8
    assert con.execute("select count(*) from ontime where airport='NEW'").fetchone() == (0,)
    assert con.execute("select count(*) from ontime where airport='OLD'").fetchone()[0] == 12


def test_metrics_are_stored_at_build_time_and_match_the_calculation(tmp_path):
    con = build(tmp_path)
    pd.testing.assert_frame_equal(stored_metrics(con), airport_metrics(con), check_dtype=False)


def test_the_build_records_what_it_was_built_from(tmp_path):
    info = build_info(build(tmp_path))
    assert info["data_through"] == "2026-08"
    assert info["min_runway_ft"] == "5000"


def test_a_database_built_with_other_rules_is_refused(tmp_path, monkeypatch):
    con = build(tmp_path)
    monkeypatch.setattr("airport_agent.metrics.MIN_RUNWAY_FT", 6000)
    with pytest.raises(StaleDatabase, match="rebuild"):
        stored_metrics(con)
