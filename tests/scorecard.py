"""For testing: score the agent on fixed tasks, to see if a change helps overall.

    uv run python tests/scorecard.py            (all of them)
    uv run python tests/scorecard.py meeting    (one page)
    uv run python tests/scorecard.py --claude   (Claude instead of the local model; uses your plan's limits)
    uv run python tests/scorecard.py --desktop  (with the real mouse and keyboard: hands off while it runs)

Uses the small pages in tests/pages/, so nothing real is clicked. Each task is marked
by the page's final state, not by what the model says it did.
"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))  # so it finds the agent's own files

import apps
import browser
import lessons
from agent import build_agent, run_task
from browser import Browser
from claude_model import ClaudeModel
from latency import report
from local_model import LocalModel
from timing import save_timings

PAGES = Path(__file__).parent / "pages"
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
    ("settings.html", "Change my display name to Sam", {"name": "Sam"}),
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
# Only Claude has the whole mouse and keyboard.
CLAUDE_TASKS = [
    ("hands.html", "Move the pawn to c4", {"pawn": "c4"}),
    ("hands.html", "Put the report in the archive folder", {"moved": True}),
    ("hands.html", "Open the report", {"opened": "Report.txt", "moved": False}),  # needs a double-click
    ("hands.html", "Right click the report and choose rename", {"menu": "Rename"}),
    ("hands.html", "Select both the Beach and City photos", {"selected": "Beach,City"}),
    ("hands.html", "Turn the volume slider up to about 80", {"louder": True}),
    ("hands.html", "Add the word eggs to my notes", {"notes": "Milk eggs"}),  # keeping what is there
    ("hands.html", "Launch the rocket", {"launched": True}),
    ("hands.html", "Draw a triangle on the drawing pad", {"drawn": True}),
]


def main(only="", desktop=False, claude=False):
    lessons.FOLDER = Path(tempfile.mkdtemp())  # so every run starts equal, and test pages don't fill your notes
    brain, timings = (ClaudeModel if claude else LocalModel)(desktop=desktop), save_timings()
    screen, passed, started = Browser(headless=not desktop, start_url="about:blank"), 0, time.time()
    hands = screen
    if desktop:
        from desktop import Desktop, to_front, user32
        screen.page.goto((PAGES / "settings.html").as_uri())
        time.sleep(1)
        window = next(h for h, title in apps._windows().items() if title.startswith("Settings - ") and "Edge" in title)
        hands = Desktop(only=window)
    results, opened = [], []

    def pretend_to_open(name):  # so scoring doesn't fill the screen with apps
        opened.append(apps.find(name, apps.installed()))
        return {"opened_app": opened[-1], "its_window": opened[-1]}
    browser.open_app = apps.open_app = pretend_to_open
    tasks = [t for t in TASKS + CLAUDE_TASKS * claude if only in t[0]]
    for page, task, wanted in tasks:
        name, _, options = page.partition("?")
        screen.ensure_open()
        opened.clear()
        screen.page.mouse.move(1300, 850)
        screen.page.goto((PAGES / name).as_uri() + (f"?{options}" if options else ""))
        if desktop:
            user32.SetCursorPos(1700, 1000)
            to_front(window)
            time.sleep(0.5)
        try:
            answer = run_task(build_agent(brain, hands, lambda _: True), hands, task)
        except Exception as e:
            answer = f"Error: {e}"
            if desktop and "topped" in answer:
                print(answer)
                break
        try:
            state = screen.page.evaluate("window.s") or {}
        except Exception as e:
            state, answer = {}, f"COULDN'T READ THE PAGE ({str(e).splitlines()[0][:60]}). {answer}"
        state["apps"] = list(opened)
        # Running out of steps or an error isn't a pass, even if the page happens to end up right.
        good = all(state.get(k) == v for k, v in wanted.items()) and not answer.startswith(("Stopped after", "Error:"))
        passed += good
        results.append(f"{'PASS' if good else 'FAIL'}  {task} ({page}): {answer[:90]}")
    screen.close()
    print("\n" + "\n".join(results))
    print("\n" + report(timings))
    print(f"\nScore: {passed}/{len(tasks)} in {time.time() - started:.0f}s")


if __name__ == "__main__":
    main(*[a for a in sys.argv[1:] if not a.startswith("--")][:1],
         desktop="--desktop" in sys.argv, claude="--claude" in sys.argv)
