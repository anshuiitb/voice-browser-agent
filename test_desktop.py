"""Desktop safety rules. These never move the mouse, press a key or look at your windows."""
import pytest
from pynput.keyboard import Key

import desktop
from desktop import Desktop, Stopped, keys_in


@pytest.fixture
def screen(monkeypatch):
    d = Desktop()
    d.did, d._looked_at = [], 1
    front = {"window": 1, "program": "whatsapp", "box": {"name": "Type a message", "password": False}}
    monkeypatch.setattr(desktop, "user32", type("U", (), {
        "GetForegroundWindow": staticmethod(lambda: front["window"]),
        "GetAsyncKeyState": staticmethod(lambda _: front.get("stop", 0))}))
    monkeypatch.setattr(desktop, "program", lambda _: front["program"])
    monkeypatch.setattr(desktop, "window_title", lambda _: "Chat with Sam")
    monkeypatch.setattr(desktop, "is_mine", lambda h: h == 99)
    monkeypatch.setattr(desktop, "runs_me", lambda h: h == 50)
    monkeypatch.setattr(desktop.time, "sleep", lambda _: None)
    d._mouse = type("M", (), {"position": (500, 500)})()
    d._keyboard = type("K", (), {"type": lambda _, t: d.did.append(t), "press": lambda _, k: d.did.append(k),
                                 "release": lambda *_: None})()
    monkeypatch.setattr(d, "_focused", lambda: front["box"])
    d.front = front
    return d


def test_reads_key_names():
    assert keys_in("ctrl+S") == [Key.ctrl, "s"] and keys_in("+") == ["+"] and keys_in("Page Down") == [Key.page_down]
    with pytest.raises(ValueError):
        keys_in("banana")


@pytest.mark.parametrize("name, args, asks", [
    ("type", {"text": "hi", "press_enter": True}, False), ("press_key", {"key": "Enter"}, False),
    ("press_key", {"key": "ctrl+a"}, False), ("press_key", {"key": "win+d"}, False),
    ("press_key", {"key": "win+r"}, True), ("hotkey", {"keys": ["Win", "X"]}, True),
    ("press_key", {"key": "Delete"}, True), ("press_key", {"key": "Delete", "task": "delete this photo"}, False)])
def test_only_powerful_keys_ask(screen, monkeypatch, name, args, asks):
    monkeypatch.setattr(screen, "_closes_window", lambda *_: False)
    assert bool(screen.needs_ok(name, args)) is asks


def test_asks_before_running_a_command(screen):
    screen.front["program"] = "windowsterminal"
    assert not screen.needs_ok("type", {"text": "dir", "press_enter": False})
    for args in ({"text": "dir", "press_enter": True}, {"text": "dir\n"}):
        assert "run commands" in screen.needs_ok("type", args)
    assert "run commands" in screen.needs_ok("press_key", {"key": "Enter"})


def test_never_types_into_a_password_box(screen):
    screen.front["box"] = {"name": "Password", "password": True}
    assert "password" in screen.execute("type", {"text": "secret"})["error"] and screen.did == []


def test_does_nothing_if_another_window_popped_up(screen):
    screen.front["window"] = 2
    assert "different window" in screen.execute("type", {"text": "hi"})["error"] and screen.did == []


@pytest.mark.parametrize("how", ["key", "corner"])
def test_you_can_stop_it(screen, how):
    if how == "key":
        screen.front["stop"] = 1
    else:
        screen._mouse.position = (0, 0)
    with pytest.raises(Stopped):
        screen.execute("type", {"text": "hi"})
    assert screen.did == []


def test_page_controls_come_before_the_toolbar(screen):
    def e(kind, name, box):
        return {"kind": kind, "name": name, "box": box, "offscreen": False, "enabled": True, "password": False,
                "toggle": 2, "selected": False, "expanded": 3, "value": ""}
    screen._size = 1000, 1000
    found = screen._controls([e(50000, "Refresh", (10, 10, 20, 20)), e(50030, "Page", (0, 100, 1000, 900)),
                              e(50000, "Play", (50, 500, 20, 20)), e(50000, "New Tab", (90, 10, 20, 20))])
    assert [(c["number"], c["name"]) for c in found] == [(1, "Play"), (2, "Refresh"), (3, "New Tab")]


def test_closing_a_whole_window_asks(screen, monkeypatch):
    monkeypatch.setattr(desktop.user32, "GetWindowRect", staticmethod(lambda _, box: setattr(box._obj, "right", 1000)), raising=False)
    monkeypatch.setattr(screen, "what_is_at", lambda a: "button: Play")
    screen._size = 1000, 1000
    assert "WHOLE window" in screen.needs_ok("click", {"x": 985, "y": 20})
    assert not screen.needs_ok("click", {"x": 500, "y": 500})
    monkeypatch.setattr(screen, "what_is_at", lambda a: "button: Close")
    assert "WHOLE window" in screen.needs_ok("click", {"x": 300, "y": 20})
    assert not screen.needs_ok("click", {"x": 500, "y": 500})  # a pop-up's own Close button
    for keys in ("alt+f4", "Ctrl+W", "Control + Shift + W"):
        assert "WHOLE window" in screen.needs_ok("press_key", {"key": keys})


