# Airport Investment Intelligence Agent

A chat assistant for investment analysts: **where would renovating or expanding a US airport terminal pay off?**
It ranks airports on traffic growth and congestion from public flight data, and explains the result in plain language.

How it works, how airports are scored and where AI is used: [ARCHITECTURE.md](ARCHITECTURE.md).

## Run it

You need [Docker](https://www.docker.com/products/docker-desktop/) and a [Google AI Studio](https://aistudio.google.com/) API key.
Everything else is installed inside the container, and the database is included, so there is nothing to download.

```bash
echo "GEMINI_API_KEY=your-key-here" > .env
docker compose up --build
```

Open http://localhost:8501; only your own computer can reach it. Stop it with Ctrl+C.
If that port is taken, use `PORT=8600 docker compose up` and open port 8600.

## What to ask

- Which airports in New England are strong candidates for terminal expansion?
- Compare LA and Santa Ana airport congestion levels.
- What is the percentage of long haul flights out of Anchorage airport?
- What is the unmet flight demand in SFO airport and why?

And beyond those:

- Which airports have the longest taxi-out times?
- Which airports in New England would be candidates if passenger growth counted for 80%?

You can also record a question with "Or ask by voice"; the app shows what it heard before answering.

Follow-up questions work, for example "What about the second one?". "New chat" starts over.
Under each answer, **How we got this** shows the figures, sources and caveats.

## If answers are slow or fail

Answers usually take around 10 seconds. The app uses Gemini 3.5 Flash Lite and switches to Gemini 3.1 Flash Lite
when the first is busy or out of quota. If both are, ask again in a minute.
Both model names are in `airport_agent/config.py`.

## Tests

```bash
docker compose run --rm app pytest -q                          # makes no calls to outside services
docker compose run --rm app python scripts/check_answers.py    # asks the real model; lists any number the data did not provide
```

## Updating the data

The included database runs through August 2026. One command fetches the data and rebuilds it, and a second restarts the app
with the new database:

```bash
docker compose run --rm -v "$PWD/data:/app/data" app python scripts/refresh.py
docker compose up --build
```

- **Traffic per airport** comes from the BTS public API and **runways** from the FAA records USDOT serves.
  Route distances and on-time performance have no public API, so the script downloads those BTS files.
- **A first run with no files** takes a while, mostly the on-time files (about 30 MB a month, 12 months; BTS
  can take 5 minutes for each). On a laptop, stop it from sleeping while it runs, for example by putting `caffeinate -i ` before the command on a Mac.
- **Later runs** first ask for the newest month. If there is nothing new, nothing else happens.
- **If a fetch fails,** the run stops and the current database is left as it was. Run it again.
- **The exception is route detail** (destinations and distances), which comes from BTS's download page and is
  the step most likely to break. If only that fails, everything else still updates, the older route figures
  are kept, the run prints a warning, and answers that use them say how far they run.
- `--all` downloads the route and on-time files again, to pick up corrections BTS made to earlier months.

Normally nothing is downloaded or placed by hand. Files are kept in `data/cache/`.

**If the route download stays broken,** get the file yourself and the script will use it:

1. Search BTS TranStats for "T-100 Segment (All Carriers)" and open its download page.
2. Choose all geography, the year, all periods, and the fields that give these columns: YEAR, MONTH,
   ORIGIN, DEST, CLASS, DEPARTURES_PERFORMED, SEATS, PASSENGERS, DISTANCE.
3. Save the zip as `data/cache/t100/t100_<year>.zip`, for example `t100_2026.zip`. Do this for each year
   the latest 12 months touch.
4. Run the update command again.

BTS publishes monthly, on no fixed day, so a weekly run is enough. With cron, every Monday:

```bash
0 6 * * 1 cd /path/to/project && docker compose run --rm -T -v "$PWD/data:/app/data" app python scripts/refresh.py && docker compose up -d --build
```

## Scoring settings

Weights, thresholds and limits are all in `airport_agent/config.py`.
