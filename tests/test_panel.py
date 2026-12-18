from airport_agent.panel import about_markdown, live_lines, panel_markdown

RECORD = {
    "title": "Airport comparison: LAX, SNA",
    "figures": [{"airport": "LAX", "name": "Los Angeles", "Passengers a year": "71,678,060", "Note": "Passengers fell 3.4%"},
                {"airport": "SNA", "name": "John Wayne", "Passengers a year": "11,026,442",
                 "Why there is no airfield score": "No data for taxi-out time"},
                {"airport": "Typical airport", "name": "Median", "Passenger growth": "3.2%"}],
    "sources": ["Runways: OurAirports"], "period": "Data through September 2026",
    "caveats": ["Scores compare airports.", "SNA: limited by agreement."],
}
ALSO = {**RECORD, "title": "Strongest expansion candidates: New England", "figures": [],
        "also_worth_checking": [{"airport": "PVD", "name": "Providence", "Passengers a year": "4,000,000"}]}


def test_the_panel_has_its_three_sections_in_order():
    text = panel_markdown([RECORD])
    places = [text.index(h) for h in ("What we looked at", "Data", "Keep in mind")]
    assert places == sorted(places)


def test_the_figures_behind_the_answer_are_shown_side_by_side():
    text = panel_markdown([RECORD])
    assert "| Passengers a year | 71,678,060 | 11,026,442 |" in text
    assert "|  | LAX | SNA | Typical airport |" in text


def test_long_explanations_are_listed_under_the_table_not_squeezed_into_it():
    text = panel_markdown([RECORD])
    assert "- LAX: Passengers fell 3.4%" in text and "- SNA: No data for taxi-out time" in text
    assert "| Note |" not in text


def test_airports_with_incomplete_data_are_shown_separately():
    text = panel_markdown([ALSO])
    assert "Also worth checking (incomplete data)" in text and "PVD" in text


def test_sources_periods_and_caveats_appear_once():
    text = panel_markdown([RECORD, RECORD])
    for line in ("Runways: OurAirports", "Data through September 2026", "Scores compare airports."):
        assert text.count(line) == 1


def test_no_evidence_means_no_panel():
    assert panel_markdown([]) == ""


def test_no_internal_names_reach_the_screen():
    text = panel_markdown([RECORD, ALSO])
    for name in ("top_candidates", "compare_airports", "airport_profile", "route_mix_for", "current_activity",
                 "also_worth_checking", "right_now"):
        assert name not in text


def test_live_lines_show_each_airport_once_with_its_time():
    old = {"right_now": {"SFO": {"available": True, "as_of": "10:00 UTC", "aircraft": 8, "on_ground": 6, "airborne": 2}}}
    new = {"right_now": {"SFO": {"available": True, "as_of": "10:31 UTC", "aircraft": 9, "on_ground": 6, "airborne": 3},
                         "BOS": {"available": False, "note": "live data unavailable"}}}
    assert live_lines([old, new]) == [
        "SFO: 9 aircraft nearby, 6 on the ground, 3 in the air (as of 10:31 UTC)",
        "BOS: live data unavailable"]
    assert live_lines([]) == []


def test_the_sidebar_lists_the_weights_the_rules_and_the_data_month():
    text = about_markdown("2026-09")
    for piece in ("September 2026", "35%", "30%", "60%", "40%", "250,000 departing", "above 50"):
        assert piece in text
    assert "taxi_out_min" not in text


def test_a_follow_up_does_not_repeat_the_data_and_caveats_already_shown():
    later = {**RECORD, "title": "Airport profile: LAX", "caveats": ["Scores compare airports.", "A new one."]}
    text = panel_markdown([later], earlier=[RECORD])
    assert "Airport profile: LAX" in text and "71,678,060" in text          # this answer's figures stay
    assert "A new one." in text
    for line in ("Runways: OurAirports", "Data through September 2026", "Scores compare airports."):
        assert line not in text
    assert "shown above" in text


def test_a_follow_up_with_nothing_new_to_cite_has_no_empty_sections():
    text = panel_markdown([RECORD], earlier=[RECORD])
    assert "#### Data\n" not in text and "#### Keep in mind" not in text and "shown above" in text


def test_a_live_count_already_shown_is_not_shown_again():
    old = {"right_now": {"BOS": {"available": True, "as_of": "10:00 UTC", "aircraft": 8, "on_ground": 6, "airborne": 2}}}
    new = {"right_now": {**old["right_now"], "SFO": {"available": False}}}
    assert live_lines([new], earlier=[old]) == ["SFO: live data unavailable"]
    assert live_lines([old], earlier=[old]) == []
