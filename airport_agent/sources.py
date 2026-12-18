"""Fetching the raw public data over HTTP.

Monthly traffic per airport comes from the BTS public API, and runways from the USDOT/FAA
API. BTS publishes no API for route distances or on-time performance, so those two are
downloaded as files. Airport names and locations are OurAirports' published file.
"""
import csv
import html
import re
import time
import zipfile
import zlib
from pathlib import Path

import requests

TRAFFIC = "https://data.bts.gov/resource/r495-tyji.json"  # T-100 Segment Summary by Origin Airport
TRAFFIC_PAGE = 50_000
RUNWAYS = ("https://services.arcgis.com/xOi1kZaI0eWDREZv/arcgis/rest/services/"
           "Runways_View/FeatureServer/0/query")
OURAIRPORTS = "https://davidmegginson.github.io/ourairports-data/"
ONTIME = ("https://transtats.bts.gov/PREZIP/"
          "On_Time_Reporting_Carrier_On_Time_Performance_1987_present_{year}_{month}.zip")
T100_PAGE = "https://transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4+Pn44vr45"
T100_FIELDS = ("YEAR", "MONTH", "ORIGIN", "DEST", "CLASS", "DEPARTURES_PERFORMED", "SEATS", "PASSENGERS",
               "DISTANCE")
ATTEMPTS = 5


class FetchError(RuntimeError):
    """A file could not be fetched."""


def _valid(path: Path, name: str) -> bool:
    if name.endswith(".zip"):
        try:
            with zipfile.ZipFile(path) as archive:
                return archive.testzip() is None
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError):
            return False
    return path.stat().st_size > 0 and not path.read_bytes()[:200].lstrip().startswith(b"<")


def download(session, url: str, target: Path) -> None:
    """Fetch url into target, carrying on after a dropped connection. Target appears only when complete."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    partial.unlink(missing_ok=True)
    problem = "no attempt made"
    for attempt in range(ATTEMPTS):
        have = partial.stat().st_size if partial.exists() else 0
        try:
            with session.get(url, headers={"Range": f"bytes={have}-"} if have else {}, stream=True,
                             timeout=(30, 120)) as reply:
                reply.raise_for_status()
                with open(partial, "ab" if have and reply.status_code == 206 else "wb") as out:
                    for chunk in reply.iter_content(1 << 16):
                        out.write(chunk)
            if _valid(partial, target.name):
                partial.replace(target)
                return
            problem = "the file received was not complete or not the expected type"
            partial.unlink()
        except requests.RequestException as error:
            problem = type(error).__name__
        time.sleep(2 ** attempt)
    partial.unlink(missing_ok=True)
    raise FetchError(f"Could not fetch {target.name} from {url}: {problem}")


def _ask_for_year(session, year: int) -> bytes:
    page = session.get(T100_PAGE, timeout=(30, 300)).text
    action = re.search(r'<form method="post" action="([^"]+)"', page)
    hidden = {name: html.unescape(value) for name, value in
              re.findall(r'<input type="hidden" name="(__[^"]+)"[^>]*?value="([^"]*)"', page)}
    if not action or "__VIEWSTATE" not in hidden:
        raise FetchError("The BTS download page may have changed: its form was not found.")
    form = {**hidden, "cboGeography": "All", "cboYear": str(year), "cboPeriod": "All", "btnDownload": "Download",
            **{field: "on" for field in T100_FIELDS}}
    reply = session.post(requests.compat.urljoin(T100_PAGE, html.unescape(action.group(1))), data=form,
                         headers={"Referer": T100_PAGE}, timeout=(30, 600))
    reply.raise_for_status()
    if not reply.content.startswith(b"PK"):
        raise FetchError(f"The BTS download page may have changed: no data file came back for {year}.")
    return reply.content


def fetch_t100_year(session, year: int, target: Path) -> None:
    """One year of the T-100 Segment (All Carriers) table, with only the fields the build uses."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    problem = None
    for attempt in range(ATTEMPTS):
        try:
            partial.write_bytes(_ask_for_year(session, year))
            if _valid(partial, target.name):
                partial.replace(target)
                return
            problem = FetchError(f"The T-100 file for {year} arrived incomplete.")
        except requests.RequestException as error:
            problem = FetchError(f"Could not reach BTS for the {year} traffic file: {type(error).__name__}")
        except FetchError as error:
            problem = error
        time.sleep(2 ** attempt)
    partial.unlink(missing_ok=True)
    raise problem


