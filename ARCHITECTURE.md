# Airport Investment Intelligence Agent: Architecture

## The question it answers

Where in the US would renovating or expanding an airport terminal pay off, because more flights and passengers are coming? The agent ranks **earning potential from traffic**. It does not estimate profit: it has no construction cost or revenue data.

## How it works

```
BTS public API + FAA runway API + BTS files
      │  refresh script (run weekly)
      ▼
DuckDB file: monthly totals and per-airport figures
      │  Python: scores and rankings
      ▼
Six tools ──► Gemini chooses a tool and explains the result ──► analyst
      ▲
OpenSky: aircraft around an airport right now (background only)
```

The interface is a Streamlit chat. Under each answer it shows the figures, sources and caveats used, with live aircraft counts in a separate box.

### The six tools

| Tool | Answers |
|---|---|
| Top candidates | Which airports in a region or state have the strongest case, with other weights if asked |
| Rank by one figure | Which airports have the most or least of something, such as taxi-out time |
| Compare airports | How named airports differ on traffic, growth, delays and scores |
| Airport profile | One airport's figures beside the typical airport |
| Route mix | Share of long-haul and international departures |
| Current activity | Aircraft around an airport right now |

Each is a typed Python function; the model sees its name, parameters and description.

### Code layout

```
app.py                  the chat screen
airport_agent/
  sources.py            fetching from the APIs and files
  load.py, refresh.py   building and updating the database
  metrics.py, scoring.py   figures, ranks, scores, candidates
  airports.py           finding an airport by code, city or name
  tools.py              the six tools
  agent.py              instructions, the tool-calling loop, voice
  live.py               OpenSky
  panel.py              "How we got this"
  config.py             weights, thresholds and limits
scripts/                refresh, terminal chat, answer check
tests/                  automated tests
```

## Scoring methodology

### Two scores, not one

An airport can be short of runway capacity, short of terminal capacity, or both, and the remedy differs. One blended number would hide which. So each airport gets two scores from 0 to 100.

| Score | Ingredient | What it measures | Weight |
|---|---|---|---|
| **Airfield pressure** | Taxi-out time | Average minutes from leaving the gate to take-off | 35% |
| | Air traffic system delays | Share of arrivals 15+ minutes late with a delay attributed to the air traffic system | 35% |
| | Departures per runway per day | Flights leaving, divided by runways of 5,000 ft or more | 30% |
| **Terminal pressure** | Passenger growth | Average yearly growth over three years | 60% |
| | Load factor | Share of departing seats filled | 40% |

### From raw figures to a score

1. Only US airports (50 states and DC) with at least 250,000 departing passengers a year are compared: 180 airports.
2. Each ingredient is ranked among them: the lowest is 0, the highest 100.
3. A score is the weighted sum of its ranks.

A score says **where an airport stands against other airports**. It is not a percentage of capacity used. A missing ingredient means no score, shown with the reason, never a zero.

### Which airports are candidates

An airport is a candidate when it is growing **and** both scores are above 50. Candidates are ordered by **extra passengers**: departing passengers today × the last three years' growth rate, repeated for five years.

- This favours size. A large airport growing slowly can outrank a small one growing fast, which matches the goal of added traffic after investment.
- The latest year is flagged, not overridden, when passengers fell, growth flattened, or growth jumped sharply.
- An airport lacking data from one source is listed separately, and only when it would rank among the results shown. Taxi-out time and delays come from the same source, so an airport without on-time data still appears there.

### Unmet demand

No public source publishes it. The agent says it is an estimate and reasons from congestion, full flights, growth and legal limits. It gives no unmet-demand number.

### Legal limits

At SNA, DCA, LGA and JFK, rules restrict flights, so demand may not turn into traffic. The answer says so.

### Signals considered and left out

- **Cancellations not caused by weather.** They mostly reflect airline operations, so they say little about whether an airport needs more room.
- **Peak-hour bottlenecks.** They need flight-by-flight analysis by time of day; average taxi-out time and delays stand in for them. A natural next step.
- **One blended score.** Replaced by two, so the kind of shortage stays visible.

## Where AI is used, and where it is not

| Done by Python and SQL (same input, same output) | Done by the AI model (Gemini) |
|---|---|
| Loading and cleaning the data | Understanding the question |
| Every figure, rank, score and projection | Choosing which tool to call |
| Who is a candidate, and the order | Explaining the result in plain language |
| Which caveats come with a result | Choosing which caveats matter for the question |

