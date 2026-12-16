"""Fetch the raw public files into data/raw/.

    python scripts/download.py                  # airport and runway files
    python scripts/download.py --end 2026-08    # also the 12 on-time months ending then

T-100 Segment has to be downloaded in a browser (see README).
"""
import argparse
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from airport_agent.config import RAW_DIR  # noqa: E402

OURAIRPORTS = "https://davidmegginson.github.io/ourairports-data/"
ONTIME = (
    "https://transtats.bts.gov/PREZIP/"
    "On_Time_Reporting_Carrier_On_Time_Performance_1987_present_{year}_{month}.zip"
)


def fetch(url: str, target: Path) -> bool:
    """Download url to target. On failure, explain how to get it by hand."""
    if target.exists():
        print(f"have   {target.name}")
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    try:
        response = requests.get(url, timeout=300)
        response.raise_for_status()
        partial.write_bytes(response.content)
        partial.replace(target)
    except requests.RequestException as error:
        partial.unlink(missing_ok=True)
        print(f"FAILED {url} ({type(error).__name__})")
        print(f"       Download it in a browser and save it in {target.parent}")
        return False
    print(f"got    {target.name}")
    return True


def months_ending(end: str, count: int = 12) -> list[tuple[int, int]]:
    year, month = (int(part) for part in end.split("-"))
    last = year * 12 + month - 1
    return [(index // 12, index % 12 + 1) for index in range(last - count + 1, last + 1)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--end", help="last month of on-time data to fetch, as YYYY-MM")
    args = parser.parse_args()

    for name in ("airports.csv", "runways.csv"):
        fetch(OURAIRPORTS + name, RAW_DIR / name)
    if args.end:
        for year, month in months_ending(args.end):
            url = ONTIME.format(year=year, month=month)
            fetch(url, RAW_DIR / "ontime" / url.rsplit("/", 1)[1])


if __name__ == "__main__":
    main()
