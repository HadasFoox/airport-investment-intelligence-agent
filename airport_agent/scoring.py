"""The two pressure scores, the investment candidates and the typical-airport reference."""
import pandas as pd

from airport_agent.config import AIRFIELD_WEIGHTS, MIN_PASSENGERS, TERMINAL_WEIGHTS

YEARS_AHEAD = 5
MIDDLE = 50

INGREDIENTS = [*AIRFIELD_WEIGHTS, *TERMINAL_WEIGHTS]
LABELS = {
    "taxi_out_min": "taxi-out time",
    "nas_delay_share": "air traffic delay",
    "flights_per_runway_day": "flights per runway",
    "growth": "passenger growth",
    "load_factor": "how full flights are",
}


def _rank_0_to_100(values: pd.Series) -> pd.Series:
    """Position among the values present: lowest 0, highest 100, a lone value 50."""
    count = values.notna().sum()
    if count < 2:
        return values.where(values.isna(), 50.0)
    return (values.rank(method="average") - 1) / (count - 1) * 100


def _weighted(ranks: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Weighted sum of ranks; NaN when any ingredient is missing."""
    return sum(ranks[f"rank_{name}"] * weight for name, weight in weights.items())


def _reason(row: pd.Series) -> str | None:
    if row.country != "US":
        return "Not one of the 50 states or DC, so it is not compared"
    if row.passengers < MIN_PASSENGERS:
        return f"Under {MIN_PASSENGERS:,} passengers a year, so it is not scored"
    missing = [LABELS[name] for name in INGREDIENTS if pd.isna(row[name])]
    return f"No data for {', '.join(missing)}" if missing else None


def score_airports(metrics: pd.DataFrame) -> pd.DataFrame:
    """Add ranks, both scores, the five-year payoff and the candidate flag."""
    scored = metrics.copy()
    scored["eligible"] = (scored.country == "US") & (scored.passengers >= MIN_PASSENGERS)
    for name in INGREDIENTS:
        scored[f"rank_{name}"] = _rank_0_to_100(scored[name].where(scored.eligible))
    scored["airfield_score"] = _weighted(scored, AIRFIELD_WEIGHTS)
    scored["terminal_score"] = _weighted(scored, TERMINAL_WEIGHTS)
    scored["no_score_reason"] = pd.Series(
        [_reason(row) for _, row in scored.iterrows()], index=scored.index, dtype=object)

    scored["growth_5y"] = ((1 + scored.growth) ** YEARS_AHEAD - 1).where(scored.eligible)
    scored["extra_passengers_5y"] = scored.passengers * scored.growth_5y
    flight_growth_5y = ((1 + scored.flight_growth) ** YEARS_AHEAD - 1).where(scored.eligible)
    scored["extra_flights_5y"] = scored.flights_per_year * flight_growth_5y

    airfield_high = scored.airfield_score > MIDDLE
    terminal_high = scored.terminal_score > MIDDLE
    scored["is_candidate"] = scored.eligible & (scored.growth > 0) & (airfield_high | terminal_high)
    needs = pd.Series("Airfield", index=scored.index, dtype=object)
    needs[terminal_high & ~airfield_high] = "Terminal"
    needs[terminal_high & airfield_high] = "Terminal and airfield"
    scored["needs"] = needs.where(scored.is_candidate, None).astype(object)
    return scored


def rank_candidates(scored: pd.DataFrame, codes: list[str] | None = None) -> pd.DataFrame:
    """Candidates, best five-year growth first, optionally limited to some airports."""
    candidates = scored[scored.is_candidate]
    if codes is not None:
        candidates = candidates[candidates.index.isin(codes)]
    return candidates.sort_values("growth_5y", ascending=False)


def typical(scored: pd.DataFrame) -> dict[str, float]:
    """Median of each ingredient and score across the airports that are compared."""
    columns = [*INGREDIENTS, "airfield_score", "terminal_score"]
    return scored.loc[scored.eligible, columns].median().to_dict()
