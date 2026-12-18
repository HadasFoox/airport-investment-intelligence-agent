"""Turn the raw public files into one small DuckDB database of monthly totals."""
import zipfile
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pandas as pd

from airport_agent.config import BTS_CODE_ALIASES, CODE_OVERRIDES, FAA_CODE_ALIASES, MIN_RUNWAY_FT
from airport_agent.metrics import airport_metrics, build_info, latest_window

T100_COLUMNS = ["YEAR", "MONTH", "ORIGIN", "DEST", "CLASS",
                "DEPARTURES_PERFORMED", "SEATS", "PASSENGERS", "DISTANCE"]
ONTIME_COLUMNS = ["Year", "Month", "Origin", "Dest", "TaxiOut", "ArrDel15", "NASDelay", "Cancelled"]
AIRPORT_COLUMNS = ["ident", "type", "name", "iata_code", "iso_country", "iso_region",
                   "municipality", "latitude_deg", "longitude_deg", "scheduled_service"]
RUNWAY_COLUMNS = ["ARPT_ID", "RWY_ID", "RWY_LEN", "SURFACE_TYPE_CODE"]  # from the FAA service
TRAFFIC_COLUMNS = ["year", "month", "code", "departures", "passengers", "seats"]  # from the BTS API

Month = tuple[int, int]


def _index(month: Month) -> int:
    return month[0] * 12 + month[1] - 1


def _month(index: int) -> Month:
    return index // 12, index % 12 + 1


def _read(path: Path, columns: list[str], **kwargs) -> Iterator[pd.DataFrame]:
    """Yield the wanted columns of a CSV, or of the CSV inside a zip, in chunks."""
    archive = zipfile.ZipFile(path) if path.suffix == ".zip" else None
    try:
        if archive:
            name = next(n for n in archive.namelist() if n.lower().endswith(".csv"))
        with (archive.open(name) if archive else open(path, "rb")) as handle:
            header = pd.read_csv(handle, nrows=0).columns
        missing = [c for c in columns if c not in header]
        if missing:
            raise ValueError(f"{path.name} is missing columns: {', '.join(missing)}")
        with (archive.open(name) if archive else open(path, "rb")) as handle:
            # keep_default_na=False so codes such as "NA" (North America) stay text.
            yield from pd.read_csv(handle, usecols=columns, chunksize=200_000,
                                   keep_default_na=False, na_values=[""], **kwargs)
    finally:
        if archive:
            archive.close()


def _files(folder: Path) -> list[Path]:
    files = sorted(p for p in folder.glob("*") if p.suffix.lower() in (".csv", ".zip"))
    if not files:
        raise ValueError(f"No data files in {folder}")
    return files


def _read_t100(raw_dir: Path) -> pd.DataFrame:
    keys = ["YEAR", "MONTH", "ORIGIN", "DEST", "CLASS", "DISTANCE"]
    values = ["DEPARTURES_PERFORMED", "SEATS", "PASSENGERS"]
    parts = [chunk.groupby(keys, as_index=False)[values].sum()
             for path in _files(raw_dir / "t100")
             for chunk in _read(path, T100_COLUMNS)
             for chunk in [chunk.replace({"ORIGIN": BTS_CODE_ALIASES, "DEST": BTS_CODE_ALIASES})]]
    return pd.concat(parts).groupby(keys, as_index=False)[values].sum()


def _require(found: set[int], wanted: range, source: str) -> None:
    missing = [_month(i) for i in wanted if i not in found]
    if missing:
        listed = ", ".join(f"{year}-{month:02d}" for year, month in missing)
        raise ValueError(f"{source} data is missing months: {listed}")


def _traffic(raw_dir: Path) -> tuple[pd.DataFrame, range]:
    """Departures, passengers and seats per airport for the latest 12 months, the 12 before them
    and the same months three years earlier."""
    frame = pd.concat(_read(raw_dir / "traffic.csv", TRAFFIC_COLUMNS)).replace({"code": BTS_CODE_ALIASES})
    frame = frame.groupby(["year", "month", "code"], as_index=False)[["departures", "passengers", "seats"]].sum()
    index = frame.year * 12 + frame.month - 1
    latest = range(int(index.max()) - 11, int(index.max()) + 1)
    year_ago = range(latest.start - 12, latest.stop - 12)
    earlier = range(latest.start - 36, latest.stop - 36)
    for window in (earlier, year_ago, latest):
        _require(set(index), window, "Traffic")
    return frame[index.isin(latest) | index.isin(year_ago) | index.isin(earlier)], latest


def _segments(raw_dir: Path, window: range) -> pd.DataFrame:
    """Route detail (destination and distance), which only the download file has, for the latest 12 months."""
    frame = _read_t100(raw_dir)
    index = frame.YEAR * 12 + frame.MONTH - 1
    _require(set(index), window, "T-100")
    frame = frame[index.isin(window)]
    return frame.rename(columns={"DEPARTURES_PERFORMED": "departures"}).rename(columns=str.lower)