@pytest.mark.parametrize("task, asks", [
    ("close notepad", False), ("close this window", False), ("close the notepad tab", True),
    ("close spotify", True), ("write a note in notepad", True)])
def test_only_closes_the_window_you_named(screen, monkeypatch, task, asks):
    monkeypatch.setattr(screen, "_closes_window", lambda *_: True)
    monkeypatch.setattr(desktop, "window_title", lambda _: "Untitled - Notepad")
    assert bool(screen.needs_ok("press_key", {"key": "alt+f4", "task": task})) is asks


def test_closing_tabs_asks_only_if_you_did_not_mention_closing(screen, monkeypatch):
    monkeypatch.setattr(screen, "_closes_window", lambda *_: False)
    assert not screen.needs_ok("close_tab", {"tab": "Weather", "task": "close all tabs except music"})
    assert screen.needs_ok("close_tab", {"tab": "Weather", "task": "open the weather"})


def test_stops_if_its_window_disappears(screen, monkeypatch):
    monkeypatch.setattr(desktop.user32, "IsWindow", staticmethod(lambda _: 0), raising=False)
    monkeypatch.setattr(screen, "_closes_window", lambda *_: False)
    with pytest.raises(Stopped, match="before touching anything else"):
        screen.execute("type", {"text": "hi"})


def test_only_the_right_tab_is_closed(screen, monkeypatch):
    tabs = [{"name": "Weather", "x": 10, "y": 1}, {"name": "Cats", "x": 20, "y": 1}]
    screen._mouse = type("M", (), {"position": (500, 500), "click": lambda *_: tabs.pop(0)})()
    screen._size = 1000, 1000
    monkeypatch.setattr(desktop.user32, "IsWindow", staticmethod(lambda _: 1), raising=False)
    monkeypatch.setattr(desktop.user32, "IsWindowVisible", staticmethod(lambda _: 1), raising=False)
    monkeypatch.setattr(screen, "_tabs", lambda: list(tabs))
    assert "isn't there" in screen.execute("close_tab", {"tab": "Music", "x": 10, "y": 1})["error"] and len(tabs) == 2
    assert screen.execute("close_tab", {"tab": "Weather", "x": 10, "y": 1})["closed_tab"] == "Weather"
    assert "only tab" in screen.execute("close_tab", {"tab": "Cats", "x": 20, "y": 1})["error"] and len(tabs) == 1


def test_tabs_are_found_even_if_a_stale_page_covers_them(screen, monkeypatch):
    def e(kind, name, box, offscreen=False):
        return {"kind": kind, "name": name, "box": box, "offscreen": offscreen, "enabled": True, "password": False,
                "toggle": 2, "selected": False, "expanded": 3, "value": ""}
    monkeypatch.setattr(desktop, "program", lambda _: "msedge")
    monkeypatch.setattr(desktop.user32, "GetWindowRect", staticmethod(lambda _, box: None), raising=False)
    screen._size = 1000, 1000
    found = screen._controls([e(50030, "Old page", (0, 0, 1000, 1000)), e(50030, "Page", (0, 100, 1000, 900)),
                              e(50019, "Weather - Memory usage - 20 MB", (100, 10, 200, 30)), e(50000, "Play", (50, 500, 20, 20))])
    tab = next(c for c in found if c["kind"] == "browser tab")
    assert tab["name"] == "Weather" and tab["x"] == 114  # aimed at the left edge, away from its X


class Recorder:
    """Stands in for the mouse and keyboard, so tests never move the real ones."""
    def __init__(self, did):
        object.__setattr__(self, "did", did)

    def __setattr__(self, name, value):
        self.did.append(("move", value))

    @property
    def position(self):
        return 500, 500

    def __getattr__(self, name):
        return lambda *a: self.did.append((name, *a))


@pytest.fixture
def hands(monkeypatch):
    d = desktop.Desktop.__new__(desktop.Desktop)
    d.did, d._size = [], (1000, 1000)
    d._mouse, d._keyboard = Recorder(d.did), Recorder(d.did)
    monkeypatch.setattr(desktop.user32, "GetAsyncKeyState", staticmethod(lambda _: 0), raising=False)
    return d


