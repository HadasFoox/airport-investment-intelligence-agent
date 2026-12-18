"""Build a tiny in-memory database for tests."""
import duckdb

LATEST = [(2025, m) for m in range(10, 13)] + [(2026, m) for m in range(1, 10)]
YEAR_AGO = [(year - 1, month) for year, month in LATEST]
EARLIER = [(year - 3, month) for year, month in LATEST]


def new_db() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(":memory:")
    con.execute("""create table airports(code varchar, name varchar, city varchar, state varchar,
        country varchar, latitude double, longitude double, open_runways integer)""")
    con.execute("""create table segments(year integer, month integer, origin varchar, dest varchar,
        class varchar, distance double, departures double, seats double, passengers double)""")
    con.execute("""create table ontime(year integer, month integer, airport varchar,
        taxi_out_total double, taxi_out_flights double, arrivals double, nas_late_arrivals double)""")
    con.execute("""create table traffic(year integer, month integer, code varchar,
        departures double, passengers double, seats double)""")
    return con


def airport(con, code, country="US", state="MA", runways=2, name=None, city="City", lat=40.0, lon=-70.0):
    con.execute("insert into airports values (?, ?, ?, ?, ?, ?, ?, ?)",
                [code, name or code, city, state, country, lat, lon, runways])


def traffic(con, origin, dest, months=LATEST, cls="F", dep=10, seats=1000, pax=800, dist=300):
    for year, month in months:
        con.execute("insert into segments values (?,?,?,?,?,?,?,?,?)",
                    [year, month, origin, dest, cls, dist, dep, seats, pax])
        con.execute("insert into traffic values (?,?,?,?,?,?)", [year, month, origin, dep, pax, seats])


def ontime(con, code, months=LATEST, taxi_total=100, taxi_flights=10, arrivals=10, nas_late=2):
    for year, month in months:
        con.execute("insert into ontime values (?,?,?,?,?,?,?)",
                    [year, month, code, taxi_total, taxi_flights, arrivals, nas_late])
