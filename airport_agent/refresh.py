"""Bring the database up to date: work out what is new, fetch only that, rebuild, report."""
import zipfile
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from airport_agent.load import build_database
from airport_agent.metrics import StaleDatabase, build_info, stored_metrics
from airport_agent.scoring import score_airports


def needed_months(latest: tuple[int, int]) -> dict[int, list[int]]:
    """For each year, the months the scoring uses: the latest 12, the 12 before, and 12 from three years back."""
    last = latest[0] * 12 + latest[1] - 1
    months: dict[int, list[int]] = {}
    for start in (last - 47, last - 23, last - 11):
        for index in range(start, start + 12):
            months.setdefault(index // 12, []).append(index % 12 + 1)
    return {year: sorted(found) for year, found in sorted(months.items())}


def _months_in(path: Path) -> set[int]:
    if not path.exists():
        return set()
    with zipfile.ZipFile(path) as archive, archive.open(
            next(n for n in archive.namelist() if n.lower().endswith(".csv"))) as handle:
        return set(pd.read_csv(handle, usecols=["MONTH"]).MONTH)


def _state(db_path: Path) -> dict | None:
    """What the current database holds, or None when there is none that can be used."""
    if not db_path.exists():
        return None
    try:
        with duckdb.connect(str(db_path), read_only=True) as con:
            scored = score_airports(stored_metrics(con))
            return {"data_through": build_info(con)["data_through"],
                    "compared": int(scored.eligible.sum()), "candidates": int(scored.is_candidate.sum())}
    except (StaleDatabase, duckdb.Error, KeyError):
        return None


def refresh(cache: Path, db_path: Path, sources, today: date, everything: bool = False, report=print) -> bool:
    """Fetch what is missing and rebuild. Returns True when the database changed.

    The newest traffic file is always fetched, because that is how a new month is found.
    A failed fetch or build leaves the current database as it was.
    """
    def year_file(year: int) -> Path:
        return cache / "t100" / f"t100_{year}.zip"

    before = _state(db_path)
    latest, checked = None, []
    for year in (today.year, today.year - 1):
        report(f"Checking the newest traffic data ({year})...")
        sources.t100_year(year, year_file(year))
        checked.append(year)
        months = _months_in(year_file(year))
        if months:
            latest = (year, int(max(months)))
            break
    if latest is None:
        raise ValueError(f"BTS has no traffic data for {today.year} or {today.year - 1}.")
    newest = f"{latest[0]}-{latest[1]:02d}"
    if before and before["data_through"] == newest and not everything:
        report(f"Already up to date: data through {newest}.")
        return False

    for year, months in needed_months(latest).items():
        if year not in checked and (everything or not set(months) <= _months_in(year_file(year))):
            report(f"Fetching traffic data for {year}...")
            sources.t100_year(year, year_file(year))
    for name in ("airports.csv", "runways.csv"):
        report(f"Fetching {name}...")
        sources.airport_file(name, cache / name)
    last = latest[0] * 12 + latest[1] - 1
    for index in range(last - 11, last + 1):
        year, month = index // 12, index % 12 + 1
        target = cache / "ontime" / f"ontime_{year}_{month:02d}.zip"
        if everything or not target.exists():
            report(f"Fetching on-time flights for {year}-{month:02d}...")
            sources.ontime_month(year, month, target)

    report("Building the database...")
    unmatched = build_database(cache, db_path)
    after = _state(db_path)
    report(f"Data through: {before['data_through'] if before else 'none'} -> {after['data_through']}")
    for key, label in (("compared", "Airports compared"), ("candidates", "Candidates")):
        report(f"{label}: {before[key] if before else 'none'} -> {after[key]}")
    if unmatched:
        report("Codes with traffic but no airport record (largest first): "
               + ", ".join(f"{code} ({passengers:,.0f})" for code, passengers in unmatched[:5]))
    return True