def test_drag_presses_moves_and_lets_go(hands):
    hands._run("drag", {"path": [[100, 100], [300, 100], [300, 400]], "hold": "shift", "seconds": 0.1})
    did = hands.did
    assert did[:3] == [("press", Key.shift), ("move", (100, 100)), ("press", desktop.Button.left)]
    assert did[-2:] == [("release", desktop.Button.left), ("release", Key.shift)]
    moves = [d[1] for d in did if d[0] == "move"]
    assert (300, 100) in moves and moves[-1] == (300, 400) and len(moves) > 20


def test_stopping_a_drag_cancels_it_and_lets_go(hands, monkeypatch):
    checks = iter([None] * 3)

    def check():
        if next(checks, "stop") == "stop":
            raise Stopped("F9")
    monkeypatch.setattr(hands, "_check_stop", check)
    with pytest.raises(Stopped):
        hands._run("drag", {"path": [[100, 100], [900, 900]], "hold": "ctrl"})
    assert ("press", Key.esc) in hands.did and hands.did[-2:] == [("release", desktop.Button.left), ("release", Key.ctrl)]


def test_other_clicks_and_keys(hands):
    hands._run("mouse_click", {"x": 10, "y": 20, "button": "right"})
    hands._run("mouse_click", {"x": 10, "y": 20, "clicks": 2, "hold": "ctrl+shift"})
    assert ("click", desktop.Button.right, 1) in hands.did and ("click", desktop.Button.left, 2) in hands.did
    assert hands.did[-1] == ("release", Key.ctrl)
    hands.did.clear()
    hands._run("press_key", {"key": "down", "times": 3})
    assert hands.did.count(("press", Key.down)) == 3
    hands.did.clear()
    hands._run("hold_key", {"key": "w", "seconds": 0.05})
    assert hands.did == [("press", "w"), ("release", "w")]
    hands._run("scroll", {"x": 1, "y": 1, "direction": "right", "amount": 2})
    assert hands.did[-1] == ("scroll", 2, 0)


def test_holding_a_key_has_the_same_limits_as_pressing_it(screen, monkeypatch):
    monkeypatch.setattr(screen, "_closes_window", lambda *_: False)
    screen.front["program"] = "windowsterminal"
    assert screen.needs_ok("hold_key", {"key": "enter", "seconds": 0.1}) and screen.needs_ok("hold_key", {"key": "win+r"})


@pytest.fixture
def windows(screen, monkeypatch):
    """Windows by number: which program, how many tabs. do(action) changes what is in front."""
    screen.all = {1: ("msedge", 5)}
    screen.front["program"] = "msedge"
    desktop.user32.IsWindow = desktop.user32.IsWindowVisible = staticmethod(lambda h: (getattr(h, "value", h)) in screen.all)
    monkeypatch.setattr(desktop, "program", lambda h: screen.all.get(h, ("", 0))[0])
    monkeypatch.setattr(desktop.apps, "_windows", lambda: {h: str(h) for h in screen.all})
    monkeypatch.setattr(screen, "_tabs", lambda: ["tab"] * screen.all.get(screen.front["window"], ("", 0))[1])
    monkeypatch.setattr(screen, "_closes_window", lambda *_: False)

    def do(name, change):
        monkeypatch.setattr(screen, "_run", lambda *_: change())
        screen._looked_at = screen.front["window"]
        return screen.execute(name, {"x": 1, "y": 1})
    screen.do = do
    return screen


def test_opening_another_browser_with_fewer_tabs_does_not_stop_the_task(windows):
    def chrome_opens():
        windows.all[2] = ("chrome", 1)
        windows.front["window"] = 2
    assert windows.do("open_app", chrome_opens)["status"] == "ok"


def test_choosing_a_profile_closes_the_chooser_and_carries_on(windows):
    windows.all[2] = ("chrome", 0)
    windows.front["window"] = 2

    def pick():
        del windows.all[2]
        windows.all[3] = ("chrome", 1)
        windows.front["window"] = 3
    assert "window_closed" in windows.do("click", pick)


def test_still_stops_if_a_window_closes_and_another_app_is_behind_it(windows):
    windows.all[2] = ("notepad", 0)
    windows.front["window"] = 2

    def closes():
        del windows.all[2]
        windows.front["window"] = 1
    with pytest.raises(Stopped, match="before touching anything else"):
        windows.do("click", closes)


def test_still_stops_if_a_tab_closes_by_accident(windows):
    with pytest.raises(Stopped, match="A tab closed"):
        windows.do("click", lambda: windows.all.update({1: ("msedge", 4)}))


def test_this_window_never_means_the_agents_own(screen, monkeypatch):
    screen.front["window"] = 99
    monkeypatch.setattr(desktop, "window_behind_mine", lambda: 7)
    monkeypatch.setattr(desktop, "to_front", lambda h: screen.front.update(window=h))
    screen._stay = True
    screen.take_over()
    assert screen.front["window"] == 7


