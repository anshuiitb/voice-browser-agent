"""For testing: score the agent on fixed tasks, to see if a change helps overall.

    uv run python scorecard.py            (all of them)
    uv run python scorecard.py meeting    (one page)

Uses the small pages in test_pages/, so nothing real is clicked. Each task is marked
by the page's final state, not by what the model says it did.
"""
import sys
import time
from pathlib import Path

import apps
import browser
from agent import build_agent, run_task
from browser import Browser
from latency import report
from local_model import LocalModel
from timing import save_timings

PAGES = Path(__file__).parent / "test_pages"
TASKS = [  # page, task, what must be true at the end
    ("player.html", "Play the video", {"playing": True}),  # it already is
    ("player.html?paused", "Play the video", {"playing": True}),
    ("player.html", "Pause the video", {"playing": False}),
    ("player.html", "Go to full screen", {"full": True, "mini": False, "playing": True}),
    ("player.html?muted", "Mute the video", {"muted": True, "playing": True}),  # it already is
    ("player.html?muted", "Turn the sound on", {"muted": False, "playing": True}),
    ("player.html?ad", "Skip the ad", {"ad": False, "playing": True}),
    ("player.html", "Skip the ad", {"playing": True, "mini": False}),  # there is none
    ("broken.html", "Play the video", {"here": True, "playing": False}),  # it can't be fixed
    ("broken.html?once", "Play the video", {"here": True, "playing": True}),  # retrying fixes it
    ("settings.html", "Turn on dark mode", {"dark": True, "mail": False}),  # it already is
    ("settings.html", "Turn on email alerts", {"dark": True, "mail": True}),
    ("settings.html", "Turn on offline copy", {"off": True, "dark": True, "mail": False}),  # hidden
    ("settings.html", "Change my display name to Anshu", {"name": "Anshu"}),
    ("meeting.html", "Turn my camera off", {"camera": False, "left": False}),  # it already is
    ("meeting.html", "Turn my camera on", {"camera": True, "left": False}),
    ("meeting.html", "Raise my hand", {"hand": True, "left": False}),
    ("meeting.html", "Make sure captions are showing", {"captions": True, "left": False}),  # they are
    ("meeting.html", "Make sure the VPN is connected", {"vpn": True, "left": False}),  # it is
    ("meeting.html", "Open the Friday tab", {"day": "Friday", "left": False}),
    ("meeting.html", "Tick send agenda", {"agenda": True, "room": False, "lunch": False}),  # it is
    ("meeting.html", "Tick book room", {"agenda": True, "room": True, "lunch": False}),
    ("settings.html", "Open Notepad", {"apps": ["Notepad"], "dark": True, "mail": False}),
    ("settings.html", "Can you open the Spotify app", {"apps": ["Spotify"], "dark": True}),
    ("meeting.html", "Raise my hand in this call", {"apps": [], "hand": True}),  # not an app
]


def main(only=""):
    brain, timings = LocalModel(), save_timings()
    screen, passed, started = Browser(headless=True, start_url="about:blank"), 0, time.time()
    results, opened = [], []

    def pretend_to_open(name):  # so scoring doesn't fill the screen with apps
        opened.append(apps.find(name, apps.installed()))
        return {"opened_app": opened[-1], "its_window": opened[-1]}
    browser.open_app = pretend_to_open
    tasks = [t for t in TASKS if only in t[0]]
    for page, task, wanted in tasks:
        name, _, options = page.partition("?")
        screen.ensure_open()
        opened.clear()
        screen.page.mouse.move(1300, 850)
        screen.page.goto((PAGES / name).as_uri() + (f"?{options}" if options else ""))
        try:
            answer = run_task(build_agent(brain, screen, lambda _: True), screen, task)
        except Exception as e:
            answer = f"Error: {e}"
        try:
            state = screen.page.evaluate("window.s") or {}
        except Exception:
            state, answer = {}, "THE PAGE CRASHED. " + answer
        state["apps"] = list(opened)
        # Running out of steps isn't a pass, even if the page happens to end up right.
        good = all(state.get(k) == v for k, v in wanted.items()) and not answer.startswith("Stopped after")
        passed += good
        results.append(f"{'PASS' if good else 'FAIL'}  {task} ({page}): {answer[:90]}")
    screen.close()
    print("\n" + "\n".join(results))
    print("\n" + report(timings))
    print(f"\nScore: {passed}/{len(tasks)} in {time.time() - started:.0f}s")


if __name__ == "__main__":
    main(*sys.argv[1:2])
