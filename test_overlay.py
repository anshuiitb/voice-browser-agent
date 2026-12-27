"""Shows the real window for a moment. It never clicks or types anywhere."""
import threading
import time

import pytest

import overlay
from overlay import CLICK_THROUGH, NO_FOCUS, Overlay, user32


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setattr(overlay, "TALK_KEY", 0x86)  # F23, so your own F8 can't disturb the test
    return Overlay()


def style(window):
    return user32.GetWindowLongW(window._handle, -20)


def soon(action):
    threading.Timer(0.3, action).start()


def test_a_whole_task(window, monkeypatch):
    seen = {}

    def listen(_, finished, show):
        show("open you")
        while not finished():
            time.sleep(0.01)
        return "open youtube"
    monkeypatch.setattr(overlay, "listen", listen)

    def work():
        soon(window._talk)
        threading.Timer(0.8, window._talk).start()
        seen["spoken"] = window.next_task(None)
        window.say("Click Search", "working")
        time.sleep(0.2)
        seen["working"] = style(window)
        soon(lambda: window._answer(True))
        seen["yes"] = window.confirm("Pay?")
        soon(lambda: window._answer(False))
        seen["no"] = window.confirm("Pay?")
        soon(lambda: window._answer(("typed", "scroll down")))
        seen["typed"] = window.next_task(None)
        seen["ready"] = style(window)
    window.run(work)
    assert (seen["spoken"], seen["typed"], seen["yes"], seen["no"]) == ("open youtube", "scroll down", True, False)
    # The agent can click through it, but you can still press its buttons.
    assert seen["working"] & CLICK_THROUGH and not seen["ready"] & CLICK_THROUGH
    assert seen["working"] & NO_FOCUS and seen["ready"] & NO_FOCUS


def test_closing_it_ends_everything_and_never_means_yes(window):
    seen = []

    def work():
        window._messages.put(("asking", "x"))
        soon(lambda: window._root.after(0, window._close))
        seen.append(window.confirm("Pay?"))
        seen.append(window.next_task(None))
    window.run(work)
    assert seen == [False, None]
