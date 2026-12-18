import io
import zipfile

import pytest
import requests

from airport_agent import sources
from airport_agent.sources import (FetchError, download, fetch_runways, fetch_t100_year, fetch_traffic,
                                   latest_traffic_month)


def zipped(text="a,b\n1,2\n"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("data.csv", text)
    return buffer.getvalue()


class Reply:
    def __init__(self, content=b"", status=200, text="", cut_after=None):
        self.content, self.status_code, self.text, self.cut_after = content, status, text, cut_after

    def json(self):
        if self.content == b"not json":
            raise ValueError("not json")
        return self.content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def iter_content(self, size):
        if self.cut_after is None:
            yield self.content
        else:
            yield self.content[:self.cut_after]
            raise requests.ConnectionError("reset")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class Session:
    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def get(self, url, **kwargs):
        self.sent.append(("get", url, kwargs))
        return self._next()

    def post(self, url, **kwargs):
        self.sent.append(("post", url, kwargs))
        return self._next()

    def _next(self):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(sources.time, "sleep", lambda seconds: None)


def test_a_dropped_download_carries_on_from_where_it_stopped(tmp_path):
    data = zipped()
    session = Session(Reply(data, cut_after=10), Reply(data[10:], status=206))
    download(session, "https://x/f.zip", tmp_path / "f.zip")
    assert (tmp_path / "f.zip").read_bytes() == data
    assert session.sent[1][2]["headers"]["Range"] == "bytes=10-"


def test_a_server_that_ignores_the_resume_request_starts_over(tmp_path):
    data = zipped()
    session = Session(Reply(data, cut_after=10), Reply(data, status=200))
    download(session, "https://x/f.zip", tmp_path / "f.zip")
    assert (tmp_path / "f.zip").read_bytes() == data


def test_a_download_that_keeps_failing_leaves_no_finished_file(tmp_path):
    session = Session(*[requests.ConnectionError("down")] * sources.ATTEMPTS)
    with pytest.raises(FetchError, match="f.zip"):
        download(session, "https://x/f.zip", tmp_path / "f.zip")
    assert not (tmp_path / "f.zip").exists()


def test_a_reply_that_is_not_a_zip_file_is_rejected(tmp_path):
    session = Session(*[Reply(b"<html>error page</html>")] * sources.ATTEMPTS)
    with pytest.raises(FetchError):
        download(session, "https://x/f.zip", tmp_path / "f.zip")
    assert list(tmp_path.iterdir()) == []


FORM = ('<form method="post" action="./DL_SelectFields.aspx?q=1" id="form1">'
        '<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="abc&amp;1" />'
        '<input type="hidden" name="__EVENTVALIDATION" value="ok" /></form>')


def test_a_year_of_traffic_is_asked_for_with_the_nine_fields(tmp_path):
    session = Session(Reply(text=FORM), Reply(zipped()))
    fetch_t100_year(session, 2025, tmp_path / "t100_2025.zip")
    sent = session.sent[1][2]["data"]
    assert sent["__VIEWSTATE"] == "abc&1" and sent["cboYear"] == "2025" and sent["cboPeriod"] == "All"
    assert {k for k, v in sent.items() if v == "on"} == {
        "YEAR", "MONTH", "ORIGIN", "DEST", "CLASS", "DEPARTURES_PERFORMED", "SEATS", "PASSENGERS", "DISTANCE"}
    assert (tmp_path / "t100_2025.zip").exists()


@pytest.mark.parametrize("replies", [
    [Reply(text="<html>redesigned</html>")] * 5,
    [Reply(text=FORM), Reply(b"<html>no</html>", status=200)] * 5])
def test_a_changed_web_page_is_reported_clearly(tmp_path, replies):
    with pytest.raises(FetchError, match="may have changed"):
        fetch_t100_year(Session(*replies), 2025, tmp_path / "t100_2025.zip")
    assert not (tmp_path / "t100_2025.zip").exists()


def test_the_newest_month_comes_from_the_bts_api():
    session = Session(Reply([{"latest": "2026-08-01T00:00:00.000"}]))
    assert latest_traffic_month(session) == (2026, 8)


def test_traffic_is_read_page_by_page_from_the_bts_api(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "TRAFFIC_PAGE", 2)
    row = {"origin_airport_code": "BOS", "year": "2026", "reporting_month": "2026-08-01T00:00:00.000",
           "total_departures": "10", "total_passengers": "800", "total_seats": "1000"}
    session = Session(Reply([row, row]), Reply([{k: v for k, v in row.items() if k != "total_seats"}]))
    fetch_traffic(session, (2022, 9), tmp_path / "traffic.csv")
    lines = (tmp_path / "traffic.csv").read_text().splitlines()
    assert lines[0] == "year,month,code,departures,passengers,seats"
    assert lines[1] == "2026,8,BOS,10,800,1000" and lines[3] == "2026,8,BOS,10,800,0" and len(lines) == 4
    assert "2022-09-01" in session.sent[0][2]["params"]["$where"]
    assert session.sent[1][2]["params"]["$offset"] == 2


def test_runways_are_read_page_by_page_from_the_faa_service(tmp_path):
    def page(code, more):
        return Reply({"features": [{"attributes": {"ARPT_ID": code, "RWY_ID": "04/22", "RWY_LEN": 7000, "SURFACE_TYPE_CODE": "ASPH"}}],
                      "exceededTransferLimit": more})
    session = Session(page("BOS", True), page("SFO", False))
    fetch_runways(session, tmp_path / "runways.csv")
    assert (tmp_path / "runways.csv").read_text().splitlines() == [
        "ARPT_ID,RWY_ID,RWY_LEN,SURFACE_TYPE_CODE", "BOS,04/22,7000,ASPH", "SFO,04/22,7000,ASPH"]


@pytest.mark.parametrize("fetch, reply", [
    (lambda s, p: latest_traffic_month(s), Reply([])),
    (lambda s, p: fetch_traffic(s, (2022, 9), p), Reply(b"not json")),
    (lambda s, p: fetch_runways(s, p), Reply({"error": {"code": 400}})),
    (lambda s, p: fetch_runways(s, p), Reply(status=500))])
def test_an_api_that_fails_or_changes_is_reported_and_writes_nothing(tmp_path, fetch, reply):
    with pytest.raises(FetchError):
        fetch(Session(*[reply] * sources.ATTEMPTS), tmp_path / "out.csv")
    assert list(tmp_path.iterdir()) == []


def test_a_zip_damaged_inside_is_reported_not_crashed_on(tmp_path):
    good = io.BytesIO()
    with zipfile.ZipFile(good, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("data.csv", "a,b\n" + "1,2\n" * 500)
    damaged = bytearray(good.getvalue())
    damaged[40:60] = b"x" * 20
    session = Session(*[Reply(bytes(damaged))] * sources.ATTEMPTS)
    with pytest.raises(FetchError):
        download(session, "http://x/y.zip", tmp_path / "y.zip")
    assert not (tmp_path / "y.zip").exists()