def test_nothing_is_pressed_if_only_its_own_window_is_open(screen):
    screen.front["window"] = screen._looked_at = 99
    assert "No other window" in screen.execute("press_key", {"key": "alt+f4"})["error"] and not screen.did


def test_asks_before_closing_the_window_it_runs_in(screen):
    screen.front["window"] = 50
    assert "I would stop too" in screen.needs_ok("press_key", {"key": "alt+f4", "task": "close this window"})
    screen.front["window"] = 1
    assert not screen.needs_ok("press_key", {"key": "alt+f4", "task": "close this window"})


def test_f9_works_while_typing_a_long_text(screen):
    screen._keyboard.type = lambda t: (screen.did.append(t), screen.front.update(stop=1))
    with pytest.raises(Stopped):
        screen.execute("type", {"text": "a" * 400})
    assert screen.did == ["a"]


def test_blender_scripts_only_run_in_blender_and_ask_before_deleting(screen):
    build, delete = "import bpy", "import bpy\nbpy.ops.object.delete()"
    assert "isn't the window in front" in screen.execute("blender", {"code": build})["error"]
    screen.front["program"] = "blender"
    assert "not run" in screen.execute("blender", {"code": "import os"})["error"] and not screen.did
    assert not screen.needs_ok("blender", {"code": build, "task": "make a robot"})
    assert screen.needs_ok("blender", {"code": delete, "task": "make a robot"})
    assert not screen.needs_ok("blender", {"code": delete, "task": "delete the cube and make a robot"})


@pytest.mark.parametrize("kind, direct", [(desktop.PANE, False), (50004, True)])  # 50004 is a real text box
def test_capitals_are_real_keys_in_apps_that_draw_themselves(screen, monkeypatch, kind, direct):
    from contextlib import contextmanager

    @contextmanager
    def pressed(key):
        screen.did.append("shift down")
        yield
        screen.did.append("shift up")
    monkeypatch.setattr(screen, "_focused", lambda: {"kind": kind, "password": False, "name": ""})
    monkeypatch.setattr(desktop.user32, "GetKeyState", staticmethod(lambda _: 0), raising=False)
    monkeypatch.setattr(desktop.user32, "VkKeyScanW", staticmethod(lambda c: 0x100 | ord(c.value) if c.value.isupper() else ord(c.value)), raising=False)
    screen._keyboard.pressed, screen._keyboard.tap = pressed, lambda key: screen.did.append(key.vk)
    screen.execute("type", {"text": "a4B"})
    assert screen.did[-3:] == ["a", "4", "B"] if direct else screen.did[-5:] == ["a", "4", "shift down", 0x42, "shift up"]


@pytest.mark.parametrize("arrives, corrected", [(True, 0), (False, 1)])
def test_the_mouse_really_moves_and_ends_up_exactly_there(monkeypatch, arrives, corrected):
    """Just placing the pointer makes apps like Paint ignore the next press."""
    moves, placed, at = [], [], [(0, 0)]

    def move(flags, x, y, *_):
        moves.append((flags, x, y))
        if arrives:
            at[0] = (x * 3000 // 65536 - 1000, y * 1000 // 65536)
    monkeypatch.setattr(desktop, "user32", type("U", (), {
        "GetSystemMetrics": staticmethod(lambda i: {76: -1000, 77: 0, 78: 3000, 79: 1000}[i]), "mouse_event": staticmethod(move)}))
    monkeypatch.setattr(desktop.Mouse, "_position_get", lambda _: at[0])
    monkeypatch.setattr(desktop.Controller, "_position_set", lambda _, p: placed.append(p))
    desktop.Mouse().position = (-300, 777)  # on a monitor to the left
    assert len(moves) == 1 and moves[0][0] == 0xC001 and len(placed) == corrected


def test_long_text_is_pasted_as_fast_typing_mixes_up_letters(screen, monkeypatch):
    from contextlib import contextmanager
    pasted = []

    @contextmanager
    def holding(text):
        pasted.append(text)
        yield
    monkeypatch.setattr(desktop.clipboard, "holding", holding)
    monkeypatch.setattr(screen, "_press", lambda key: screen.did.append(key))
    screen.front["box"] = {"kind": 50030, "name": "Text editor", "password": False}
    shopping = "Milk\nEggs"
    screen.execute("type", {"text": shopping})
    assert pasted == [shopping] and screen.did == ["ctrl+v"]
    screen.execute("type", {"text": shopping})  # asked again: this box may not take pasted text
    assert pasted == [shopping] and "".join(screen.did[1:]) == shopping
    screen.did.clear()
    screen.execute("type", {"text": "cats"})
    screen.front["box"] = {"kind": 50026, "name": "", "password": False}  # not a real text box
    screen.execute("type", {"text": "x" * 30})
    assert pasted == [shopping] and "".join(screen.did) == "cats" + "x" * 30
