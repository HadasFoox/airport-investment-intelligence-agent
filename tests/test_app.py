"""The screen, run inside Streamlit's test harness with a stand-in for the agent."""
import duckdb
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from airport_agent import agent, config

EVIDENCE = [{"title": "Airport profile: SFO", "figures": [{"airport": "SFO", "name": "SFO", "Passengers a year": "53,192,543"}],
             "sources": ["Runways: OurAirports"], "period": "Data through September 2026", "caveats": ["A caveat."],
             "right_now": {"SFO": {"available": True, "as_of": "10:00 UTC", "aircraft": 8, "on_ground": 6, "airborne": 2}}}]


@pytest.fixture
def asked(tmp_path, monkeypatch):
    database = tmp_path / "airports.duckdb"
    with duckdb.connect(str(database)) as con:
        con.execute("create table airport_metrics(code varchar)")
        con.execute("create table build_info(key varchar, value varchar)")
        con.execute("insert into build_info values ('data_through', '2026-09'), ('min_runway_ft', '5000'), ('traffic_source', 'bts_api')")
    monkeypatch.setattr(config, "DB_PATH", database)
    monkeypatch.setattr(agent, "make_client", lambda: object())
    log = []

    def fake_answer(client, con, live, history, question):
        log.append({"history": history, "question": question, "live": live})
        if question == "fail":
            return agent.APOLOGY, history, []
        if question == "crash":
            raise KeyError("bug")
        reply = f"Answer to {question} costs $5"
        return reply, [*history, {"role": "user", "text": question}, {"role": "model", "text": reply}], EVIDENCE
    monkeypatch.setattr(agent, "answer", fake_answer)
    st.cache_resource.clear()
    return log


def app():
    return AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=30).run()


def text_of(at):
    return "\n".join(element.value for element in at.markdown)


def test_a_question_shows_the_reply_how_we_got_it_and_the_live_box(asked):
    at = app()
    at.chat_input[0].set_value("about SFO").run()
    assert not at.exception
    assert [m.name for m in at.chat_message] == ["user", "assistant"]
    assert "Answer to about SFO costs \\$5" in text_of(at)          # dollar signs are not read as maths
    assert [e.label for e in at.expander] == ["How we got this"]
    assert "Right now (not part of the score)" in text_of(at) and "8 aircraft nearby" in text_of(at)


def test_a_follow_up_carries_the_conversation_and_the_same_live_cache(asked):
    at = app()
    at.chat_input[0].set_value("first").run()
    at.chat_input[0].set_value("second").run()
    assert [t["text"] for t in asked[1]["history"]] == ["first", "Answer to first costs $5"]
    assert asked[1]["live"] is asked[0]["live"]
    assert len(at.chat_message) == 4


def test_new_chat_starts_clean(asked):
    at = app()
    at.chat_input[0].set_value("first").run()
    at.sidebar.button[0].click().run()
    assert len(at.chat_message) == 0
    at.chat_input[0].set_value("again").run()
    assert asked[-1]["history"] == [] and asked[-1]["live"] is not asked[0]["live"]


def test_the_sidebar_explains_the_scoring(asked):
    at = app()
    assert "Data through September 2026" in "\n".join(m.value for m in at.sidebar.markdown)


def test_a_failed_answer_shows_the_apology_and_no_panel(asked):
    at = app()
    at.chat_input[0].set_value("fail").run()
    assert agent.APOLOGY in text_of(at) and len(at.expander) == 0


def test_a_bug_shows_the_apology_instead_of_a_traceback(asked):
    at = app()
    at.chat_input[0].set_value("crash").run()
    assert not at.exception and agent.APOLOGY in text_of(at)


def test_a_missing_database_shows_how_to_build_it(asked, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "nothing.duckdb")
    at = app()
    assert "python scripts/refresh.py" in at.error[0].value and len(at.chat_input) == 0


def test_a_missing_key_says_what_to_set(asked, monkeypatch):
    def no_key():
        raise agent.MissingKey("No Gemini API key found. Put GEMINI_API_KEY=<your key> in the .env file.")
    monkeypatch.setattr(agent, "make_client", no_key)
    at = app()
    assert "GEMINI_API_KEY" in at.error[0].value and len(at.chat_input) == 0


class Recording:
    def getvalue(self):
        return b"sound"


def speak(monkeypatch, heard):
    monkeypatch.setattr(st, "audio_input", lambda *a, **k: Recording())
    monkeypatch.setattr(agent, "transcribe", lambda client, data: heard)


def test_a_spoken_question_is_shown_and_answered_once(asked, monkeypatch):
    speak(monkeypatch, "about SFO")
    at = app()
    at.run()  # a later rerun must not ask the same recording again
    assert [a["question"] for a in asked] == ["about SFO"]
    assert [m.name for m in at.chat_message] == ["user", "assistant"]


@pytest.mark.parametrize("heard", ["", None])
def test_an_unclear_recording_asks_the_person_to_try_again(asked, monkeypatch, heard):
    speak(monkeypatch, heard)
    at = app()
    assert "try again" in at.warning[0].value and asked == [] and len(at.chat_message) == 0


def test_a_refreshed_database_reaches_the_running_app(asked):
    at = app()
    new = config.DB_PATH.with_name("new.duckdb")
    with duckdb.connect(str(new)) as con:
        con.execute("create table airport_metrics(code varchar)")
        con.execute("create table build_info(key varchar, value varchar)")
        con.execute("insert into build_info values ('data_through', '2026-10'), ('min_runway_ft', '5000'), "
                    "('traffic_source', 'bts_api')")
    new.replace(config.DB_PATH)
    at.run()
    assert not at.exception
    assert "Data through October 2026" in "\n".join(m.value for m in at.sidebar.markdown)


def test_the_live_box_and_caveats_appear_once_in_a_conversation(asked):
    at = app()
    at.chat_input[0].set_value("first").run()
    at.chat_input[0].set_value("second").run()
    assert text_of(at).count("Right now (not part of the score)") == 1
    assert text_of(at).count("A caveat.") == 1
