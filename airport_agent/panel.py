"""Turning the evidence behind an answer into what the analyst reads on screen."""
from airport_agent import config
from airport_agent.scoring import LABELS
from airport_agent.tools import month_name

LONG_TEXT = ("Note", "Why there is no score", "Why there is no airfield score", "Why there is no terminal score")


def _unique(values) -> list:
    return list(dict.fromkeys(values))


def _table(rows: list[dict]) -> str:
    """One column per airport, one line per figure; long explanations go underneath."""
    if not rows:
        return ""
    labels = _unique(label for row in rows for label in row if label not in ("airport", "name", *LONG_TEXT))
    lines = []
    if labels:
        lines += ["|  | " + " | ".join(row["airport"] for row in rows) + " |",
                  "|---" * (len(rows) + 1) + "|"]
        lines += [f"| {label} | " + " | ".join(str(row.get(label, "–")) for row in rows) + " |"
                  for label in labels]
    notes = [f"- {row['airport']}: {row[key]}" for row in rows for key in LONG_TEXT if row.get(key)]
    return "\n".join(lines + ([""] if lines and notes else []) + notes)


def panel_markdown(evidence: list[dict]) -> str:
    """The "How we got this" panel; empty when the answer used no data."""
    if not evidence:
        return ""
    parts = ["#### What we looked at"]
    for record in evidence:
        parts += [f"**{record['title']}**", _table(record["figures"])]
        if record.get("also_worth_checking"):
            parts += ["*Also worth checking (incomplete data)*", _table(record["also_worth_checking"])]
    parts.append("#### Data")
    parts.append("\n".join(f"- {line}" for line in _unique(
        [record["period"] for record in evidence] + [s for record in evidence for s in record["sources"]])))
    caveats = _unique(c for record in evidence for c in record["caveats"])
    if caveats:
        parts += ["#### Keep in mind", "\n".join(f"- {caveat}" for caveat in caveats)]
    return "\n\n".join(part for part in parts if part)


def live_lines(evidence: list[dict]) -> list[str]:
    """One line per airport with its latest live snapshot."""
    latest = {code: status for record in evidence for code, status in record.get("right_now", {}).items()}
    return [f"{code}: {s['aircraft']} aircraft nearby, {s['on_ground']} on the ground, "
            f"{s['airborne']} in the air (as of {s['as_of']})" if s["available"]
            else f"{code}: live data unavailable" for code, s in latest.items()]


def about_markdown(data_through: str) -> str:
    """The sidebar: how airports are scored and what the figures cover."""
    def weights(chosen: dict[str, float]) -> str:
        return "\n".join(f"- {LABELS[name]}: {weight:.0%}" for name, weight in chosen.items())

    return "\n\n".join([
        f"**Data through {month_name(data_through)}**",
        "**Airfield pressure**", weights(config.AIRFIELD_WEIGHTS),
        "**Terminal pressure**", weights(config.TERMINAL_WEIGHTS),
        "**Who is a candidate**",
        f"Growing, and above {config.CANDIDATE_MIN_SCORE} on both scores. Only US airports with at least "
        f"{config.MIN_PASSENGERS:,} departing passengers a year are compared.",
        "**Limits**",
        "- Scores compare airports with each other; they do not measure capacity.\n"
        "- No data on gates, floor space or construction costs.\n"
        "- Delay figures cover US domestic flights only.",
    ])
