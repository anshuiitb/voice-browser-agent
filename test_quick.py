"""Simple commands done without a model. Nothing here opens an app or moves the mouse."""
import pytest

import apps
import quick
from quick import do_at_once, understand


@pytest.fixture(autouse=True)
def some_apps(monkeypatch):
    names = ["Google Chrome", "Microsoft Edge", "Spotify", "Notepad", "Visual Studio Code", "VLC media player", "Microsoft Store",
             "File Explorer"]
    monkeypatch.setattr(apps, "installed", lambda: {n: n for n in names})


@pytest.mark.parametrize("said, does", [
    ("Scroll down.", ("scroll", {"direction": "down", "amount": 5})),
    ("Hey, can you scroll up a lot please?", ("scroll", {"direction": "up", "amount": 20})),
    ("scroll down a little", ("scroll", {"direction": "down", "amount": 2})),
    ("Go back.", ("go_back", {})), ("turn the volume up", ("press_key", {"key": "volumeup", "times": 5})),
    ("Turn down the volume a bit", ("press_key", {"key": "volumedown", "times": 5})),
    ("Open YouTube.", ("open_new_tab", {"url": "https://www.youtube.com"})),
    ("Okay, open Chrome for me", ("open_app", {"name": "Google Chrome"})),
    ("open VS Code", ("open_app", {"name": "Visual Studio Code"})), ("launch notepad", ("open_app", {"name": "Notepad"}))])
def test_understands_simple_commands(said, does):
    assert understand(said)[:2] == does


@pytest.mark.parametrize("said", [
    "Open Chrome and then open YouTube", "open youtube and", "Don't open YouTube", "open crow", "open the second video", "open Microsoft",
    "open YouTube in a new window", "open Chrome with my work profile", "scroll down to the comments", "scroll down until you see the price",
    "go back to the first video", "go back and play it", "turn the volume down to 20 percent", "turn up the volume of the video",
    "How do I open Chrome?", "close Chrome", "play", "", "stop", "open it", "I told him to open YouTube", "turn volume"])
def test_leaves_everything_else_to_the_model(said):
    assert understand(said) is None


class Screen:
    def __init__(self, changes=True, title="News", in_browser=True, result=None):
        self.did, self.changes, self.result = [], changes, result or {"status": "ok"}
        self.info = {"title": title, "in_browser": in_browser, "x": 500, "y": 500, "blank_tab": title == "New tab"}

    def glance(self):
        return self.info

    def screenshot(self):
        return "after" if self.did and self.changes else "before"

    def execute(self, name, args, brief=False):
        self.did.append(name)
        return self.result


@pytest.fixture(autouse=True)
def compare(monkeypatch):
    monkeypatch.setattr(quick, "difference", lambda a, b: float(a != b))


def test_does_it_or_hands_it_over():
    s = Screen()
    assert do_at_once("scroll down", s) == "Scrolled down." and s.did == ["scroll"]
    assert do_at_once("scroll down", Screen(changes=False)) is None  # nothing moved, so let the model look
    assert do_at_once("scroll down", Screen(result={"error": "x"})) is None
    outside = Screen(in_browser=False)
    assert do_at_once("go back", outside) is None and not outside.did


def test_opening_a_site_keeps_the_page_you_are_on():
    for title, action in (("News", "open_new_tab"), ("New tab", "navigate")):
        s = Screen(title=title)
        assert do_at_once("open youtube", s) == "Opening YouTube." and s.did == [action]


def test_a_list_of_profiles_goes_to_the_model():
    opened = {"opened_app": "Google Chrome", "its_window": "Who's using Chrome?"}
    assert do_at_once("open chrome", Screen(result=opened)) is None
    assert do_at_once("open chrome", Screen(result={**opened, "its_window": "New Tab"})) == "Google Chrome is open."
