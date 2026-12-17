"""Ask the agent the benchmark questions for real and list any number in a reply the tools never gave.

Needs GEMINI_API_KEY in .env (never printed). Makes real Gemini calls, and OpenSky calls for live counts.
Usage: python scripts/check_answers.py
"""
import json
import re

QUESTIONS = [
    "Which airports in New England are strong candidates for terminal expansion?",
    "Compare LA and Santa Ana airport congestion levels.",
    "What is the percentage of long haul flights out of Anchorage airport?",
    "What is the unmet flight demand in SFO airport and why?",
]
FOLLOW_UP = "Boston's latest year was down. Does that change the picture, and what is happening there right now?"
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> set[str]:
    """The numbers in a text, without thousands commas, percent signs or trailing dots."""
    return {match.rstrip(",").replace(",", "") for match in NUMBER.findall(text)}


def unmatched(reply: str, evidence: list[dict]) -> list[str]:
    """Numbers in the reply that appear nowhere in the evidence, sorted."""
    return sorted(numbers_in(reply) - numbers_in(json.dumps(evidence)))


def main() -> None:
    import duckdb
    from dotenv import load_dotenv
    from google import genai

    from airport_agent import config
    from airport_agent.agent import answer
    from airport_agent.live import LiveFeed

    load_dotenv()
    client = genai.Client()  # reads GEMINI_API_KEY from the environment
    con = duckdb.connect(str(config.DB_PATH), read_only=True)
    chats = [([], question) for question in QUESTIONS]
    for history, question in chats:
        live = LiveFeed()
        reply, history, evidence = answer(client, con, live, history, question)
        print(f"\n=== {question}\n{reply}\n--- tools used: {[e['title'] for e in evidence]}")
        print(f"--- numbers not in the evidence: {unmatched(reply, evidence) or 'none'}")
        if question == QUESTIONS[0]:
            reply, _, evidence = answer(client, con, live, history, FOLLOW_UP)
            print(f"\n=== follow-up: {FOLLOW_UP}\n{reply}\n--- tools used: {[e['title'] for e in evidence]}")
            print(f"--- numbers not in the evidence: {unmatched(reply, evidence) or 'none'}")


if __name__ == "__main__":
    main()