def _ontime(raw_dir: Path, window: range) -> pd.DataFrame:
    keys = ["Year", "Month", "airport"]
    parts, found = [], set()
    for path in _files(raw_dir / "ontime"):
        for chunk in _read(path, ONTIME_COLUMNS):
            chunk = chunk.replace({"Origin": BTS_CODE_ALIASES, "Dest": BTS_CODE_ALIASES})
            index = chunk.Year * 12 + chunk.Month - 1
            chunk = chunk[index.isin(window)]
            found.update(index[index.isin(window)])
            flown = chunk[chunk.Cancelled != 1]

            taxi = flown[flown.TaxiOut.notna()].rename(columns={"Origin": "airport"})
            parts.append(taxi.groupby(keys).agg(
                taxi_out_total=("TaxiOut", "sum"), taxi_out_flights=("TaxiOut", "size")))

            arrived = flown[flown.ArrDel15.notna()].rename(columns={"Dest": "airport"})
            arrived = arrived.assign(nas_late=(arrived.ArrDel15 == 1) & (arrived.NASDelay > 0))
            parts.append(arrived.groupby(keys).agg(
                arrivals=("nas_late", "size"), nas_late_arrivals=("nas_late", "sum")))
    _require(found, window, "On-time")
    totals = pd.concat(parts).groupby(level=[0, 1, 2]).sum().reset_index()
    return totals.rename(columns={"Year": "year", "Month": "month"})


def _airports(raw_dir: Path) -> pd.DataFrame:
    runways = pd.concat(_read(raw_dir / "faa_runways.csv", RUNWAY_COLUMNS, dtype={"RWY_ID": str, "ARPT_ID": str}))
    usable = runways[~runways.RWY_ID.fillna("").str.startswith("H") & (runways.SURFACE_TYPE_CODE != "WATER")
                     & (runways.RWY_LEN >= MIN_RUNWAY_FT)]
    open_runways = usable.ARPT_ID.replace(FAA_CODE_ALIASES).value_counts()

    airports = pd.concat(_read(raw_dir / "airports.csv", AIRPORT_COLUMNS))
    airports["iata_code"] = airports.ident.map(CODE_OVERRIDES).fillna(airports.iata_code)
    airports = airports[airports.iata_code.notna() & (airports.type != "closed")]
    # One row per code, preferring the airport with scheduled service.
    airports = airports.sort_values("scheduled_service", ascending=False, kind="stable")
    airports = airports.drop_duplicates("iata_code")
    return pd.DataFrame({
        "code": airports.iata_code,
        "name": airports.name,
        "city": airports.municipality,
        "state": airports.iso_region.str.split("-").str[1],
        "country": airports.iso_country,
        "latitude": airports.latitude_deg,
        "longitude": airports.longitude_deg,
        "open_runways": airports.iata_code.map(open_runways).fillna(0).astype(int),
    })


def _kept_routes(db_path: Path) -> tuple[pd.DataFrame, str]:
    """The route detail an existing database holds, and the month it runs through."""
    with duckdb.connect(str(db_path), read_only=True) as con:
        info = build_info(con)
        return con.execute("select * from segments").df(), info.get("routes_through", info["data_through"])


def build_database(raw_dir: Path, db_path: Path, routes_from: Path | None = None) -> list[tuple[str, int]]:
    """Build the database. Nothing is written unless every input is complete.

    `routes_from` names a database whose route detail is carried over, for when newer
    route files cannot be had.

    Returns the codes in the traffic data that match no airport, with their
    passengers in the latest 12 months, largest first.
    """
    traffic, latest = _traffic(raw_dir)
    if routes_from:
        segments, routes_through = _kept_routes(routes_from)
    else:
        segments, routes_through = _segments(raw_dir, latest), None
    tables = {"airports": _airports(raw_dir), "traffic": traffic, "segments": segments,
              "ontime": _ontime(raw_dir, latest)}

    db_path.parent.mkdir(parents=True, exist_ok=True)
    partial = db_path.with_name(db_path.name + ".part")
    partial.unlink(missing_ok=True)
    with duckdb.connect(str(partial)) as con:
        for name, frame in tables.items():
            con.register("frame", frame)
            con.execute(f"create table {name} as select * from frame")
            con.unregister("frame")
        # The figures per airport only change when the data does, so they are saved here.
        metrics = airport_metrics(con).reset_index()
        con.register("metrics", metrics)
        con.execute("create table airport_metrics as select * from metrics")
        year, month = latest_window(con)
        con.execute("create table build_info(key varchar, value varchar)")
        con.executemany("insert into build_info values (?, ?)", [
            ("data_through", f"{year}-{month:02d}"), ("min_runway_ft", str(MIN_RUNWAY_FT)),
            ("routes_through", routes_through or f"{year}-{month:02d}"),
            ("traffic_source", "bts_api")])
    partial.replace(db_path)

    known = set(tables["airports"].code)
    recent = traffic[(traffic.year * 12 + traffic.month - 1).isin(latest)]
    totals = recent.groupby("code").passengers.sum()
    unmatched = totals[(~totals.index.isin(known)) & (totals > 0)].sort_values(ascending=False)
    return [(code, int(passengers)) for code, passengers in unmatched.items()]
