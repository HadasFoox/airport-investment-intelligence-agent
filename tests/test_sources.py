import io
import zipfile

import pytest
import requests

from airport_agent import sources
from airport_agent.sources import FetchError, download, fetch_t100_year


def zipped(text="a,b\n1,2\n"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("data.csv", text)
    return buffer.getvalue()


class Reply:
    def __init__(self, content=b"", status=200, text="", cut_after=None):
        self.content, self.status_code, self.text, self.cut_after = content, status, text, cut_after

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
