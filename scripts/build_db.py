"""Build data/airports.duckdb from the files in data/raw/.

    python scripts/build_db.py
"""
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from airport_agent.config import DB_PATH, RAW_DIR  # noqa: E402
from airport_agent.load import build_database  # noqa: E402


def main() -> None:
    try:
        unmatched = build_database(RAW_DIR, DB_PATH)
    except (ValueError, FileNotFoundError) as error:
        sys.exit(f"Build stopped: {error}")
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        year, month = con.execute(
            "select year, month from segments order by year desc, month desc limit 1").fetchone()
    if unmatched:
        print("Codes with traffic but no airport record (largest first):")
        for code, passengers in unmatched[:10]:
            print(f"  {code}: {passengers:,} passengers")
    print(f"Built {DB_PATH.name}: data through {year}-{month:02d}, "
          f"{DB_PATH.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
