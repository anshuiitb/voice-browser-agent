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


def test_asks_before_enter_could_send_something(screen):
    assert "may send" in screen.needs_ok("type", {"text": "hi", "press_enter": True})
    assert "may send" in screen.needs_ok("press_key", {"key": "Enter"})
    assert not screen.needs_ok("type", {"text": "hi", "press_enter": False})
    screen.front["box"] = {"name": "Address and search bar", "password": False}
    assert not screen.needs_ok("type", {"text": "cats", "press_enter": True})


@pytest.mark.parametrize("key, asks", [("win+r", True), ("alt+f4", True), ("Delete", True), ("ctrl+a", False), ("down", False)])
def test_asks_before_powerful_keys(screen, key, asks):
    assert bool(screen.needs_ok("press_key", {"key": key})) is asks


def test_asks_before_typing_in_a_terminal(screen):
    screen.front["program"] = "windowsterminal"
    assert "run commands" in screen.needs_ok("type", {"text": "dir", "press_enter": False})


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