**Guardrails**
- The model is instructed to quote figures only from tool results, to do no arithmetic, and to call a tool again for each follow-up.
- The conversation keeps only questions and answers, so figures are looked up fresh.
- A check script asks the benchmark questions and lists any number in a reply that the tools never returned. In the latest runs there were none.

**What the guardrails do not guarantee.** These rules are instructions, not enforcement. The number check confirms a figure exists, not that it is attached to the right airport. In testing the model once stated a "may be limited" as a certainty; the instructions were tightened.

**Models.** Gemini 3.5 Flash Lite, with 3.1 Flash Lite as a backup. The larger Flash models (3.5 to 3.8) failed every attempt in a timed comparison, with server timeouts or rate limits, so the lighter models were chosen for reliability. In side-by-side runs the backup was weaker: it sometimes overstated a finding or reused earlier figures without looking them up again. With a paid quota, a larger model is one setting away.

**AI in development.** The code was written with an AI coding assistant (Claude Code). The scoring rules and design decisions were reviewed and decided by me.

## Key tradeoffs

| Decision | What it gains | What it costs |
|---|---|---|
| Data prepared in advance into one DuckDB file | Fast, repeatable answers; works without the data source being up | As fresh as the last build |
| Ranking airports against each other | No need for capacity figures, which are not public | Says nothing about absolute capacity |
| Two scores with fixed, visible weights | Explainable, and adjustable in the settings | The weights are judgment, not fitted to past investment results |
| Both scores above 50 | Short, defensible list | Airports strong on one side only are left out |
| Projecting three years of growth | Simple and easy to check | A one-off surge or slump carries forward |
| Fixed tools; the model writes no queries | Every figure is calculated the same, tested way | Questions outside the tools cannot be answered |
| A plain tool-calling loop, no agent framework | Little code, easy to follow | No built-in planning or saved state |
| Live data as background only (OpenSky, no key) | Never distorts a ranking; the app works without it | Adds little to the decision; volunteer receivers can undercount |

## Data and its limits

| Source | How it is fetched | Used for |
|---|---|---|
| BTS T-100 Segment Summary by Origin Airport | **Public API** (data.bts.gov) | Passengers, flights, seats, growth |
| FAA runway records from USDOT | **Public API** (map services) | Runways |
| OpenSky Network | **Public API**, during the chat | Live aircraft counts |
| BTS T-100 Segment (All Carriers) | Download, by script | Route destinations and distances |
| BTS On-Time Performance | Download, by script | Taxi-out time, delays |
| OurAirports | Published file, by script | Names, locations, states |

- Data currently runs through August 2026.
- Taxi-out and delay figures cover US domestic flights of reporting airlines only.
- There is no data on gates or floor space, so **terminal pressure is the weaker score**.
- Passenger figures count people leaving an airport, not arriving.
- Departures per runway ignores runway layout.

### How the data is gathered

`scripts/refresh.py` fetches everything over HTTP and rebuilds the database; nothing is handled by hand.
It first asks the BTS API for its newest month, so a run with nothing new costs one request.

**APIs where they exist, downloads where they do not.** The figures behind growth, load factor and traffic come
from BTS's public data API, and runways from FAA records served by USDOT. We found no public API for two things
the assignment needs: route distances (share of long-haul flights) and taxi-out times and delays (the airfield
score). The script fetches those as files, from the request BTS's download page makes and from its monthly
archive. The page download is the fragile step, so it is not allowed to block an update: if it fails, everything else is
refreshed, the older route figures are kept and labelled with their date, and a file downloaded by hand is used
if one is provided. Route figures affect the long-haul and international shares only, never a score.

## Path to production

- **Open-ended exploration:** let the model write read-only queries for questions no tool covers, with file access switched off and the answers labelled as unverified.
- **Data:** run the refresh on a schedule with alerts when it fails, with checks for missing months and unknown airport codes; a history of builds so rankings can be compared over time.
- **Better signals:** gate and terminal floor space, construction costs, airline and master-plan data, to move from earning potential to return on investment.
- **Model quality:** an automated set of questions with expected answers, run on every change; a check that each figure is attached to the right airport.
- **Service:** user accounts, request logging, cost limits, and a paid live-data provider if live conditions prove useful.
