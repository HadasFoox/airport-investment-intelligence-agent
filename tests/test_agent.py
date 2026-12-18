import json

import httpx2
import pytest
from google.genai import errors

from airport_agent import config
from airport_agent import agent
from airport_agent.agent import ACCOUNT_APOLOGY, APOLOGY, ModelHealth, answer, transcribe
from airport_agent.live import LiveFeed


class Reply:
    def __init__(self, text):
        self.text = text


class FakeClient:
    """Stands in for the Gemini client; records the request and optionally uses the tools like the SDK would."""

    def __init__(self, text="Boston is a strong candidate.", error=None, use_tool=None):
        self.text, self.error, self.use_tool, self.requests = text, error, use_tool, []
        self.models = self

    def generate_content(self, model, contents, config):
        self.requests.append({"model": model, "contents": contents, "config": config})
        if self.error:
            raise self.error
        if self.use_tool:
            name, args = self.use_tool
            tool = {fn.__name__: fn for fn in config.tools}[name]
            tool(*args)
        return Reply(self.text)


def texts(contents):
    return [(item.role, item.parts[0].text) for item in contents]


def test_a_reply_adds_the_question_and_the_answer_to_a_new_history(con, requests_made):
    history = [{"role": "user", "text": "hi"}, {"role": "model", "text": "hello"}]
    before = list(history)
    reply, new_history, evidence = answer(FakeClient("Fine."), con, LiveFeed(), history, "Which airports?")
    assert reply == "Fine."
    assert new_history == before + [{"role": "user", "text": "Which airports?"},
                                    {"role": "model", "text": "Fine."}]
    assert history == before and evidence == []


def test_earlier_turns_and_the_new_question_are_sent_in_order(con, requests_made):
    client = FakeClient()
    answer(client, con, LiveFeed(), [{"role": "user", "text": "hi"}, {"role": "model", "text": "hello"}], "And SFO?")
    assert texts(client.requests[0]["contents"]) == [("user", "hi"), ("model", "hello"), ("user", "And SFO?")]


def test_the_request_names_the_model_the_six_tools_and_the_call_limit(con, requests_made):
    client = FakeClient()
    answer(client, con, LiveFeed(), [], "Hello")
    request = client.requests[0]
    assert request["model"] == config.MODEL
    assert {fn.__name__ for fn in request["config"].tools} == {
        "top_candidates", "rank_airports", "compare_airports", "airport_profile", "route_mix_for", "current_activity"}
    assert request["config"].automatic_function_calling.maximum_remote_calls == 9


def test_the_instructions_set_the_rules_for_how_to_answer(con, requests_made):
    client = FakeClient()
    answer(client, con, LiveFeed(), [], "Hello")
    prompt = client.requests[0]["config"].system_instruction.lower()
    for rule in ("only from", "estimate", "caveat", "never name", "right now"):
        assert rule in prompt


def test_what_the_tools_return_is_handed_back_as_evidence(con, requests_made):
    client = FakeClient(use_tool=("airport_profile", ["SFO"]))
    _, _, evidence = answer(client, con, LiveFeed(), [], "Tell me about SFO")
    assert [record["title"] for record in evidence] == ["Airport profile: SFO"]


@pytest.mark.parametrize("problem", [
    errors.APIError(500, {"error": {"message": "boom"}}), httpx2.ConnectError("down"), TimeoutError("slow")])
def test_a_failed_call_gives_an_apology_and_leaves_the_history_alone(con, requests_made, problem):
    history = [{"role": "user", "text": "hi"}, {"role": "model", "text": "hello"}]
    reply, new_history, evidence = answer(FakeClient(error=problem), con, LiveFeed(), history, "Which airports?")
    assert reply == APOLOGY and new_history == history and evidence == []
    assert "traceback" not in reply.lower() and "error" not in reply.lower()


@pytest.mark.parametrize("text", ["", None, "   "])
def test_an_empty_answer_is_treated_as_a_failure(con, requests_made, text):
    reply, new_history, _ = answer(FakeClient(text), con, LiveFeed(), [], "Which airports?")
    assert reply == APOLOGY and new_history == []


def test_a_bug_in_our_own_code_is_not_hidden_behind_the_apology(con, requests_made):
    with pytest.raises(KeyError):
        answer(FakeClient(error=KeyError("bug")), con, LiveFeed(), [], "Hello")


class FlakyClient(FakeClient):
    """Fails on the main model with the given problem, then answers on the backup."""

    def __init__(self, problem, **kwargs):
        super().__init__(**kwargs)
        self.problem = problem

    def generate_content(self, model, contents, config):
        reply = super().generate_content(model, contents, config)
        if len(self.requests) == 1:
            raise self.problem
        return reply


def api_error(code):
    return errors.APIError(code, {"error": {"message": "boom"}})


@pytest.mark.parametrize("problem", [
    api_error(503), api_error(504), api_error(429), api_error(404), httpx2.ReadTimeout("slow")])