def _ask_api(session, url: str, params: dict):
    """The JSON an API returns, trying again when the connection or the server fails."""
    problem = "no attempt made"
    for attempt in range(ATTEMPTS):
        try:
            reply = session.get(url, params=params, timeout=(30, 120))
            reply.raise_for_status()
            return reply.json()
        except (requests.RequestException, ValueError) as error:
            problem = type(error).__name__
        time.sleep(2 ** attempt)
    raise FetchError(f"Could not get data from {url}: {problem}")


def _write_csv(target: Path, header: list[str], rows: list[list]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    with open(partial, "w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(header)
        writer.writerows(rows)
    partial.replace(target)


def latest_traffic_month(session) -> tuple[int, int]:
    """(year, month) of the newest month the BTS API holds."""
    found = _ask_api(session, TRAFFIC, {"$select": "max(reporting_month) as latest"})
    try:
        return int(found[0]["latest"][:4]), int(found[0]["latest"][5:7])
    except (IndexError, KeyError, TypeError, ValueError):
        raise FetchError("The BTS traffic API may have changed: it did not say which month is newest.")


def fetch_traffic(session, first: tuple[int, int], target: Path) -> None:
    """Departures, passengers and seats per departure airport and month, from `first` onwards."""
    rows, offset = [], 0
    while True:
        page = _ask_api(session, TRAFFIC, {
            "$select": "origin_airport_code,year,reporting_month,total_departures,total_passengers,total_seats",
            "$where": f"reporting_month >= '{first[0]}-{first[1]:02d}-01'",
            "$order": ":id", "$limit": TRAFFIC_PAGE, "$offset": offset})
        try:
            rows += [[int(r["year"]), int(r["reporting_month"][5:7]), r["origin_airport_code"],
                      r.get("total_departures", 0), r.get("total_passengers", 0), r.get("total_seats", 0)]
                     for r in page]
        except (KeyError, TypeError, ValueError):
            raise FetchError("The BTS traffic API may have changed: a field is missing from its records.")
        if len(page) < TRAFFIC_PAGE:
            break
        offset += len(page)
    if not rows:
        raise FetchError("The BTS traffic API returned no records.")
    _write_csv(target, ["year", "month", "code", "departures", "passengers", "seats"], rows)


def fetch_runways(session, target: Path) -> None:
    """Every runway with its length, from the FAA records served by USDOT."""
    rows, offset = [], 0
    while True:
        page = _ask_api(session, RUNWAYS, {
            "where": "1=1", "outFields": "ARPT_ID,RWY_ID,RWY_LEN,SURFACE_TYPE_CODE", "returnGeometry": "false",
            "orderByFields": "OBJECTID", "resultOffset": offset, "resultRecordCount": 2000, "f": "json"})
        try:
            found = [record["attributes"] for record in page["features"]]
            rows += [[r["ARPT_ID"], r["RWY_ID"], r["RWY_LEN"], r["SURFACE_TYPE_CODE"]] for r in found]
        except (KeyError, TypeError):
            raise FetchError("The FAA runway service may have changed: it returned no runway records.")
        if not page.get("exceededTransferLimit") or not found:
            break
        offset += len(found)
    if not rows:
        raise FetchError("The FAA runway service returned no records.")
    _write_csv(target, ["ARPT_ID", "RWY_ID", "RWY_LEN", "SURFACE_TYPE_CODE"], rows)


class Sources:
    """The real sources. Tests use a stand-in with the same methods."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "Mozilla/5.0 (data refresh script)"

    def latest_traffic_month(self) -> tuple[int, int]:
        return latest_traffic_month(self.session)

    def traffic(self, first: tuple[int, int], target: Path) -> None:
        fetch_traffic(self.session, first, target)

    def runways(self, target: Path) -> None:
        fetch_runways(self.session, target)

    def airport_file(self, name: str, target: Path) -> None:
        download(self.session, OURAIRPORTS + name, target)

    def t100_year(self, year: int, target: Path) -> None:
        fetch_t100_year(self.session, year, target)

    def ontime_month(self, year: int, month: int, target: Path) -> None:
        download(self.session, ONTIME.format(year=year, month=month), target)
