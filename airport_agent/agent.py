"""One question in, one answer out: Gemini picks the tools, the tools do the numbers."""
import logging
import os
import time
from collections.abc import Mapping

import duckdb
import httpx2
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

from airport_agent import config
from airport_agent.live import LiveFeed
from airport_agent.tools import make_tools

MAX_TOOL_CALLS = 9
ACCOUNT_APOLOGY = ("The AI service turned down the app's key, or its account is out of credit. "
                   "Whoever set up the app needs to check it.")
ACCOUNT_PROBLEMS = (400, 401, 402, 403)  # another model would fail the same way
log = logging.getLogger(__name__)
TRANSCRIBE = ("Write down exactly what is said in this recording about airports. Reply with the words only. "
              "If there is no speech, reply with nothing.")
APOLOGY = "Sorry, I couldn't get an answer just now. Please try again in a moment."
INSTRUCTIONS = """\
You help investment analysts decide which US airports would repay a terminal renovation or expansion because \
more flights and passengers are coming. Your readers are not technical. You rank earning potential from \
traffic and congestion; you do not know construction costs or profit.

How to answer
- Open with a direct answer in one or two sentences: which airports are strongest, which of two is more \
congested, what most likely drives the demand. If the figures do not settle the question, say so there.
- Then explain why, in one short bullet per airport or per reason. In each, give the few figures that decide \
the matter and what it means for an investor (for example how a figure compares with the typical airport).
- In each bullet give at most three figures, the ones that differ most from typical.
- Give reasons only from the figures; never add outside explanations.
- Every figure you have is also shown under your answer, so do not list them all. Be concise and direct: aim \
for 100 to 180 words (under 200 unless comparing 3+ airports). End with the one or two caveats that matter \
most, in a single short paragraph.
- Name every airport the result lists. If there are more than five, name them all and explain the strongest.
- Use figures only from tool results. Never work out, recall or invent a number, and do no arithmetic: quote \
figures exactly as given. If a figure you need is missing, call a tool or say it is not available.
- Call a tool again for every follow-up question about an airport, including "why" questions.
- Write in plain language for an investor. Never name a tool, function, database, column, or internal field \
name (for example, never write "also_worth_checking"). Describe the data instead, e.g. "US government flight \
data through" followed by the month the result gives.
- The right-now aircraft counts are not government data: they come from volunteer-run receivers.
- In the first answer, state the period the figures cover and briefly include the caveats that matter. When \
you talk about scores, note that they compare airports with each other and are not a measure of capacity.
- In a follow-up, answer only what is new, usually in under 100 words. Do not repeat the period, caveats, \
aircraft counts or how the scores work if an earlier reply in this conversation already gave them, unless the \
person asks. Do add a caveat that is new, such as a legal limit at an airport not discussed before.
- For where to invest or which airports are strong candidates, use the candidate search. For which airports \
have the most or least of one figure, use the ranking by that figure, and say it is not a recommendation.
- Change the scoring weights only when the person asks to, and say which weights the answer used.
- Do not overstate. Where a result says something may or could happen, keep "may" or "could". Do not call a \
score or figure high or low when it is close to typical; say it is close to typical. Never say there is an urgent or proven need for space; say the figures suggest \
or point to pressure.
- When a result notes a dip, flattening, or sharp jump in the latest year, mention it next to that airport. \
When an airport has no score, say why.
- If a result lists airports under also_worth_checking, mention them separately as airports with incomplete \
data. If that list is empty, do not mention it.
- There is no published number for unmet demand. When asked about it, open with the words "My estimate is", \
followed by what most likely drives the demand. Reason only from the tool figures: airfield congestion, how full flights are, traffic growth, and any legal \
limits. Never give a precise unmet-demand number.
- The live aircraft count (right now) is background shown in its own box. Mention it only when asked about \
current activity, say when it was taken, and never let it change a score, ranking, or recommendation. If \
live data is unavailable, say that and carry on.
- If an airport or region is not found, say so and ask what they meant. Politely decline questions not about \
airports and air traffic.
"""


