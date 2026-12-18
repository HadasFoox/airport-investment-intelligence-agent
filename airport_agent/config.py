"""Every number the analysis depends on, in one place."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "cache"  # files fetched by scripts/refresh.py
DB_PATH = ROOT / "data" / "airports.duckdb"

MIN_PASSENGERS = 250_000  # passengers departing in a year  # smaller airports get figures but no score
PROJECTION_YEARS = 5  # how far ahead the extra passengers and flights are projected
CANDIDATE_MIN_SCORE = 50  # a candidate needs both scores above this
LONG_HAUL_MILES = 2500
MIN_RUNWAY_FT = 5000  # airliners generally do not use shorter runways
FLAT_RATIO = 1 / 3  # latest-year growth below this share of the 3-year yearly rate counts as flattening
JUMP_RATIO = 2  # a latest year growing over twice the earlier rate, by at least JUMP_MIN_GAP, is a sharp jump
JUMP_MIN_GAP = 0.05
PARTIAL_MAX_MISSING = 1  # data sources, see SHARED_SOURCE  # an airport lacking more ingredients than this is never listed as worth checking
LIVE_MAX_AGE_MIN = 30  # live data older than this is fetched again
LIVE_BOX_DEGREES = 0.25  # half-width of the area searched around an airport
GEMINI_TIMEOUT_SECONDS = 30  # per request; without it a stalled reply hangs the chat
MODEL = "gemini-3.5-flash-lite"  # the larger Flash models timed out or hit rate limits in testing
MAIN_MODEL_REST_MIN = 10  # after the main model fails, go straight to the backup for this long
FALLBACK_MODEL = "gemini-3.1-flash-lite"  # used when the main model is busy, slow or unavailable

AIRFIELD_WEIGHTS = {"taxi_out_min": 0.35, "nas_delay_share": 0.35, "flights_per_runway_day": 0.30}
TERMINAL_WEIGHTS = {"growth": 0.60, "load_factor": 0.40}

# BTS and OurAirports sometimes disagree on a code (OurAirports renamed Palm Beach's
# airport and gave it a new code; BTS still reports it as PBI). Maps OurAirports ident -> BTS code.
CODE_OVERRIDES = {"KPBI": "PBI"}

# BTS switched Palm Beach from PBI to DJT partway through the latest window.
# Traffic under either code is the same airport; PBI is the code analysts know.
BTS_CODE_ALIASES = {"DJT": "PBI"}

# FAA runway records filed under a code that differs from the one BTS reports.
FAA_CODE_ALIASES = {"IWA": "AZA", "GPI": "FCA", "DJT": "PBI"}

# Figures that come from the same data source: lacking both counts as one gap, not two.
SHARED_SOURCE = {"taxi_out_min": "on_time", "nas_delay_share": "on_time"}
# Destinations that are not abroad, although they have their own country code.
US_TERRITORIES = ("PR", "VI", "GU", "AS", "MP")
