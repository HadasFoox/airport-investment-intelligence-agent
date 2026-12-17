"""Finding airports by what a person would type, and by region."""
import duckdb

NEW_ENGLAND = ("CT", "ME", "MA", "NH", "RI", "VT")
ALIASES = {"LA": "LAX", "L.A.": "LAX"}  # what people say that is not an airport code or city name
REGIONS = "'new_england', 'us', or a two-letter state code such as 'MA'"


def _exists(con: duckdb.DuckDBPyConnection, code: str) -> bool:
    return con.execute("select 1 from airports where code = ?", [code]).fetchone() is not None


def resolve_code(con: duckdb.DuckDBPyConnection, text: str) -> str | None:
    """The airport code for a code, a city, an airport name or a common alias; None if unknown."""
    text = (text or "").strip()
    if not text:
        return None
    upper = text.upper()
    if upper in ALIASES:
        return ALIASES[upper] if _exists(con, ALIASES[upper]) else None
    if len(upper) == 3 and upper.isalnum() and _exists(con, upper):
        return upper
    lowered = text.lower()
    pattern = f"%{lowered}%" if len(lowered) >= 3 else None
    row = con.execute("""
        select a.code
        from airports a
        left join (select origin as code, sum(passengers) as passengers
                   from segments group by origin) t on t.code = a.code
        where lower(a.city) = ? or lower(a.name) like ?
        order by (lower(a.city) = ?) desc, coalesce(t.passengers, 0) desc, a.code
        limit 1""", [lowered, pattern, lowered]).fetchone()
    return row[0] if row else None


def codes_in_region(con: duckdb.DuckDBPyConnection, region: str) -> list[str]:
    """Airport codes in 'new_england', in 'us' (the 50 states and DC) or in one state."""
    key = (region or "").strip().lower()
    if key == "new_england":
        states = list(NEW_ENGLAND)
    elif key == "us":
        states = None
    elif len(key) == 2 and key.isalpha():
        states = [key.upper()]
    else:
        raise ValueError(f"Unknown region {region!r}; use {REGIONS}")
    sql, params = "select code from airports where country = 'US'", []
    if states:
        sql += f" and state in ({', '.join('?' for _ in states)})"
        params = states
    return [row[0] for row in con.execute(sql + " order by code", params).fetchall()]
