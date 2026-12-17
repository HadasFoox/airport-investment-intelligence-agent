import requests

from scripts import download
from scripts.download import fetch


def test_failed_download_says_what_to_get_by_browser(tmp_path, monkeypatch, capsys):
    def reset(*args, **kwargs):
        raise requests.ConnectionError("reset by peer")

    monkeypatch.setattr(requests, "get", reset)
    target = tmp_path / "ontime" / "file.zip"

    assert fetch("https://example.test/file.zip", target) is False
    assert not target.exists()
    out = capsys.readouterr().out
    assert "https://example.test/file.zip" in out
    assert str(target.parent) in out


def test_ontime_months_default_to_the_latest_t100_month(tmp_path, monkeypatch):
    (tmp_path / "t100").mkdir()
    (tmp_path / "t100" / "t100.csv").write_text(
        "YEAR,MONTH,ORIGIN,DEST,CLASS,DEPARTURES_PERFORMED,SEATS,PASSENGERS,DISTANCE\n"
        "2026,7,AAA,BBB,F,1,100,80,300\n2026,8,AAA,BBB,F,1,100,80,300\n")
    urls = []
    monkeypatch.setattr(download, "RAW_DIR", tmp_path)
    monkeypatch.setattr(download, "fetch", lambda url, target: urls.append(url))

    download.main([])

    ontime = [u for u in urls if "On_Time" in u]
    assert len(ontime) == 12
    assert ontime[0].endswith("2025_9.zip") and ontime[-1].endswith("2026_8.zip")
