import zipfile

import duckdb
import pandas as pd
import pytest

from airport_agent.metrics import build_info
from airport_agent.refresh import refresh, route_months
from airport_agent.sources import FetchError
from tests.test_load import airport_rows, flight, runway, t100_rows, traffic_rows


class FakeSources:
    """Stands in for BTS and OurAirports: publishes every month up to `published`."""

    def __init__(self, published=(2026, 8), broken=None, routes="ok"):
        self.published, self.broken, self.asked = published, broken, []
        self.routes = routes  # "ok", "down", "behind" (lacks the newest month) or "changed" (new layout)

    def _zip(self, target, rows):
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("data.csv", pd.DataFrame(rows).to_csv(index=False))

    def _csv(self, target, rows):
        target.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_csv(target, index=False)

    def latest_traffic_month(self):
        self.asked.append("latest")
        return self.published

    def traffic(self, first, target):
        self.asked.append(f"traffic from {first[0]}-{first[1]:02d}")
        months = [(y, m) for y in range(first[0], self.published[0] + 1) for m in range(1, 13)
                  if first <= (y, m) <= self.published]
        self._csv(target, traffic_rows(months))

    def airport_file(self, name, target):
        self.asked.append(name)
        self._csv(target, airport_rows())

    def runways(self, target):
        self.asked.append("runways")
        self._csv(target, [runway("AAA", 9000)])

    def t100_year(self, year, target):
        self.asked.append(f"t100 {year}")
        if self.routes == "down":
            raise FetchError("the download page did not answer")
        newest = self.published if self.routes == "ok" else (self.published[0], self.published[1] - 1)
        months = [(year, m) for m in range(1, 13) if (year, m) <= newest]
        rows = pd.DataFrame(t100_rows(months), columns=list(t100_rows([(2000, 1)])[0]))
        self._zip(target, rows.drop(columns="DISTANCE") if self.routes == "changed" else rows)

    def ontime_month(self, year, month, target):
        self.asked.append(f"ontime {year}-{month:02d}")
        if self.broken == (year, month):
            raise FetchError(f"could not get {target.name}")
        self._zip(target, [flight((year, month))])


def run(tmp_path, sources, **kwargs):
    lines = []
    changed = refresh(tmp_path / "cache", tmp_path / "db.duckdb", sources, report=lines.append, **kwargs)
    return changed, "\n".join(lines)


def data_through(tmp_path):
    with duckdb.connect(str(tmp_path / "db.duckdb"), read_only=True) as con:
        return build_info(con)["data_through"]


def test_route_detail_is_needed_for_the_latest_twelve_months_only():
    assert route_months((2026, 8)) == {2025: [9, 10, 11, 12], 2026: list(range(1, 9))}


def test_a_first_run_with_no_data_fetches_everything_and_builds(tmp_path):
    sources = FakeSources()
    changed, said = run(tmp_path, sources)
    assert changed and data_through(tmp_path) == "2026-08"
    assert sources.asked[:2] == ["latest", "traffic from 2022-09"]
    assert [a for a in sources.asked if a.startswith("t100")] == ["t100 2025", "t100 2026"]
    assert "runways" in sources.asked
    assert len([a for a in sources.asked if a.startswith("ontime")]) == 12
    assert "2026-08" in said


def test_a_run_with_nothing_new_asks_one_question_and_does_not_rebuild(tmp_path):
    run(tmp_path, FakeSources())
    built = (tmp_path / "db.duckdb").stat().st_mtime_ns
    sources = FakeSources()
    changed, said = run(tmp_path, sources)
    assert not changed and sources.asked == ["latest"]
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
    run(tmp_path, FakeSources())
    sources = FakeSources(published=(2027, 2))
    run(tmp_path, sources)
    assert "t100 2026" in sources.asked and data_through(tmp_path) == "2027-02"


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


def info(tmp_path):
    with duckdb.connect(str(tmp_path / "db.duckdb"), read_only=True) as con:
        newest = con.execute("select max(year * 100 + month) from segments").fetchone()[0]
        return build_info(con), newest


@pytest.mark.parametrize("routes", ["down", "behind", "changed"])
def test_route_figures_that_cannot_be_updated_do_not_stop_the_rest(tmp_path, routes):
    run(tmp_path, FakeSources())
    changed, said = run(tmp_path, FakeSources(published=(2026, 9), routes=routes))
    found, newest_route = info(tmp_path)
    assert changed and found["data_through"] == "2026-09"
    assert found["routes_through"] == "2026-08" and newest_route == 202608
    assert "Route figures were not updated" in said and "2026-08" in said


def test_older_route_figures_are_retried_on_the_next_run(tmp_path):
    run(tmp_path, FakeSources())
    run(tmp_path, FakeSources(published=(2026, 9), routes="down"))
    run(tmp_path, FakeSources(published=(2026, 9), routes="down"))
    assert info(tmp_path)[0]["routes_through"] == "2026-08"
    run(tmp_path, FakeSources(published=(2026, 9)))
    found, newest_route = info(tmp_path)
    assert found["routes_through"] == "2026-09" and newest_route == 202609


def test_without_a_database_to_keep_route_figures_from_a_failed_download_stops_the_run(tmp_path):
    with pytest.raises(FetchError):
        run(tmp_path, FakeSources(routes="down"))
    assert not (tmp_path / "db.duckdb").exists()


def test_a_route_file_downloaded_by_hand_is_used_instead_of_fetching(tmp_path):
    for year, months in route_months((2026, 8)).items():
        FakeSources().t100_year(year, tmp_path / "cache" / "t100" / f"t100_{year}.zip")
    sources = FakeSources(routes="down")
    changed, _ = run(tmp_path, sources)
    assert changed and not [a for a in sources.asked if a.startswith("t100")]
    assert info(tmp_path)[0]["routes_through"] == "2026-08"


def test_an_unreadable_route_file_is_fetched_again(tmp_path):
    target = tmp_path / "cache" / "t100" / "t100_2026.zip"
    target.parent.mkdir(parents=True)
    target.write_text("a web page saved by mistake")
    sources = FakeSources()
    run(tmp_path, sources)
    assert "t100 2026" in sources.asked and info(tmp_path)[0]["routes_through"] == "2026-08"


def test_a_damaged_file_left_in_the_cache_is_fetched_again(tmp_path):
    run(tmp_path, FakeSources())
    (tmp_path / "cache" / "ontime" / "ontime_2026_08.zip").write_bytes(b"PK half a file")
    sources = FakeSources(published=(2026, 9))
    run(tmp_path, sources)
    assert "ontime 2026-08" in sources.asked
    assert data_through(tmp_path) == "2026-09"
