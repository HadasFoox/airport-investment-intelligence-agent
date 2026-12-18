"""Bring the database up to date: work out what is new, fetch only that, rebuild, report."""
import zipfile
from pathlib import Path

import duckdb
import pandas as pd

from airport_agent.load import T100_COLUMNS, build_database
from airport_agent.metrics import StaleDatabase, build_info, stored_metrics
from airport_agent.scoring import score_airports
from airport_agent.sources import FetchError


def route_months(latest: tuple[int, int]) -> dict[int, list[int]]:
    """For each year, the months of route detail used: the latest 12."""
    last = latest[0] * 12 + latest[1] - 1
    months: dict[int, list[int]] = {}
    for index in range(last - 11, last + 1):
        months.setdefault(index // 12, []).append(index % 12 + 1)
    return months


def _months_in(path: Path) -> set[int]:
    """The months a route file holds; none if it is missing, unreadable or lacks a needed column."""
    if not path.exists():
        return set()
    try:
        with zipfile.ZipFile(path) as archive, archive.open(
                next(n for n in archive.namelist() if n.lower().endswith(".csv"))) as handle:
            return set(pd.read_csv(handle, usecols=T100_COLUMNS).MONTH)
    except (zipfile.BadZipFile, StopIteration, ValueError):
        return set()


def _fetch_routes(cache: Path, sources, latest: tuple[int, int], everything: bool, report) -> str | None:
    """Make sure the route files cover the latest 12 months. Returns why not, if they cannot."""
    for year, months in route_months(latest).items():
        target = cache / "t100" / f"t100_{year}.zip"
        if everything or not set(months) <= _months_in(target):
            report(f"Downloading route detail for {year}...")
            try:
                sources.t100_year(year, target)
            except FetchError as error:
                return str(error)
            if not set(months) <= _months_in(target):
                return f"the file for {year} lacks months or columns that are needed"
    return None


def _state(db_path: Path) -> dict | None:
    """What the current database holds, or None when there is none that can be used."""
    if not db_path.exists():
        return None
    try:
        with duckdb.connect(str(db_path), read_only=True) as con:
            scored = score_airports(stored_metrics(con))
            info = build_info(con)
            return {"data_through": info["data_through"],
                    "routes_through": info.get("routes_through", info["data_through"]),
                    "compared": int(scored.eligible.sum()), "candidates": int(scored.is_candidate.sum())}
    except (StaleDatabase, duckdb.Error, KeyError):
        return None


def refresh(cache: Path, db_path: Path, sources, everything: bool = False, report=print) -> bool:
    """Fetch what is missing and rebuild. Returns True when the database changed.

    The BTS API is first asked for its newest month, so a run with nothing new costs one request.
    A failed fetch or build leaves the current database as it was, except for route
    detail: if only that cannot be had, everything else is updated and the older
    route figures are kept.
    """
    before = _state(db_path)
    report("Asking the BTS API for its newest month...")
    latest = sources.latest_traffic_month()
    newest = f"{latest[0]}-{latest[1]:02d}"
    if before and before["data_through"] == before["routes_through"] == newest and not everything:
        report(f"Already up to date: data through {newest}.")
        return False

    last = latest[0] * 12 + latest[1] - 1
    first = ((last - 47) // 12, (last - 47) % 12 + 1)
    report("Fetching monthly traffic per airport from the BTS API...")
    sources.traffic(first, cache / "traffic.csv")
    report("Fetching runways from the FAA API...")
    sources.runways(cache / "faa_runways.csv")
    report("Fetching airport names and locations...")
    sources.airport_file("airports.csv", cache / "airports.csv")
    problem = _fetch_routes(cache, sources, latest, everything, report)
    if problem and not before:
        raise FetchError(f"Route detail could not be fetched and there is no database to keep it from: {problem}")
    last = latest[0] * 12 + latest[1] - 1
    for index in range(last - 11, last + 1):
        year, month = index // 12, index % 12 + 1
        target = cache / "ontime" / f"ontime_{year}_{month:02d}.zip"
        if everything or not zipfile.is_zipfile(target):
            report(f"Fetching on-time flights for {year}-{month:02d}...")
            sources.ontime_month(year, month, target)

    report("Building the database...")
    unmatched = build_database(cache, db_path, routes_from=db_path if problem else None)
    after = _state(db_path)
    report(f"Data through: {before['data_through'] if before else 'none'} -> {after['data_through']}")
    for key, label in (("compared", "Airports compared"), ("candidates", "Candidates")):
        report(f"{label}: {before[key] if before else 'none'} -> {after[key]}")
    if problem:
        report(f"WARNING: Route figures were not updated and still run through {after['routes_through']}: "
               f"{problem}. See \"Updating the data\" in README.md.")
    if unmatched:
        report("Codes with traffic but no airport record (largest first): "
               + ", ".join(f"{code} ({passengers:,.0f})" for code, passengers in unmatched[:5]))
    return True
