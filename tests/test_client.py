import pytest

from airport_agent.agent import MissingKey, api_key


@pytest.mark.parametrize("name", ["GEMINI_API_KEY", "GOOGLE_AI_API_KEY", "GOOGLE_API_KEY"])
def test_the_key_is_found_under_any_of_the_usual_names(name):
    assert api_key({name: "abc"}) == "abc"


def test_the_gemini_name_wins_when_several_are_set():
    assert api_key({"GOOGLE_AI_API_KEY": "b", "GEMINI_API_KEY": "a"}) == "a"


def test_no_key_says_which_variable_to_set():
    with pytest.raises(MissingKey, match="GEMINI_API_KEY"):
        api_key({"GEMINI_API_KEY": "  "})
