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


@pytest.mark.parametrize("task, name, allowed, opens", [
    ("open spotify", "Spotify", False, True),             # you asked for it
    ("read this page", "Registry Editor", False, False),  # you didn't, and said no
    ("read this page", "Registry Editor", True, True)])   # you didn't, but said yes
def test_asks_before_opening_an_app_you_did_not_name(monkeypatch, tmp_path, task, name, allowed, opens):
    opened, asked = [], []
    monkeypatch.setattr(browser, "open_app", lambda n: opened.append(n) or {"opened_app": n, "its_window": n})
    screen = browser.Browser(headless=True, start_url="about:blank")
    turns = [[NS(type="function_call", id="1", name="open_app", arguments={"name": name})],
             [NS(type="model_output", content=[NS(type="text", text="Done")])]]
    brain = NS(ask=lambda **_: NS(id="1", steps=turns.pop(0)))
    try:
        run_task(build_agent(brain, screen, lambda q: asked.append(q) or allowed), screen, task)
    finally:
        screen.close()
    assert opened == ([name] if opens else []) and bool(asked) == (name != "Spotify")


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