KEY_NAMES = ("GEMINI_API_KEY", "GOOGLE_AI_API_KEY", "GOOGLE_API_KEY")


class MissingKey(RuntimeError):
    """There is no Gemini API key to use."""


def api_key(environment: Mapping[str, str]) -> str:
    for name in KEY_NAMES:
        if environment.get(name, "").strip():
            return environment[name].strip()
    raise MissingKey(f"No Gemini API key found. Put {KEY_NAMES[0]}=<your key> in the .env file.")


def make_client() -> genai.Client:
    """The Gemini client, using the key from the environment or the project's .env file."""
    load_dotenv(config.ROOT / ".env")
    return genai.Client(api_key=api_key(os.environ),
                        http_options=types.HttpOptions(timeout=config.GEMINI_TIMEOUT_SECONDS * 1000))


def _contents(history: list[dict], question: str) -> list[types.Content]:
    turns = [*history, {"role": "user", "text": question}]
    return [types.Content(role=turn["role"], parts=[types.Part.from_text(text=turn["text"])]) for turn in turns]


class ModelHealth:
    """Remembers that the main model just failed, so the next questions do not wait for it again."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self._rest_until = 0.0

    def failed(self) -> None:
        self._rest_until = self.clock() + config.MAIN_MODEL_REST_MIN * 60

    def order(self) -> tuple[str, str]:
        if self.clock() < self._rest_until:
            return config.FALLBACK_MODEL, config.MODEL
        return config.MODEL, config.FALLBACK_MODEL


HEALTH = ModelHealth()  # shared by all conversations: an outage affects them all


class _NoAnswer(Exception):
    def __init__(self, apology: str):
        super().__init__(apology)
        self.apology = apology


def _ask(client, contents, settings, health: ModelHealth, before_each=lambda: None):
    """Ask the main model, or the backup when it is busy or unavailable."""
    for model in health.order():
        before_each()
        try:
            return client.models.generate_content(model=model, contents=contents, config=settings)
        except (errors.APIError, httpx2.HTTPError, OSError) as problem:
            code = getattr(problem, "code", None)
            log.warning("%s did not answer: %s %s", model, type(problem).__name__, code or "")
            if code in ACCOUNT_PROBLEMS:
                raise _NoAnswer(APOLOGY if code == 400 else ACCOUNT_APOLOGY)
            if model == config.MODEL:
                health.failed()
    raise _NoAnswer(APOLOGY)


def transcribe(client, audio: bytes, mime_type: str = "audio/wav", health: ModelHealth | None = None) -> str | None:
    """The words in a recording: empty when there were none, None when the service could not be reached."""
    contents = [types.Part.from_bytes(data=audio, mime_type=mime_type), TRANSCRIBE]
    try:
        response = _ask(client, contents, None, health or HEALTH)
    except _NoAnswer:
        return None
    return (response.text or "").strip()


def answer(client, con: duckdb.DuckDBPyConnection, live: LiveFeed, history: list[dict],
           question: str, health: ModelHealth | None = None) -> tuple[str, list[dict], list[dict]]:
    """The reply, the history including this turn, and the evidence the tools gathered.

    The history holds only questions and answers, so a follow-up looks its figures up again.
    If the main model is busy or unavailable the backup answers. A failed call returns an
    apology and the history unchanged.
    """
    evidence: list[dict] = []
    settings = types.GenerateContentConfig(
        system_instruction=INSTRUCTIONS,
        tools=make_tools(con, evidence, live),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(maximum_remote_calls=MAX_TOOL_CALLS))
    try:
        response = _ask(client, _contents(history, question), settings, health or HEALTH,
                        before_each=evidence.clear)  # a failed attempt may have used tools before it failed
    except _NoAnswer as problem:
        return problem.apology, history, []
    reply = (response.text or "").strip()
    if not reply:
        return APOLOGY, history, []
    return reply, [*history, {"role": "user", "text": question}, {"role": "model", "text": reply}], evidence
