"""Talk to the agent in the terminal (until the app exists). Type 'quit' to leave.

Needs a Gemini key in .env. Usage: python scripts/chat.py
"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # so `python scripts/...` finds the app

import duckdb  # noqa: E402

from airport_agent import config  # noqa: E402
from airport_agent.agent import answer, make_client  # noqa: E402
from airport_agent.live import LiveFeed  # noqa: E402


def main() -> None:
    logging.getLogger("google_genai").setLevel(logging.ERROR)
    client = make_client()
    con = duckdb.connect(str(config.DB_PATH), read_only=True)
    live, history = LiveFeed(), []
    print("Ask about US airports. Type 'quit' to leave.")
    while True:
        try:
            question = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question.lower() in ("quit", "exit"):
            break
        if not question:
            continue
        reply, history, evidence = answer(client, con, live, history, question)
        print(f"\nAgent: {reply}")
        for record in evidence:
            print(f"\n  [Looked at: {record['title']} | {record['period']}]")
            for code, status in record.get("right_now", {}).items():
                print(f"  Right now at {code}: " + (
                    f"{status['aircraft']} aircraft, {status['on_ground']} on the ground ({status['as_of']})"
                    if status["available"] else "live data unavailable"))


if __name__ == "__main__":
    main()
