"""Figures per airport for the latest 12 months, computed from the database."""
import duckdb
import pandas as pd

from airport_agent.config import LONG_HAUL_MILES

PASSENGER_CLASSES = ("F", "L")  # scheduled and non-scheduled passenger; G and P are cargo


def latest_window(con: duckdb.DuckDBPyConnection) -> tuple[int, int]:
    """(year, month) of the newest month in the traffic data."""
    year, month = con.execute(
        "select year, month from segments order by year desc, month desc limit 1").fetchone()
    return year, month


_METRICS_SQL = """
with m as (select max(year * 12 + month - 1) as latest from segments),
seg as (select *, year * 12 + month - 1 as i from segments),
touching as (
    select origin as code, passengers, departures, i from seg
    union all select dest, passengers, departures, i from seg),
now as (
    select code, sum(passengers) as passengers, sum(departures) as flights
    from touching, m where i > latest - 12 group by code),
year_ago as (
    select code, sum(passengers) as passengers
    from touching, m where i between latest - 23 and latest - 12 group by code),
before as (
    select code, sum(passengers) as passengers, sum(departures) as flights
    from touching, m where i between latest - 47 and latest - 36 group by code),
load as (
    select origin as code, sum(passengers) / sum(seats) as load_factor
    from seg, m where i > latest - 12 and seats > 0 group by origin),
punctuality as (
    select airport as code,
           sum(taxi_out_total) / nullif(sum(taxi_out_flights), 0) as taxi_out_min,
           sum(nas_late_arrivals) / nullif(sum(arrivals), 0) as nas_delay_share
    from ontime group by airport)
select a.code, a.name, a.city, a.state, a.country, a.open_runways,
       coalesce(now.passengers, 0) as passengers,
       coalesce(year_ago.passengers, 0) as passengers_year_ago,
       coalesce(before.passengers, 0) as passengers_earlier,
       coalesce(now.flights, 0) as flights_per_year,
       coalesce(before.flights, 0) as flights_earlier,
       load.load_factor, punctuality.taxi_out_min, punctuality.nas_delay_share
from airports a
left join now on now.code = a.code
left join year_ago on year_ago.code = a.code
left join before on before.code = a.code
left join load on load.code = a.code
left join punctuality on punctuality.code = a.code
"""


def _yearly_growth(now: pd.Series, earlier: pd.Series) -> pd.Series:
    ratio = now / earlier.where(earlier > 0)
    return ratio ** (1 / 3) - 1


def _latest_year_growth(now: pd.Series, year_ago: pd.Series) -> pd.Series:
    return now / year_ago.where(year_ago > 0) - 1


def airport_metrics(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """One row per airport, indexed by code. Missing figures are NaN, never 0."""
    frame = con.execute(_METRICS_SQL).df().set_index("code")
    frame["growth_3y"] = _yearly_growth(frame.passengers, frame.passengers_earlier)
    # Yearly rate over the two years before the latest one (three years ago to a year ago).
    ratio = frame.passengers_year_ago / frame.passengers_earlier.where(frame.passengers_earlier > 0)
    frame["growth_before_latest"] = ratio ** (1 / 2) - 1
    # The rate used for scoring and projection: a surge in the latest year does not lift it.
    frame["growth"] = frame[["growth_3y", "growth_before_latest"]].min(axis=1)
    frame["latest_year_growth"] = _latest_year_growth(frame.passengers, frame.passengers_year_ago)
    frame["flight_growth"] = _yearly_growth(frame.flights_per_year, frame.flights_earlier)
    runways = frame.open_runways.where(frame.open_runways > 0)
    frame["flights_per_runway_day"] = frame.flights_per_year / 365 / runways
    return frame


def route_mix(con: duckdb.DuckDBPyConnection, code: str) -> dict:
    """Departures from an airport in the latest 12 months, by distance and by destination country."""
    sql = f"""
    with m as (select max(year * 12 + month - 1) as latest from segments)
    select sum(s.departures) as departures,
           sum(s.departures) filter (where s.distance > {LONG_HAUL_MILES}) as long_haul,
           sum(s.departures) filter (where d.country is not null and d.country <> 'US') as international
    from segments s, m
    left join airports d on d.code = s.dest
    where s.origin = ? and s.year * 12 + s.month - 1 > m.latest - 12 {{classes}}
    """
    placeholders = ", ".join("?" for _ in PASSENGER_CLASSES)

    def mix(classes: str, extra: list) -> dict:
        departures, long_haul, international = con.execute(
            sql.format(classes=classes), [code, *extra]).fetchone()
        if not departures:
            return {"departures": 0, "long_haul_share": None, "international_share": None}
        return {"departures": departures,
                "long_haul_share": (long_haul or 0) / departures,
                "international_share": (international or 0) / departures}

    return {"passenger_flights": mix(f"and s.class in ({placeholders})", list(PASSENGER_CLASSES)),
            "all_flights": mix("", [])}
