"""The six tools Gemini can call. Each does its own arithmetic from the stored figures and
returns plain-language figures, so the model only chooses a tool and explains the result."""
import calendar
import json

import duckdb
import pandas as pd

from airport_agent import config
from airport_agent.airports import REGIONS, codes_in_region, resolve_code
from airport_agent.live import LiveFeed
from airport_agent.metrics import build_info, route_mix, stored_metrics
from airport_agent.scoring import (INGREDIENTS, LABELS, partial_candidates, rank_candidates,
                                   score_airports, typical)

MAX_LIMIT = 10
SOURCES = ["Passenger and flight counts: US Bureau of Transportation Statistics (T-100), public data API",
           "Route distances, taxi-out times and delays: US Bureau of Transportation Statistics "
           "(T-100 and on-time performance)",
           "Airport names and locations: OurAirports",
           "Runways: FAA records published by the US Department of Transportation"]
LEGAL_LIMITS = {
    "SNA": "SNA: a local agreement limits its flights and passengers, so growth here may be capped by that "
           "agreement rather than by space.",
    "DCA": "DCA: federal rules limit its flights and how far they may travel, so demand cannot simply be "
           "turned into more flights.",
    "LGA": "LGA: the FAA limits how many flights may use this airport, so growth here may be capped by "
           "regulation rather than by space.",
    "JFK": "JFK: flight numbers here are tightly managed by regulators, so growth may be capped by "
           "regulation rather than by space.",
}
SCORE_CAVEATS = [
    "Scores compare airports with each other; they are an index, not a measure of how full an airport is.",
    "Terminal pressure is the weaker score: there is no data on gates or floor space, so it rests on "
    "passenger growth and how full flights are.",
    "Taxi-out and delay figures cover US domestic flights by the airlines that report them.",
    f"The extra-passengers figure repeats the last three years of growth for {config.PROJECTION_YEARS} "
    "years; it is a projection, not a forecast, and it ignores building costs.",
]
LIVE_CAVEAT = ("Right-now aircraft counts come from volunteer-run receivers and can undercount; "
               "they never change a score or ranking.")
GROWTH = "Passenger growth per year (3-year average)"
EXTRA = f"Extra departing passengers a year after {config.PROJECTION_YEARS} years (projection)"
AIRFIELD, TERMINAL = "Airfield pressure score (0-100)", "Terminal pressure score (0-100)"


def _pct(x: float) -> str:
    return f"{x:.1%}"


# (column, plain-language label, formatter)
FIELDS = [
    ("passengers", "Departing passengers a year", lambda x: f"{x:,.0f}"),
    ("growth", GROWTH, _pct),
    ("latest_year_growth", "Passenger growth in the latest year", _pct),
    ("load_factor", "Share of seats filled", _pct),
    ("taxi_out_min", "Average taxi-out time (minutes)", lambda x: f"{x:.1f}"),
    ("nas_delay_share", "Arrivals delayed by the air traffic system", _pct),
    ("flights_per_runway_day", "Departures per runway per day", lambda x: f"{x:,.0f}"),
    ("open_runways", "Runways counted", lambda x: f"{x:.0f}"),
    ("airfield_score", AIRFIELD, lambda x: f"{x:.0f}"),
    ("terminal_score", TERMINAL, lambda x: f"{x:.0f}"),
    ("extra_passengers_projected", EXTRA, lambda x: f"{x:,.0f}"),
]


def _region_name(region: str) -> str:
    key = region.strip().lower()
    return {"new_england": "New England", "us": "the US"}.get(key, key.upper())


def month_name(text: str) -> str:
    year, month = text.split("-")
    return f"{calendar.month_name[int(month)]} {year}"


def _figures(code: str, row: pd.Series) -> dict:
    out = {"airport": code, "name": row["name"]}
    for column, label, fmt in FIELDS:
        if column in row and not pd.isna(row[column]):
            out[label] = fmt(row[column])
    if not row.eligible:
        out["Why there is no score"] = row.no_score_reason
    else:
        for column, word in (("airfield_score", "airfield"), ("terminal_score", "terminal")):
            if pd.isna(row[column]):
                out[f"Why there is no {word} score"] = row.no_score_reason
    if isinstance(row.trend_note, str):
        out["Note"] = row.trend_note
    return out


