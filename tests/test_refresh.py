import zipfile
from datetime import date

import duckdb
import pandas as pd
import pytest

from airport_agent.metrics import build_info
from airport_agent.refresh import needed_months, refresh
from airport_agent.sources import FetchError
from tests.test_load import airport_rows, flight, runway, t100_rows


class FakeSources:
    """Stands in for BTS and OurAirports: publishes every month up to `published`."""

    def __init__(self, published=(2026, 8), broken=None):
        self.published, self.broken, self.asked = published, broken, []

    def _zip(self, target, rows):
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("data.csv", pd.DataFrame(rows).to_csv(index=False))

    def airport_file(self, name, target):
        self.asked.append(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        rows = airport_rows() if name == "airports.csv" else [runway("KAAA", 9000)]
        pd.DataFrame(rows).to_csv(target, index=False)

    def t100_year(self, year, target):
        self.asked.append(f"t100 {year}")
        months = [(year, m) for m in range(1, 13) if (year, m) <= self.published]
        self._zip(target, pd.DataFrame(t100_rows(months), columns=list(t100_rows([(2000, 1)])[0])))

    def ontime_month(self, year, month, target):
        self.asked.append(f"ontime {year}-{month:02d}")
        if self.broken == (year, month):
            raise FetchError(f"could not get {target.name}")
        self._zip(target, [flight((year, month))])


def run(tmp_path, sources, today=date(2026, 12, 1), **kwargs):
    lines = []
    changed = refresh(tmp_path / "cache", tmp_path / "db.duckdb", sources, today, report=lines.append, **kwargs)
    return changed, "\n".join(lines)


def data_through(tmp_path):
    with duckdb.connect(str(tmp_path / "db.duckdb"), read_only=True) as con:
        return build_info(con)["data_through"]


def test_the_months_needed_are_the_three_windows_the_scoring_uses():
    months = needed_months((2026, 8))
    assert sorted(months) == [2022, 2023, 2024, 2025, 2026]
    assert months[2022] == [9, 10, 11, 12] and months[2023] == list(range(1, 9))
    assert months[2025] == list(range(1, 13)) and months[2026] == list(range(1, 9))


def test_a_first_run_with_no_data_fetches_the_whole_history_and_builds(tmp_path):
    sources = FakeSources()
    changed, said = run(tmp_path, sources)
    assert changed and data_through(tmp_path) == "2026-08"
    assert [a for a in sources.asked if a.startswith("t100")] == [f"t100 {y}" for y in (2026, 2022, 2023, 2024, 2025)]
    assert len([a for a in sources.asked if a.startswith("ontime")]) == 12
    assert "2026-08" in said


def test_a_run_with_nothing_new_only_checks_and_does_not_rebuild(tmp_path):
    run(tmp_path, FakeSources())
    built = (tmp_path / "db.duckdb").stat().st_mtime_ns
    sources = FakeSources()
    changed, said = run(tmp_path, sources)
    assert not changed and sources.asked == ["t100 2026"]
    assert (tmp_path / "db.duckdb").stat().st_mtime_ns == built and "up to date" in said


def test_a_new_month_fetches_only_what_is_missing(tmp_path):
    run(tmp_path, FakeSources())
    sources = FakeSources(published=(2026, 9))
    changed, said = run(tmp_path, sources)
    assert changed and data_through(tmp_path) == "2026-09"
    assert [a for a in sources.asked if a.startswith("ontime")] == ["ontime 2026-09"]
    assert [a for a in sources.asked if a.startswith("t100")] == ["t100 2026"]
    assert "2026-08" in said and "2026-09" in said


def test_an_older_year_file_that_is_now_incomplete_is_fetched_again(tmp_path):
    run(tmp_path, FakeSources(published=(2026, 8)))
    sources = FakeSources(published=(2027, 2))
    run(tmp_path, sources, today=date(2027, 5, 1))
    assert "t100 2026" in sources.asked and data_through(tmp_path) == "2027-02"


def test_early_in_a_year_the_previous_year_holds_the_latest_month(tmp_path):
    sources = FakeSources(published=(2026, 10))
    run(tmp_path, sources, today=date(2027, 1, 15))
    assert data_through(tmp_path) == "2026-10" and sources.asked[:2] == ["t100 2027", "t100 2026"]


def test_a_failed_download_leaves_the_current_database_alone(tmp_path):
    run(tmp_path, FakeSources())
    before = (tmp_path / "db.duckdb").read_bytes()
    with pytest.raises(FetchError):
        run(tmp_path, FakeSources(published=(2026, 9), broken=(2026, 9)))
    assert (tmp_path / "db.duckdb").read_bytes() == before


def test_everything_can_be_fetched_again_on_request(tmp_path):
    run(tmp_path, FakeSources())
    sources = FakeSources()
    changed, _ = run(tmp_path, sources, everything=True)
    assert changed and len([a for a in sources.asked if a.startswith("ontime")]) == 12
