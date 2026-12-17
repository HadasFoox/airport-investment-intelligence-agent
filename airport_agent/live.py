"""A snapshot of the aircraft around an airport right now, from the OpenSky Network (no key)."""
import time
from datetime import datetime, timezone

import requests

from airport_agent import config

URL = "https://opensky-network.org/api/states/all"
ON_GROUND = 8  # position of the on-the-ground flag in each state OpenSky returns


def _unavailable() -> dict:
    return {"available": False, "as_of": None, "aircraft": None, "on_ground": None, "airborne": None}


class LiveFeed:
    """One per conversation: each airport is looked up once, then reused until it is too old."""

    def __init__(self, max_age_minutes: float = config.LIVE_MAX_AGE_MIN, clock=time.time):
        self.max_age = max_age_minutes * 60
        self.clock = clock
        self._cache: dict[str, tuple[float, dict]] = {}

    def status(self, places: dict[str, tuple[float, float]]) -> dict[str, dict]:
        result, gave_up = {}, False
        for code, (lat, lon) in places.items():
            cached = self._cache.get(code)
            if cached and self.clock() - cached[0] <= self.max_age:
                result[code] = cached[1]
            elif gave_up:  # the service is down or over quota: do not make the person wait for each airport
                result[code] = _unavailable()
            else:
                result[code], gave_up = self._fetch(code, lat, lon)
        return result

    def _fetch(self, code: str, lat: float, lon: float) -> tuple[dict, bool]:
        """The airport's figures, and whether to stop trying further airports in this lookup."""
        half = config.LIVE_BOX_DEGREES
        params = {"lamin": lat - half, "lamax": lat + half, "lomin": lon - half, "lomax": lon + half}
        try:
            response = requests.get(URL, params=params, timeout=5)
            if response.status_code in (403, 429):
                return _unavailable(), True
            if response.status_code != 200:
                return _unavailable(), False
            body = response.json()
            states = body["states"] or []
            as_of = datetime.fromtimestamp(body["time"], timezone.utc).strftime("%H:%M UTC")
        except requests.RequestException:
            return _unavailable(), True
        except (ValueError, KeyError, TypeError):
            return _unavailable(), False
        on_ground = sum(1 for state in states if state[ON_GROUND])
        value = {"available": True, "as_of": as_of, "aircraft": len(states),
                 "on_ground": on_ground, "airborne": len(states) - on_ground}
        self._cache[code] = (self.clock(), value)
        return value, False
