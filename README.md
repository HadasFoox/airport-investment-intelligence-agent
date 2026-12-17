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

The included database runs through September 2026. One command fetches the data and rebuilds it:

```bash
python scripts/refresh.py
```

- **A first run with no files** fetches all the history the scoring needs: the latest 12 months, the 12 before,
  and the same 12 three years earlier. BTS is slow, so allow plenty of time.
- **Later runs** check for a newer month and fetch only what is missing. If nothing is new, nothing changes.
- **If a download fails,** the run stops and the current database is left as it was. Run it again.
- `--all` fetches every file again, to pick up corrections BTS made to earlier months.

Nothing is downloaded or placed by hand. Files are kept in `data/cache/`.

To repeat it monthly, schedule the command, for example with cron on the 1st of each month:

```bash
0 6 1 * * cd /path/to/project && .venv/bin/python scripts/refresh.py
```

## Scoring settings

Weights, thresholds and limits are all in `airport_agent/config.py`.
