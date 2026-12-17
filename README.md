# Airport Investment Intelligence Agent

A chat assistant for investment analysts: **where would renovating or expanding a US airport terminal pay off?**
It ranks airports on traffic growth and congestion from public flight data, and explains the result in plain language.

How it works, how airports are scored and where AI is used: [ARCHITECTURE.md](ARCHITECTURE.md).

## Run it

You need Python 3.11 or newer and a [Google AI Studio](https://aistudio.google.com/) API key.
The database is included, so there is nothing to download.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
echo "GEMINI_API_KEY=your-key-here" > .env
streamlit run app.py
```

The app opens at http://localhost:8501 and only accepts connections from your own computer.

## What to ask

- Which airports in New England are strong candidates for terminal expansion?
- Compare LA and Santa Ana airport congestion levels.
- What is the percentage of long haul flights out of Anchorage airport?
- What is the unmet flight demand in SFO airport and why?

You can also record a question with "Or ask by voice"; the app shows what it heard before answering.

Follow-up questions work, for example "What about the second one?". "New chat" starts over.
Under each answer, **How we got this** shows the figures, sources and caveats.

## If answers are slow or fail

The app uses Gemini 3.8 Flash and switches to Gemini 3.5 Flash Lite when the first is busy or out of quota.
The first answer can then take 30 seconds or more. If both are busy, ask again in a minute.
Both model names are in `airport_agent/config.py`.

## Tests

```bash
pytest -q                          # no key or network needed
python scripts/check_answers.py    # asks the real model; lists any number the data did not provide
```

## Updating the data

The included database runs through September 2026. To rebuild it:

1. In a browser, open [BTS TranStats](https://www.transtats.bts.gov/) and find **T-100 Segment (All Carriers)**
   (Air Carrier Statistics). Download one file per year with these fields: `YEAR`, `MONTH`, `ORIGIN`, `DEST`,
   `CLASS`, `DEPARTURES_PERFORMED`, `SEATS`, `PASSENGERS`, `DISTANCE`. Save the zip files in `data/raw/t100/`.
   You need the latest 12 months, the 12 before them, and the same 12 months three years earlier.
2. Fetch the airport, runway and on-time files, then build:

```bash
python scripts/download.py
python scripts/build_db.py
```

The build stops with a message if a month is missing, and prints any airport code it could not match.
BTS downloads can be slow; a failed file can be saved by hand in the folder the script names.

## Scoring settings

Weights, thresholds and limits are all in `airport_agent/config.py`.
