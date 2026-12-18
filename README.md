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

Answers usually take around 10 seconds. The app uses Gemini 3.5 Flash Lite and switches to Gemini 3.1 Flash Lite
when the first is busy or out of quota. If both are, ask again in a minute.
Both model names are in `airport_agent/config.py`.

## Tests

```bash
pytest -q                          # no key or network needed
python scripts/check_answers.py    # asks the real model; lists any number the data did not provide
```

## Updating the data

The included database runs through August 2026. One command fetches the data and rebuilds it:

```bash
python scripts/refresh.py
```

- **Traffic per airport** comes from the BTS public API and **runways** from the FAA records USDOT serves.
  Route distances and on-time performance have no public API, so the script downloads those BTS files.
- **A first run with no files** takes a while, mostly the on-time files (about 30 MB a month, 12 months; BTS
  can take 5 minutes for each). On a laptop, stop it from sleeping: `caffeinate -i python scripts/refresh.py` on a Mac.
- **Later runs** first ask for the newest month. If there is nothing new, nothing else happens.
- **If a fetch fails,** the run stops and the current database is left as it was. Run it again.
- `--all` downloads the route and on-time files again, to pick up corrections BTS made to earlier months.

Nothing is downloaded or placed by hand. Files are kept in `data/cache/`.

BTS publishes monthly, on no fixed day, so a weekly run is enough. With cron, every Monday:

```bash
0 6 * * 1 cd /path/to/project && .venv/bin/python scripts/refresh.py
```

## Scoring settings

Weights, thresholds and limits are all in `airport_agent/config.py`.
