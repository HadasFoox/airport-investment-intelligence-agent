"""The two pressure scores, the investment candidates and the typical-airport reference."""
import pandas as pd

from airport_agent.config import (AIRFIELD_WEIGHTS, CANDIDATE_MIN_SCORE, FLAT_RATIO, JUMP_MIN_GAP,
                                  JUMP_RATIO, MIN_PASSENGERS, PARTIAL_MAX_MISSING, PROJECTION_YEARS, SHARED_SOURCE,
                                  TERMINAL_WEIGHTS)

INGREDIENTS = [*AIRFIELD_WEIGHTS, *TERMINAL_WEIGHTS]
LABELS = {
    "taxi_out_min": "taxi-out time",
    "nas_delay_share": "air traffic delay",
    "flights_per_runway_day": "departures per runway",
    "growth": "passenger growth",
    "load_factor": "how full flights are",
}


def _rank_0_to_100(values: pd.Series) -> pd.Series:
    """Position among the values present: lowest 0, highest 100, a lone value 50."""
    count = values.notna().sum()
    if count < 2:
        return values.where(values.isna(), 50.0)
    return (values.rank(method="average") - 1) / (count - 1) * 100


def _checked(weights: dict[str, float], defaults: dict[str, float], which: str) -> dict[str, float]:
    if set(weights) != set(defaults):
        raise ValueError(f"The {which} weights must be given for exactly: {', '.join(defaults)}")
    if any(w < 0 for w in weights.values()) or abs(sum(weights.values()) - 1) > 1e-6:
        raise ValueError(f"The {which} weights must not be negative and must add up to 1")
    return weights


def _weighted(ranks: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Weighted sum of ranks; NaN when any ingredient is missing."""
    return sum(ranks[f"rank_{name}"] * weight for name, weight in weights.items())


def _reason(row: pd.Series) -> str | None:
    if row.country != "US":
        return "Not one of the 50 states or DC, so it is not compared"
    if row.passengers < MIN_PASSENGERS:
        return f"Under {MIN_PASSENGERS:,} departing passengers a year, so it is not scored"
    missing = [LABELS[name] for name in INGREDIENTS if pd.isna(row[name])]
    return f"No data for {', '.join(missing)}" if missing else None


def _trend_note(row: pd.Series) -> str | None:
    """Flag a latest year that jumped, dipped or flattened against the earlier trend."""
    growth, latest, before = row.growth, row.latest_year_growth, row.growth_before_latest
    if pd.isna(latest):
        return None
    if (not pd.isna(before) and latest > JUMP_RATIO * max(before, 0)
            and latest - before > JUMP_MIN_GAP):
        return (f"Growth jumped to {latest:.1%} in the latest year, against {before:.1%} a year on average over the two years before; "
                f"the score and the projection use the full three-year rate of {growth:.1%}")
    if pd.isna(growth) or growth <= 0:
        return None
    if latest < 0:
        return (f"Passengers fell {abs(latest):.1%} in the latest year, "
                f"after growing {growth:.1%} a year over three years")
    if latest < growth * FLAT_RATIO:
        return (f"Growth slowed to {latest:.1%} in the latest year, "
                f"against {growth:.1%} a year over three years")
    return None


def score_airports(metrics: pd.DataFrame, airfield_weights: dict[str, float] | None = None,
                   terminal_weights: dict[str, float] | None = None) -> pd.DataFrame:
    """Add ranks, both scores, the five-year payoff and the candidate flag.

    Weights default to the settings; a conversation may pass its own.
    """
    airfield = _checked(airfield_weights or AIRFIELD_WEIGHTS, AIRFIELD_WEIGHTS, "airfield")
    terminal = _checked(terminal_weights or TERMINAL_WEIGHTS, TERMINAL_WEIGHTS, "terminal")
    scored = metrics.copy()
    scored["eligible"] = (scored.country == "US") & (scored.passengers >= MIN_PASSENGERS)
    for name in INGREDIENTS:
        scored[f"rank_{name}"] = _rank_0_to_100(scored[name].where(scored.eligible))
    scored["airfield_score"] = _weighted(scored, airfield)
    scored["terminal_score"] = _weighted(scored, terminal)
    scored["no_score_reason"] = pd.Series(
        [_reason(row) for _, row in scored.iterrows()], index=scored.index, dtype=object)

    scored["growth_projected"] = ((1 + scored.growth) ** PROJECTION_YEARS - 1).where(scored.eligible)
    scored["extra_passengers_projected"] = scored.passengers * scored.growth_projected
    flight_growth_projected = ((1 + scored.flight_growth) ** PROJECTION_YEARS - 1).where(scored.eligible)
    scored["extra_flights_projected"] = scored.flights_per_year * flight_growth_projected

    airfield_high = scored.airfield_score > CANDIDATE_MIN_SCORE
    terminal_high = scored.terminal_score > CANDIDATE_MIN_SCORE
    scored["is_candidate"] = scored.eligible & (scored.growth > 0) & airfield_high & terminal_high
    scored["trend_note"] = pd.Series(
        [_trend_note(row) for _, row in scored.iterrows()], index=scored.index, dtype=object)
    return scored


def rank_candidates(scored: pd.DataFrame, codes: list[str] | None = None) -> pd.DataFrame:
    """Candidates, most extra passengers in five years first, optionally limited to some airports."""
    candidates = scored[scored.is_candidate]
    if codes is not None:
        candidates = candidates[candidates.index.isin(codes)]
    return candidates.sort_values("extra_passengers_projected", ascending=False)


def partial_candidates(scored: pd.DataFrame, codes: list[str] | None = None, limit: int = 5) -> pd.DataFrame:
    """Airports with missing data that are still worth a look, listed apart from the candidates.

    Only airports that are growing, lack data from at most PARTIAL_MAX_MISSING sources, have every
    score they do have above CANDIDATE_MIN_SCORE, and would rank among the top `limit`
    results by extra passengers (any amount when fewer than `limit` candidates exist).
    """
    sources = scored[INGREDIENTS].isna().T.groupby(lambda name: SHARED_SOURCE.get(name, name)).any()
    missing = sources.sum()
    airfield, terminal = scored.airfield_score, scored.terminal_score
    partial = scored[scored.eligible & (missing >= 1) & (missing <= PARTIAL_MAX_MISSING)
                     & (scored.growth > 0)
                     & (airfield.isna() | (airfield > CANDIDATE_MIN_SCORE))
                     & (terminal.isna() | (terminal > CANDIDATE_MIN_SCORE))
                     & (airfield.notna() | terminal.notna())]
    if codes is not None:
        partial = partial[partial.index.isin(codes)]
    candidates = rank_candidates(scored, codes)
    cutoff = candidates.extra_passengers_projected.iloc[limit - 1] if len(candidates) >= limit else 0
    partial = partial[partial.extra_passengers_projected >= cutoff]
    return partial.sort_values("extra_passengers_projected", ascending=False)


def typical(scored: pd.DataFrame) -> dict[str, float]:
    """Median of each ingredient and score across the airports that are compared."""
    columns = [*INGREDIENTS, "airfield_score", "terminal_score"]
    return scored.loc[scored.eligible, columns].median().to_dict()