def _typical_row(scored: pd.DataFrame) -> dict:
    middle = typical(scored)
    out = {"airport": "Typical airport", "name": f"Median of the {int(scored.eligible.sum())} airports compared"}
    for column, label, fmt in FIELDS:
        if column in middle and not pd.isna(middle[column]):
            out[label] = fmt(middle[column])
    return out


# What the person can ask to have airports sorted by: name -> column.
MEASURES = {"departing_passengers": "passengers", "growth": "growth", "latest_year_growth": "latest_year_growth",
            "seats_filled": "load_factor", "taxi_out_time": "taxi_out_min",
            "air_traffic_delays": "nas_delay_share", "departures_per_runway": "flights_per_runway_day",
            "runways": "open_runways", "airfield_score": "airfield_score", "terminal_score": "terminal_score",
            "extra_passengers": "extra_passengers_projected"}


def _custom_weights(growth: int, airfield: tuple[int, int, int]) -> tuple[dict | None, dict | None]:
    """(airfield, terminal) weights from percentages; -1 means the standard ones.

    Raises ValueError when the percentages make no sense.
    """
    terminal_weights = airfield_weights = None
    if growth != -1:
        if not 0 <= growth <= 100:
            raise ValueError("The weight of passenger growth must be between 0 and 100")
        terminal_weights = {"growth": growth / 100, "load_factor": (100 - growth) / 100}
    if any(share != -1 for share in airfield):
        if any(not 0 <= share <= 100 for share in airfield) or sum(airfield) != 100:
            raise ValueError("Give all three airfield weights (taxi-out, delays, runway use), adding up to 100")
        airfield_weights = dict(zip(config.AIRFIELD_WEIGHTS,
                                    (share / 100 for share in airfield)))
    return airfield_weights, terminal_weights


def _weights_note(airfield: dict, terminal: dict) -> str:
    return (f"Weights used here, instead of the standard ones: terminal pressure is passenger growth "
            f"{terminal['growth']:.0%} and seats filled {terminal['load_factor']:.0%}; airfield pressure is "
            f"taxi-out time {airfield['taxi_out_min']:.0%}, air traffic delays {airfield['nas_delay_share']:.0%} "
            f"and departures per runway {airfield['flights_per_runway_day']:.0%}.")


def _changes(before: set[str], after: set[str]) -> str:
    """Which airports the changed weights moved in or out of the candidates."""
    listed = [f"{label}: {', '.join(sorted(codes))}"
              for label, codes in (("no longer candidates", before - after), ("new candidates", after - before))
              if codes]
    return "Against the standard weights, " + ("; ".join(listed) if listed else "the same airports are candidates") + "."


