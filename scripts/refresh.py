"""Fetch the public data and bring the database up to date.

    python scripts/refresh.py          # fetch what is new and rebuild
    python scripts/refresh.py --all    # fetch everything again

A first run fetches all the history the scoring needs. Run it once a month after that.
"""
import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # so `python scripts/...` finds the app

from airport_agent.config import DB_PATH, RAW_DIR  # noqa: E402
from airport_agent.refresh import refresh  # noqa: E402
from airport_agent.sources import FetchError, Sources  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--all", action="store_true", help="fetch every file again")
    parser.add_argument("--cache", type=Path, default=RAW_DIR, help="where downloaded files are kept")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="the database to build")
    args = parser.parse_args()
    try:
        refresh(args.cache, args.db, Sources(), date.today(), everything=args.all,
                report=lambda line: print(line, flush=True))
    except (FetchError, ValueError) as error:
        sys.exit(f"Refresh stopped, the database was not changed: {error}")


if __name__ == "__main__":
    main()
