from scripts.check_answers import numbers_in, unmatched


def test_numbers_are_compared_without_commas_percent_signs_or_trailing_dots():
    assert numbers_in("42,039,290 passengers, up 2.3% a year, over 5 years.") == {"42039290", "2.3", "5"}


def test_a_figure_in_the_reply_that_the_tools_never_gave_is_reported():
    evidence = [{"figures": [{"Passengers a year": "42,039,290", "Growth": "2.3%"}], "period": "Data through September 2026"}]
    assert unmatched("Boston has 42,039,290 passengers, growing 2.3% a year.", evidence) == []
    assert unmatched("Boston has about 42 million passengers, growing 2.4% a year.", evidence) == ["2.4", "42"]


def test_the_data_year_in_the_period_counts_as_evidence():
    evidence = [{"figures": [], "period": "Data through September 2026"}]
    assert unmatched("The data runs to September 2026.", evidence) == []