def make_tools(con: duckdb.DuckDBPyConnection, evidence: list[dict], live: LiveFeed,
               airfield_weights: dict[str, float] | None = None,
               terminal_weights: dict[str, float] | None = None,
               scored: pd.DataFrame | None = None) -> list:
    """The tools for one conversation. Scores are worked out once here, from the stored figures."""
    if scored is None:
        scored = score_airports(stored_metrics(con), airfield_weights, terminal_weights)
    period = f"Data through {month_name(build_info(con)['data_through'])} (latest 12 months)"

    def right_now(codes: list[str]) -> dict[str, dict]:
        places = {}
        for code in codes:
            row = con.execute("select latitude, longitude from airports where code = ?", [code]).fetchone()
            if row:
                places[code] = (row[0], row[1])
        shown = {}
        for code, status in live.status(places).items():
            shown[code] = ({k: status[k] for k in ("available", "as_of", "aircraft", "on_ground", "airborne")}
                           if status["available"] else {"available": False, "note": "live data unavailable"})
        return shown

    def finish(title: str, figures: list[dict], caveats: list[str], codes_live: list[str] | None = None,
               period_text: str | None = None, live_known: dict[str, dict] | None = None, **extra) -> str:
        record = {"title": title, "figures": figures, "sources": SOURCES, "period": period_text or period,
                  "caveats": caveats, **extra}
        if codes_live or live_known:
            record["right_now"] = live_known if live_known is not None else right_now(codes_live)
            record["caveats"] = [*caveats, LIVE_CAVEAT]
        evidence.append(record)
        return json.dumps(record)

    def failure(message: str) -> str:
        return json.dumps({"error": message})

    def known(text: str) -> str | None:
        code = resolve_code(con, text)
        return code if code in scored.index else None

    def top_candidates(region: str, limit: int = 5, growth_percent: int = -1, taxi_out_percent: int = -1,
                       delay_percent: int = -1, runway_use_percent: int = -1) -> str:
        """Find the airports with the strongest case for terminal expansion in a region. Use this for where
        to invest or which airports are strong candidates.

        Args:
            region: 'new_england', 'us' for the whole country, or a two-letter state code such as 'MA'.
            limit: How many airports to return, at most 10.
            growth_percent: Only when the person asks to change the weights: the share of passenger growth
                in the terminal score, 0 to 100; seats filled gets the rest. -1 keeps the standard 60.
            taxi_out_percent: Only when asked to change the airfield weights: taxi-out time's share.
            delay_percent: Air traffic delays' share. Give all three airfield shares, adding up to 100.
            runway_use_percent: Departures per runway's share. -1 keeps the standard weights.
        """
        try:
            codes = codes_in_region(con, region)
            airfield, terminal = _custom_weights(
                int(growth_percent), (int(taxi_out_percent), int(delay_percent), int(runway_use_percent)))
        except ValueError as problem:
            return failure(str(problem))
        ranked, note = scored, []
        if airfield or terminal:
            ranked = score_airports(stored_metrics(con), airfield or airfield_weights,
                                    terminal or terminal_weights)
            note = [_weights_note(airfield or airfield_weights or config.AIRFIELD_WEIGHTS,
                                  terminal or terminal_weights or config.TERMINAL_WEIGHTS),
                    _changes(set(rank_candidates(scored, codes).index), set(rank_candidates(ranked, codes).index))]
        limit = max(1, min(int(limit), MAX_LIMIT))
        region = _region_name(region)
        title = f"Strongest expansion candidates: {region}" + (" (your weights)" if note else "")
        if not codes:
            return finish(title, [], [f"No airports were found in {region}."])
        chosen = rank_candidates(ranked, codes).head(limit)
        also = partial_candidates(ranked, codes, limit)
        if chosen.empty:
            return finish(title, [], [
                f"No airport in {region} is both growing and above 50 on both pressure scores, "
                "so none is a candidate.", *note], also_worth_checking=[_figures(c, r) for c, r in also.iterrows()])
        figures = [_figures(code, row) for code, row in chosen.iterrows()] + [_typical_row(ranked)]
        return finish(title, figures, [*SCORE_CAVEATS, *note], list(chosen.index),
                      also_worth_checking=[_figures(code, row) for code, row in also.iterrows()])

    def rank_airports(measure: str, region: str = "us", order: str = "highest", limit: int = 5) -> str:
        """List the airports with the most or least of one figure, such as the longest taxi-out time or the
        fastest passenger growth. This sorts a single figure; it does not say where to invest.

        Args:
            measure: One of 'departing_passengers', 'growth', 'latest_year_growth', 'seats_filled',
                'taxi_out_time', 'air_traffic_delays', 'departures_per_runway', 'runways',
                'airfield_score', 'terminal_score' or 'extra_passengers'.
            region: 'new_england', 'us' for the whole country, or a two-letter state code such as 'MA'.
            order: 'highest' or 'lowest'.
            limit: How many airports to return, at most 10.
        """
        column = MEASURES.get((measure or "").strip().lower())
        if column is None:
            return failure(f"Cannot rank by {measure!r}; use one of: {', '.join(MEASURES)}")
        order = (order or "").strip().lower()
        if order not in ("highest", "lowest"):
            return failure(f"The order must be 'highest' or 'lowest', not {order!r}")
        try:
            codes = codes_in_region(con, region)
        except ValueError as problem:
            return failure(str(problem))
        limit = max(1, min(int(limit), MAX_LIMIT))
        label, fmt = next((label, fmt) for name, label, fmt in FIELDS if name == column)
        compared = scored[scored.eligible & scored.index.isin(codes)]
        values = compared[column].dropna().sort_values(ascending=order == "lowest", kind="stable")
        chosen = list(values.index[:limit])
        figures = [{"airport": code, "name": scored.loc[code, "name"], label: fmt(values[code])}
                   for code in chosen]
        everywhere = scored.loc[scored.eligible, column].median()
        if figures and not pd.isna(everywhere):
            figures.append({"airport": "Typical airport",
                            "name": f"Median of the {int(scored.eligible.sum())} airports compared",
                            label: fmt(everywhere)})
        where = _region_name(region)
        caveats = ["This sorts one figure on its own; it is not a recommendation to invest.",
                   f"Only airports with at least {config.MIN_PASSENGERS:,} departing passengers a year are listed."]
        left_out = len(compared) - len(values)
        if left_out:
            caveats.append(f"{left_out} airport{'s' if left_out > 1 else ''} in {where} lack this figure "
                           "and are left out.")
        if not chosen:
            caveats.append(f"No compared airport in {where} has this figure.")
        if column in ("airfield_score", "terminal_score"):
            caveats += SCORE_CAVEATS[:2]
        if column in ("taxi_out_min", "nas_delay_share"):
            caveats.append(SCORE_CAVEATS[2])
        if column == "extra_passengers_projected":
            caveats.append(SCORE_CAVEATS[3])
        caveats += [LEGAL_LIMITS[code] for code in chosen if code in LEGAL_LIMITS]
        return finish(f"{order.title()} {label.lower()}: {where}", figures, caveats, chosen)

    def compare_airports(codes: list[str]) -> str:
        """Compare airports side by side on traffic, growth, delays and the two pressure scores.

        Args:
            codes: Airport codes or names, such as ['LAX', 'Santa Ana'].
        """
        found, missing = [], []
        for text in codes:
            code = known(text)
            if code is None:
                missing.append(text)
            elif code not in found:
                found.append(code)
        if not found:
            return failure(f"None of these airports were found: {', '.join(codes)}")
        figures = [_figures(code, scored.loc[code]) for code in found] + [_typical_row(scored)]
        caveats = [*SCORE_CAVEATS, *(LEGAL_LIMITS[c] for c in found if c in LEGAL_LIMITS)]
        if missing:
            caveats.append(f"Not found, so left out: {', '.join(missing)}.")
        return finish("Airport comparison: " + ", ".join(found), figures, caveats, found, not_found=missing)

    def airport_profile(code: str) -> str:
        """Show one airport's traffic, growth, delays and pressure scores, with the typical airport for reference.

        Args:
            code: An airport code or name, such as 'SFO' or 'Boston'.
        """
        found = known(code)
        if found is None:
            return failure(f"No airport was found for {code!r}.")
        caveats = [*SCORE_CAVEATS, *([LEGAL_LIMITS[found]] if found in LEGAL_LIMITS else [])]
        figures = [_figures(found, scored.loc[found]), _typical_row(scored)]
        return finish(f"Airport profile: {found}", figures, caveats, [found])

    def route_mix_for(code: str) -> str:
        """Show how an airport's departures split between short and long haul and domestic and international.

        Args:
            code: An airport code or name, such as 'ANC' or 'Anchorage'.
        """
        found = known(code)
        if found is None:
            return failure(f"No airport was found for {code!r}.")
        mix = route_mix(con, found)
        row = {"airport": found, "name": scored.loc[found, "name"],
               "Long haul means": f"more than {config.LONG_HAUL_MILES:,} miles"}
        for key, label in (("passenger_flights", "passenger flights"), ("all_flights", "all flights")):
            part = mix[key]
            if part["departures"]:
                row[f"Departures a year, {label}"] = f"{part['departures']:,.0f}"
                row[f"Long-haul share of {label}"] = _pct(part["long_haul_share"])
                row[f"International share of {label}"] = _pct(part["international_share"])
        caveats = ["'All flights' includes cargo flights, which can be a large part of the total at some "
                   "airports; 'passenger flights' leaves them out.",
                   "Distances are measured between airports, not along the route flown.",
                   "Flights to US territories such as Puerto Rico count as domestic."]
        info = build_info(con)
        older = None
        routes_through = info.get("routes_through", info["data_through"])
        if routes_through != info["data_through"]:
            month = month_name(routes_through)
            older = f"Route figures through {month} (latest 12 months)"
            caveats.append(f"Route figures are older than the rest: they could not be updated and run through {month}.")
        return finish(f"Route mix: {found}", [row], caveats, [found], period_text=older)

    def current_activity(code: str) -> str:
        """Show the aircraft around an airport right now: how many, and how many are on the ground.

        Args:
            code: An airport code or name, such as 'SFO'.
        """
        found = known(code)
        if found is None:
            return failure(f"No airport was found for {code!r}.")
        status = right_now([found])[found]
        text = f"Live snapshot as of {status['as_of']}" if status["available"] else "Live data unavailable"
        return finish(f"Right now at {found}", [{"airport": found, "name": scored.loc[found, "name"]}],
                      [], period_text=text, live_known={found: status})

    return [top_candidates, rank_airports, compare_airports, airport_profile, route_mix_for, current_activity]
