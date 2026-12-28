"""Shows the real window for a moment. It never clicks or types anywhere, and never opens the microphone."""
import threading
import time

import pytest

import overlay
from desktop import Stopped
from overlay import CLICK_THROUGH, NO_FOCUS, Overlay, user32


class FakeEars:
    def __init__(self, _, on_words, on_sentence, on_problem):
        self.on, self.starts = False, 0

    def start(self):
        self.on, self.starts = True, self.starts + 1

    def stop(self):
        self.on = False


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setattr(overlay, "TALK_KEY", 0x86)  # F23, so your own F8 can't disturb the test
    monkeypatch.setattr(overlay, "Ears", FakeEars)
    return Overlay()


def style(window):
    return user32.GetWindowLongW(window._handle, -20)


def press_f8(window):
    window._root.after(0, window._talk)
    time.sleep(0.2)


def soon(action):
    threading.Timer(0.3, action).start()


def run(window, work):
    problems = []

    def safely():
        try:
            work()
        except BaseException as e:
            problems.append(e)
    window.run(safely)
    if problems:
        raise problems[0]


def test_one_press_keeps_listening_across_tasks(window):
    def work():
        soon(lambda: press_f8(window) or window._sentence("open youtube"))
        assert window.next_task(None) == "open youtube"
        window.say("Open YouTube", "working")
        time.sleep(0.2)
        # The agent can click through it, and it still doesn't take the keyboard.
        assert style(window) & CLICK_THROUGH and style(window) & NO_FOCUS
        assert window.hear() == ""
        window._sentence("and search for cats")
        window._sentence("funny ones")
        assert window.hear() == "and search for cats funny ones" and window.hear() == ""
        window.say("Done")
        soon(lambda: window._sentence("scroll down"))  # no second press
        assert window.next_task(None) == "scroll down"
        assert window._ears.on and window._ears.starts == 1 and window._state == "listening"
        assert not style(window) & CLICK_THROUGH
    run(window, work)


@pytest.mark.parametrize("how", ["say stop", "press F8"])
def test_stopping_a_task(window, how):
    def work():
        soon(lambda: press_f8(window) or window._sentence("open youtube"))
        window.next_task(None)
        window.say("Open YouTube", "working")
        time.sleep(0.2)
        window._sentence("Stop.") if how == "say stop" else press_f8(window)
        with pytest.raises(Stopped):
            window.hear()
        assert window._ears.on is (how == "say stop")  # F8 turns the listening off too
        soon(lambda: window._heard.put("typed task"))
        assert window.next_task(None) == "typed task" and window.hear() == ""
    run(window, work)


def test_only_the_button_can_say_yes(window):
    def ask(action):
        soon(action)
        return window.confirm("Pay?")

    def work():
        soon(lambda: window._sentence("buy it"))
        window.next_task(None)
        assert ask(lambda: window._answer(True)) is True
        assert ask(lambda: window._answer(False)) is False
        assert ask(lambda: window._sentence("No.")) is False
        assert ask(lambda: window._sentence("Yes") or time.sleep(0.2) or window._answer(False)) is False
    run(window, work)


def test_closing_it_ends_everything_and_never_means_yes(window):
    def work():
        soon(lambda: window._root.after(0, window._close))
        assert window.confirm("Pay?") is False
        assert window.next_task(None) is None
        with pytest.raises(Stopped):
            window.hear()
    run(window, work)


def test_a_brief_failure_to_open_is_retried(monkeypatch):
    results = iter([overlay.tk.TclError("couldn't read file"), "window"])

    def opens():
        result = next(results)
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(overlay.tk, "Tk", opens)
    assert overlay.open_window() == "window"


def alt_f4(window):
    user32.PostMessageW(window._handle, 0x10, 0, 0)
    time.sleep(0.3)


def test_the_agent_cannot_close_its_own_window(window):
    def work():
        window.say("Close this window", "working")
        time.sleep(0.2)
        alt_f4(window)
        assert not window.closed and window.hear() == ""
        window.say("Done")
        time.sleep(0.2)
        alt_f4(window)  # when it isn't working, that was you
        assert window.closed
    run(window, work)


def test_if_the_window_vanishes_the_agent_stops_without_a_crash(window):
    def work():
        window.say("Working", "working")
        window._root.after(0, window._root.destroy)
        time.sleep(0.5)
        with pytest.raises(Stopped):
            window.hear()
    run(window, work)
