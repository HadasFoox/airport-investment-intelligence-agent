"""The chat screen. Run with: streamlit run app.py"""
import logging
import os

import duckdb
import streamlit as st

from airport_agent import agent, config
from airport_agent.live import LiveFeed
from airport_agent.metrics import StaleDatabase, build_info, stored_metrics
from airport_agent.panel import about_markdown, live_lines, panel_markdown

EXAMPLES = [
    "Which airports in New England are strong candidates for terminal expansion?",
    "Compare LA and Santa Ana airport congestion levels.",
    "What is the percentage of long haul flights out of Anchorage airport?",
    "What is the unmet flight demand in SFO airport and why?",
]


@st.cache_resource
def opened(path: str) -> dict:
    return {}


def database(path: str) -> duckdb.DuckDBPyConnection:
    """The open database, reopened when a refresh has replaced the file."""
    held, version = opened(path), os.stat(path).st_mtime_ns
    if held.get("version") != version:
        if "con" in held:
            held["con"].close()  # DuckDB keeps serving the old file while any handle on it is open
        held.update(con=duckdb.connect(path, read_only=True), version=version)
    return held["con"]


@st.cache_resource
def gemini():
    return agent.make_client()


def plain(text: str) -> str:
    return text.replace("$", "\\$")  # otherwise the screen reads dollar amounts as maths


def show(turn: dict, earlier: list[dict]) -> None:
    """One question and its answer. `earlier` is the evidence already on screen above it."""
    with st.chat_message("user"):
        st.markdown(plain(turn["question"]))
    with st.chat_message("assistant"):
        st.markdown(plain(turn["reply"]))
        lines = live_lines(turn["evidence"], earlier)
        if lines:
            with st.container(border=True):
                st.markdown("**Right now (not part of the score)**\n\n" + "\n".join(f"- {line}" for line in lines))
        panel = panel_markdown(turn["evidence"], earlier)
        if panel:
            with st.expander("How we got this"):
                st.markdown(plain(panel))


def new_chat() -> None:
    st.session_state.history = []
    st.session_state.turns = []
    st.session_state.live = LiveFeed()


st.set_page_config(page_title="Airport Investment Intelligence", page_icon="✈️")
st.title("Airport Investment Intelligence")

if not config.DB_PATH.exists():
    st.error("The flight database is missing. Fetch the data and build it with `python scripts/refresh.py`.")
    st.stop()
con = database(str(config.DB_PATH)).cursor()
try:
    stored_metrics(con)
    client = gemini()
except (StaleDatabase, agent.MissingKey) as problem:
    st.error(str(problem))
    st.stop()

if "turns" not in st.session_state:
    new_chat()

with st.sidebar:
    st.button("New chat", on_click=new_chat)
    st.markdown(about_markdown(build_info(con)["data_through"]))

conversation = st.container()  # keeps every message above the voice recorder
with conversation:
    if not st.session_state.turns:
        st.markdown("Ask where expanding a US airport would pay off. For example:\n\n"
                    + "\n".join(f"- {example}" for example in EXAMPLES))
    above = []
    for turn in st.session_state.turns:
        show(turn, above)
        above += turn["evidence"]

question = st.chat_input("Ask about US airports")
recording = st.audio_input("Or ask by voice")
if recording is not None and not question:
    sound = recording.getvalue()
    if sound != st.session_state.get("heard"):  # the widget keeps the recording; answer it once
        st.session_state.heard = sound
        with st.spinner("Listening…"):
            question = agent.transcribe(client, sound)
        if not question:
            st.warning("I couldn't make out a question in that recording. Please try again.")
if question:
    with conversation:
        with st.spinner("Looking at the figures…"):
            try:
                reply, st.session_state.history, evidence = agent.answer(
                    client, con, st.session_state.live, st.session_state.history, question)
            except Exception:  # an analyst should see an apology, not a traceback
                logging.exception("The question could not be answered")
                reply, evidence = agent.APOLOGY, []
        turn = {"question": question, "reply": reply, "evidence": evidence}
        st.session_state.turns.append(turn)
        show(turn, above)
