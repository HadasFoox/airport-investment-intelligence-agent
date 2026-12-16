import requests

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