def test_when_the_main_model_is_busy_or_missing_the_backup_answers(con, requests_made, problem):
    client = FlakyClient(problem, text="From the backup.")
    reply, history, _ = answer(client, con, LiveFeed(), [], "Which airports?")
    assert reply == "From the backup." and len(history) == 2
    assert [r["model"] for r in client.requests] == [config.MODEL, config.FALLBACK_MODEL]


@pytest.mark.parametrize("code", [400, 401, 402, 403])
def test_a_problem_with_the_key_or_account_is_not_retried(con, requests_made, code):
    client = FlakyClient(api_error(code))
    reply, history, _ = answer(client, con, LiveFeed(), [], "Which airports?")
    assert reply == (APOLOGY if code == 400 else ACCOUNT_APOLOGY) and history == []
    assert len(client.requests) == 1


def test_evidence_from_the_failed_attempt_is_not_kept(con, requests_made):
    client = FlakyClient(api_error(503), use_tool=("airport_profile", ["SFO"]))
    _, _, evidence = answer(client, con, LiveFeed(), [], "Tell me about SFO")
    assert [record["title"] for record in evidence] == ["Airport profile: SFO"]


def test_the_answer_must_open_with_a_direct_verdict_then_explain_it_without_repeating_the_panel(con, requests_made):
    client = FakeClient()
    answer(client, con, LiveFeed(), [], "Hello")
    prompt = client.requests[0]["config"].system_instruction.lower()
    for rule in ("direct answer", "bullet", "what it means", "shown under your answer", "180 words"):
        assert rule in prompt


def models_asked(client):
    return [request["model"] for request in client.requests]


def test_after_the_main_model_fails_the_next_questions_go_straight_to_the_backup(con, requests_made):
    now = [1000.0]
    health = ModelHealth(clock=lambda: now[0])
    answer(FlakyClient(api_error(504)), con, LiveFeed(), [], "First", health=health)
    soon = FakeClient()
    now[0] += 9 * 60
    answer(soon, con, LiveFeed(), [], "Second", health=health)
    assert models_asked(soon) == [config.FALLBACK_MODEL]
    later = FakeClient()
    now[0] += 2 * 60
    answer(later, con, LiveFeed(), [], "Third", health=health)
    assert models_asked(later) == [config.MODEL]


def test_while_resting_the_main_model_is_still_tried_if_the_backup_fails(con, requests_made):
    health = ModelHealth()
    answer(FlakyClient(api_error(503)), con, LiveFeed(), [], "First", health=health)
    client = FlakyClient(api_error(503), text="Main is back.")
    reply, _, _ = answer(client, con, LiveFeed(), [], "Second", health=health)
    assert reply == "Main is back." and models_asked(client) == [config.FALLBACK_MODEL, config.MODEL]


def test_an_account_problem_does_not_rest_the_main_model(con, requests_made):
    health = ModelHealth()
    answer(FlakyClient(api_error(402)), con, LiveFeed(), [], "First", health=health)
    client = FakeClient()
    answer(client, con, LiveFeed(), [], "Second", health=health)
    assert models_asked(client) == [config.MODEL]


def test_the_answer_must_not_overstate_what_the_data_says(con, requests_made):
    client = FakeClient()
    answer(client, con, LiveFeed(), [], "Hello")
    prompt = client.requests[0]["config"].system_instruction.lower()
    assert "may" in prompt and "could" in prompt and "close to typical" in prompt


@pytest.fixture(autouse=True)
def fresh_model_health(monkeypatch):
    monkeypatch.setattr(agent, "HEALTH", ModelHealth())


class Listener(FakeClient):
    pass


def test_a_recording_is_turned_into_the_question_text(con):
    client = Listener(text="  Compare LAX and Santa Ana. ")
    assert transcribe(client, b"sound", health=ModelHealth()) == "Compare LAX and Santa Ana."
    part = client.requests[0]["contents"][0]
    assert part.inline_data.data == b"sound" and part.inline_data.mime_type == "audio/wav"


def test_silence_gives_an_empty_question():
    assert transcribe(Listener(text=None), b"sound", health=ModelHealth()) == ""


def test_transcription_uses_the_backup_and_reports_failure():
    flaky = FlakyClient(api_error(503), text="Hello")
    assert transcribe(flaky, b"sound", health=ModelHealth()) == "Hello"
    assert models_asked(flaky) == [config.MODEL, config.FALLBACK_MODEL]
    assert transcribe(FakeClient(error=api_error(503)), b"sound", health=ModelHealth()) is None


@pytest.mark.parametrize("rule", [
    "name every airport the result lists", "never say there is an urgent or proven need",
    "my estimate is", "at most three figures", "never add outside explanations", "including \"why\" questions", "also_worth_checking\")"])
def test_the_instructions_close_the_gaps_seen_in_real_answers(con, requests_made, rule):
    client = FakeClient()
    answer(client, con, LiveFeed(), [], "Hello")
    assert rule in client.requests[0]["config"].system_instruction.lower()
