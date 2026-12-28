"""Finding and opening apps. Nothing is really opened here."""
import json
import os
from types import SimpleNamespace as NS

import pytest

import apps
import browser
from agent import build_agent, run_task

NAMES = ["Spotify", "Photos", "Notepad", "VLC media player", "VLC media player skinned", "Visual Studio Code",
         "Python 3.12", "IDLE (Python 3.12)", "Google Chrome", "Registry Editor"]


@pytest.mark.parametrize("said, found", [
    ("spotify", "Spotify"), ("note pad", "Notepad"), ("VLC", "VLC media player"), ("vs code", "Visual Studio Code"),
    ("chrome", "Google Chrome")])
def test_finds_the_app_you_mean(said, found):
    assert apps.find(said, NAMES) == found


@pytest.mark.parametrize("said, why", [("photoshop", "No app"), ("", "No app"), ("python", "Several apps")])
def test_does_not_guess(said, why):
    with pytest.raises(ValueError, match=why):
        apps.find(said, NAMES)


def test_never_offers_uninstallers_or_scripts(monkeypatch):
    menu = {"Spotify": "s!App", "Uninstall Node.js": "x", "Delete ALL TAP virtual ethernet adapters": "x",
            "VLC - reset preferences": "x", "Add thing": "C:\\tap\\add.bat", "Website": "https://a.test", "Services": "services.msc"}
    out = json.dumps([{"Name": n, "AppID": i} for n, i in menu.items()])
    monkeypatch.setattr(apps.subprocess, "run", lambda *_, **__: NS(stdout=out))
    apps.installed.cache_clear()
    assert list(apps.installed()) == ["Spotify"]
    apps.installed.cache_clear()


def test_logins_are_kept_between_runs(tmp_path):
    for expected in ("", "session=kept"):
        screen = browser.Browser(headless=True, start_url="about:blank", profile=tmp_path / "profile")
        try:
            screen._context.route("https://example.test/", lambda r: r.fulfill(body="hi", content_type="text/html"))
            screen.page.goto("https://example.test/")
            assert screen.page.evaluate("document.cookie") == expected
            screen.page.evaluate("document.cookie = 'session=kept; max-age=9999'")
            screen.page.close()
            assert screen.screenshot()  # still recovers from a closed tab
        finally:
            screen.close()
    assert os.listdir(tmp_path / "profile")
