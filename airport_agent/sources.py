"""Fetching the raw public data over HTTP: BTS traffic and on-time files, and OurAirports.

BTS has no documented API that carries the monthly traffic fields we need, so the traffic
file is requested the way its own download page requests it.
"""
import html
import re
import time
import zipfile
from pathlib import Path

import requests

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
        return zipfile.is_zipfile(path) and zipfile.ZipFile(path).testzip() is None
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


class Sources:
    """The real sources. Tests use a stand-in with the same three methods."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "Mozilla/5.0 (data refresh script)"

    def airport_file(self, name: str, target: Path) -> None:
        download(self.session, OURAIRPORTS + name, target)

    def t100_year(self, year: int, target: Path) -> None:
        fetch_t100_year(self.session, year, target)

    def ontime_month(self, year: int, month: int, target: Path) -> None:
        download(self.session, ONTIME.format(year=year, month=month), target)
