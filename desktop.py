"""The 'hands' for the whole computer: sees the screen and uses the real mouse and keyboard.

Has the same methods as browser.py, so agent.py works with either. It works on the window in
front, whatever app that is, so your own Edge or Chrome is used with your own logins.

To stop it at any time: press F9, or push the mouse into the top-left corner.
"""
import ctypes
import io
import math
import os
import re
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

import comtypes.client
from PIL import Image, ImageGrab
from pynput.keyboard import Controller as Keyboard
from pynput.keyboard import Key, KeyCode
from pynput.mouse import Button
from pynput.mouse import Controller

import apps
import blender
import clipboard
from browser import HUMAN_CHECK_TEXT, Browser, difference

user32 = ctypes.windll.user32
user32.GetForegroundWindow.restype = ctypes.c_void_p
# Without this, Windows gives scaled positions and clicks land in the wrong place.
user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as UIA  # noqa: E402  (made by the line above)

PICTURE_WIDTH = 1440
STOP_KEY = 0x78  # F9
MAX_CONTROLS, MAX_FROM_PAGE = 70, 42  # leave room for browser tabs, which come after the page
KINDS = {50000: "button", 50031: "button", 50005: "link", 50004: "text box", 50002: "checkbox", 50013: "radio",
         50003: "combobox", 50007: "list item", 50011: "menu item", 50019: "tab", 50024: "tree item", 50015: "slider"}
TEXT, DOCUMENT, TAB, WINDOW, PANE = 50020, 50030, 50019, 50032, 50033
BROWSER_TAB = "browser tab"
PROPERTIES = {"kind": 30003, "name": 30005, "box": 30001, "offscreen": 30022, "enabled": 30010, "password": 30019,
              "toggle": 30086, "selected": 30079, "expanded": 30070, "value": 30045}
TEXT_BOXES = (50004, 50030)  # a text field, and a document such as Notepad's
TYPE_UP_TO = 20  # letters. Longer text is pasted, as even slow typing sometimes loses a letter
BROWSERS = ("msedge", "chrome", "brave", "firefox")
# Anything typed here can change the computer itself.
POWERFUL = ("windowsterminal", "cmd", "powershell", "pwsh", "conhost", "mintty", "regedit", "mmc", "code")
CLOSE_KEYS = ("alt+f4", "ctrl+w", "ctrl+f4", "ctrl+shift+w", "ctrl+q", "alt+space")
PROBLEM = re.compile(
    r"^(sorry[,.]? |oops|uh[- ]oh|an (unknown |unexpected )?error|error\b|something went wrong|playback error|"
    r"(this|the) (video|page|site|content|item)( is|'s|’s| isn't| isn’t| can't| can’t).{0,20}"
    r"(unavailable|available|reached|found|played)|(unable|failed) to |can(no|'|’)t (play|load|connect|reach)|"
    r"connection (lost|failed)|no internet)", re.I)
KEYS = {"ctrl": Key.ctrl, "control": Key.ctrl, "alt": Key.alt, "shift": Key.shift, "win": Key.cmd, "windows": Key.cmd,
        "meta": Key.cmd, "cmd": Key.cmd, "enter": Key.enter, "return": Key.enter, "esc": Key.esc, "escape": Key.esc,
        "tab": Key.tab, "space": Key.space, "backspace": Key.backspace, "delete": Key.delete, "del": Key.delete,
        "up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right, "arrowup": Key.up, "arrowdown": Key.down,
        "arrowleft": Key.left, "arrowright": Key.right, "home": Key.home, "end": Key.end, "pageup": Key.page_up,
        "pagedown": Key.page_down, "insert": Key.insert, "capslock": Key.caps_lock, "numlock": Key.num_lock,
        "printscreen": Key.print_screen, "menu": Key.menu, "plus": "+", "volumeup": Key.media_volume_up,
        "volumedown": Key.media_volume_down, "mute": Key.media_volume_mute, "playpause": Key.media_play_pause,
        "nexttrack": Key.media_next, "previoustrack": Key.media_previous, **{f"f{n}": getattr(Key, f"f{n}") for n in range(1, 13)}}


class Stopped(Exception):
    """You stopped the agent."""


def keys_in(text: str) -> list:
    """'ctrl+s' -> [Key.ctrl, 's']"""
    keys = []
    for name in re.split(r"\s*\+\s*", text.strip()) if len(text) > 1 else [text]:
        key = KEYS.get(name.lower().replace("_", "").replace(" ", ""), name.lower() if len(name) == 1 else None)
        if key is None:
            raise ValueError(f"Unknown key {name!r}")
        keys.append(key)
    return keys


def tab_title(name: str) -> str:
    """Edge and Chrome add notes such as ' - Memory usage - 23.9 MB' to a tab's name."""
    return re.sub(r" - (Memory usage|High memory usage) - .*$", "", name)


def window_title(handle) -> str:
    title = ctypes.create_unicode_buffer(300)
    user32.GetWindowTextW(ctypes.c_void_p(handle), title, 300)
    return title.value.replace("\u200b", "")


def program(handle) -> str:
    """Which program owns a window, such as 'msedge'."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(pid))
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    process = kernel32.OpenProcess(0x1000, False, pid)
    if not process:
        return ""
    path, size = ctypes.create_unicode_buffer(500), wintypes.DWORD(500)
    kernel32.QueryFullProcessImageNameW(ctypes.c_void_p(process), 0, path, ctypes.byref(size))
    kernel32.CloseHandle(ctypes.c_void_p(process))
    return Path(path.value).stem.lower()


def to_front(handle):
    if not handle or not user32.IsWindow(ctypes.c_void_p(handle)):
        return
    if user32.IsIconic(ctypes.c_void_p(handle)):
        user32.ShowWindow(ctypes.c_void_p(handle), 9)  # restore
    if user32.GetForegroundWindow() != handle:
        # Windows only lets a program switch windows just after some input. F24 does nothing in apps.
        user32.keybd_event(0x87, 0, 0, 0)
        user32.keybd_event(0x87, 0, 2, 0)
        user32.SetForegroundWindow(ctypes.c_void_p(handle))


def owner_of(handle) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(pid))
    return pid.value


def is_mine(handle) -> bool:
    """The agent's own small window, which it must never act on."""
    return bool(handle) and owner_of(handle) == os.getpid()


def window_behind_mine():
    """The window you are looking at: the topmost one that isn't the agent's, minimised or hidden."""
    user32.GetTopWindow.restype = user32.GetWindow.restype = ctypes.c_void_p
    handle, hidden = user32.GetTopWindow(None), wintypes.DWORD()
    while handle:
        h = ctypes.c_void_p(handle)
        if user32.IsWindowVisible(h) and not user32.IsIconic(h) and not is_mine(handle):
            # Windows keeps some app windows "cloaked": they count as visible but aren't on the screen.
            ctypes.windll.dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(hidden), 4)
            title, tool = window_title(handle), user32.GetWindowLongW(h, -20) & 0x80
            if title and title != "Program Manager" and not tool and not hidden.value:
                return handle
        handle = user32.GetWindow(h, 2)
    return None


class _Process(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_void_p),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD),
                ("priority", wintypes.LONG), ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260)]


def runs_me(handle) -> bool:
    """True for the terminal or editor the agent was started from: closing it ends the agent too."""
    kernel32 = ctypes.windll.kernel32
    kernel32.GetConsoleWindow.restype = kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    user32.GetAncestor.restype = ctypes.c_void_p
    console = kernel32.GetConsoleWindow()
    if console and user32.GetAncestor(ctypes.c_void_p(console), 3) == handle:
        return True
    snapshot, entry, parents = ctypes.c_void_p(kernel32.CreateToolhelp32Snapshot(2, 0)), _Process(), {}
    entry.size = ctypes.sizeof(entry)
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        parents[entry.pid] = entry.parent, entry.name.lower()
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    pid, seen, wanted = os.getpid(), set(), owner_of(handle)
    while pid in parents and pid not in seen:
        seen.add(pid)
        pid = parents[pid][0]
        # A double-clicked shortcut is started by Explorer, which also owns every folder window.
        if pid == wanted and parents.get(pid, (0, ""))[1] != "explorer.exe":
            return True
    return False


class Mouse(Controller):
    """Moves the way a real mouse does. pynput only puts the pointer somewhere, and apps like Paint
    then ignore the next press, as they never saw the mouse arrive."""
    def _position_set(self, pos):
        x, y = int(pos[0]), int(pos[1])
        left, top, wide, high = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))  # all the monitors together
        across, down = (int(((v - start) + 0.5) * 65536 / size) for v, start, size in ((x, left, wide), (y, top, high)))
        user32.mouse_event(0x0001 | 0x4000 | 0x8000, across, down, 0, 0)  # move, on all monitors, to an exact place
        if self._position_get() != (x, y):
            super()._position_set((x, y))


class Desktop:
    def __init__(self, only=None, stay=False):
        """only: for testing, refuse to touch any window but this one.
        stay: leave the windows as they are, instead of minimising the one you spoke from."""
        self._only, self._stay = only, stay
        self._pasted = ""
        self._mouse, self._keyboard = Mouse(), Keyboard()
        self._uia = comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
        self._want = self._uia.CreateCacheRequest()
        for number in PROPERTIES.values():
            self._want.AddProperty(number)
        self._home = self._working_on = None
        self._brief = False
        self._size = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)

    # --- Giving the screen to the agent and back to you ---

    def take_over(self):
        """Move the window you spoke from out of the way, so the agent sees your apps."""
        user32.GetAsyncKeyState(STOP_KEY)  # forget earlier presses
        if self._only or self._stay:
            return self._leave_my_window()
        self._home = user32.GetForegroundWindow()
        user32.ShowWindow(ctypes.c_void_p(self._home), 6)  # minimise
        time.sleep(0.4)
        if self._working_on and self._working_on != self._home:
            to_front(self._working_on)
            time.sleep(0.2)

    def _leave_my_window(self):
        """If the agent's own window has the keyboard, "this window" would mean that one. Go to the one behind it."""
        if not self._only and is_mine(user32.GetForegroundWindow()):
            to_front(window_behind_mine())
            time.sleep(0.2)

    def hand_back(self):
        if self._home:
            self._working_on = user32.GetForegroundWindow()
            to_front(self._home)

    def close(self):
        pass  # your apps stay open

    def _check_stop(self):
        x, y = self._mouse.position
        if user32.GetAsyncKeyState(STOP_KEY) or (x <= 2 and y <= 2):
            raise Stopped("You stopped the agent.")

    # --- Looking ---

    def _elements(self, handle) -> list[dict]:
        """Everything Windows knows about what's inside a window."""
        try:
            found = self._uia.ElementFromHandle(ctypes.c_void_p(handle)).FindAllBuildCache(
                UIA.TreeScope_Descendants, self._uia.CreateTrueCondition(), self._want)
            return [self._details(found.GetElement(i)) for i in range(min(found.Length, 3000))]
        except Exception:  # the window is closing or not answering
            return []

    @staticmethod
    def _details(element) -> dict:
        return {name: element.GetCachedPropertyValue(number) for name, number in PROPERTIES.items()}

    @staticmethod
    def _state(e) -> str:
        states = []
        if e["toggle"] in (0, 1):
            states.append("ON" if e["toggle"] else "OFF")
        if e["selected"]:
            states.append("selected")
        if e["expanded"] in (0, 1):
            states.append("open" if e["expanded"] else "closed")
        if not e["enabled"]:
            states.append("disabled")
        if e["password"]:
            states.append("password box")
        elif e["kind"] == 50004:
            states.append(f'contains "{str(e["value"])[:60]}"' if e["value"] else "empty")
        return ", ".join(states)

    def _windows_in_front(self) -> list:
        """The window in front, plus any menu or pop-up its program is showing above it."""
        front = user32.GetForegroundWindow()
        if not front:
            return []
        pid, owner = wintypes.DWORD(), wintypes.DWORD()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(front), ctypes.byref(pid))
        above = []
        user32.GetWindow.restype = ctypes.c_void_p
        handle = user32.GetWindow(ctypes.c_void_p(front), 3)  # the one just above
        while handle and len(above) < 50:
            user32.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(owner))
            if owner.value == pid.value and user32.IsWindowVisible(ctypes.c_void_p(handle)):
                above.append(handle)
            handle = user32.GetWindow(ctypes.c_void_p(handle), 3)
        return [*reversed(above), front]

    def _controls(self, elements) -> list[dict]:
        width, height = self._size
        found, seen = [], set()
        # A web page's own controls come first; the browser's toolbar and tabs are rarely what you mean.
        from_page = 0
        front = user32.GetForegroundWindow()
        window = wintypes.RECT()
        in_browser = bool(front) and program(front) in BROWSERS
        if in_browser:
            user32.GetWindowRect(ctypes.c_void_p(front), ctypes.byref(window))
        # Hidden or closed tabs can leave a page box that covers the whole window, tab strip and all.
        page = next((e["box"] for e in elements if e["kind"] == DOCUMENT and e["box"] and e["box"][2] > 0
                     and not e["offscreen"] and (not in_browser or e["box"][1] > window.top + 40)), None)

        def place(e):
            """0: in the page, 1: a browser tab, 2: the rest of the window"""
            if not page or not e["box"]:
                return 2
            left, top, w, h = page
            if left <= e["box"][0] < left + w and top <= e["box"][1] < top + h:
                return 0
            return 1 if e["kind"] == TAB else 2

        def where(e):
            # Browser tabs sit in the window's top strip, even while the page itself isn't listed yet.
            if in_browser and e["kind"] == TAB and e["box"] and e["box"][1] < (page[1] if page else window.top + 120):
                return 1
            return place(e)
        for e in sorted(elements, key=where):
            name = re.sub(r"\s+", " ", str(e["name"] or "")).strip()[:70]
            if e["kind"] not in KINDS or not name or e["offscreen"] or not e["box"]:
                continue
            left, top, w, h = e["box"]
            x, y = left + w / 2, top + h / 2
            if w < 5 or h < 5 or not (0 <= x < width and 0 <= y < height) or (name, int(x), int(y)) in seen:
                continue
            spot, kind = where(e), KINDS[e["kind"]]
            if spot == 0:
                from_page += 1
                if from_page > MAX_FROM_PAGE:
                    continue
            if spot == 1:
                # Narrow tabs show their X in the middle, so aim near the left edge, at the icon.
                kind, name, x = BROWSER_TAB, tab_title(name), left + min(14, w / 3)
            elif spot == 2 and page and name.lower() == "close tab":
                continue  # these don't say which tab; close_tab does it properly
            seen.add((name, int(x), int(y)))
            found.append({"number": len(found) + 1, "kind": kind, "name": name, "state": self._state(e),
                          "x": round(x / width * 1000), "y": round(y / height * 1000)})
            if len(found) >= MAX_CONTROLS:
                break
        return found

    def screenshot(self) -> bytes:
        picture = ImageGrab.grab()
        picture = picture.resize((PICTURE_WIDTH, round(picture.height * PICTURE_WIDTH / picture.width)), Image.LANCZOS)
        out = io.BytesIO()
        picture.save(out, "PNG")
        return out.getvalue()

    def observe(self) -> dict:
        self._leave_my_window()  # Windows may pick it when another window closes
        before = user32.GetForegroundWindow()
        first, started = self.screenshot(), time.time()
        elements = self._everything_in_front()  # reading the controls fills the gap between the two pictures
        time.sleep(max(0, 0.4 - (time.time() - started)))
        png = self.screenshot()
        front = user32.GetForegroundWindow()
        if front != before or difference(first, png) > 0.0005:
            elements = self._everything_in_front()  # something changed meanwhile, so the list may be old
        self._looked_at = front
        in_browser = bool(self._looked_at) and program(self._looked_at) in BROWSERS
        for _ in range(5):  # browsers list a page's contents only a moment after it loads
            if self._page_is_listed(elements, in_browser):
                break
            time.sleep(0.4)
            elements = self._everything_in_front()
        problem = next((str(e["name"]).strip()[:150] for e in elements if e["kind"] == TEXT and not e["offscreen"]
                        and len(str(e["name"])) <= 200 and PROBLEM.search(str(e["name"]).strip())), "")
        return {"png": png, "controls": self._controls(elements), "problem": problem,
                "moving": difference(first, png) > 0.004}

    def _everything_in_front(self) -> list[dict]:
        return [e for handle in self._windows_in_front() for e in self._elements(handle)]

    @staticmethod
    def _page_is_listed(elements, in_browser) -> bool:
        """False if there should be a web page but nothing with a name in it yet."""
        page = next((i for i, e in enumerate(elements) if e["kind"] == DOCUMENT), None)
        if page is None:
            return not in_browser
        left, top, w, h = elements[page]["box"] or (0, 0, 0, 0)
        return any(e["name"] and e["box"] and left <= e["box"][0] < left + w and top <= e["box"][1] < top + h
                   for e in elements[page + 1:])

    def _address(self) -> str:
        front = user32.GetForegroundWindow()
        if not front or program(front) not in BROWSERS:
            return ""
        return next((e["value"] for e in self._elements(front) if e["kind"] == DOCUMENT and e["value"]), "")

    def program(self) -> str:
        front = user32.GetForegroundWindow()
        return program(front) if front else ""

    def location(self) -> str:
        front = user32.GetForegroundWindow()
        address = self._address()
        return f"{address} in the window " * bool(address) + f'"{window_title(front) if front else "Windows desktop"}"'

    def human_check(self) -> bool:
        return any(HUMAN_CHECK_TEXT.search(str(e["name"])) for e in self._elements(user32.GetForegroundWindow())
                   if not e["offscreen"] and e["name"])

    def _point(self, args, prefix=""):
        return tuple(int(args[prefix + axis] / 1000 * size) for axis, size in zip("xy", self._size))

    def what_is_at(self, args) -> str:
        if "x" not in args or "y" not in args:
            return ""
        try:
            element = self._uia.ElementFromPointBuildCache(wintypes.POINT(*self._point(args)), self._want)
            walker, e = self._uia.ControlViewWalker, None
            for _ in range(4):  # an icon or label inside a button counts as the button
                details = self._details(element)
                e = e or details
                if details["kind"] in KINDS:
                    e = details
                    break
                element = walker.GetParentElementBuildCache(element, self._want)
                if not element:
                    break
            state = {0: " (OFF)", 1: " (ON)"}.get(e["toggle"], "")
            return f"{KINDS.get(e['kind'], 'area')}: {str(e['name'] or '(no name)').strip()[:80]}{state}"
        except Exception:
            return "unknown"

    # --- Acting ---

    def needs_ok(self, name, args) -> str:
        """Why you should be asked first, whatever the model thinks. Empty if there's no need."""
        front, task = user32.GetForegroundWindow(), args.get("task", "").lower()
        where = window_title(front) if front else "the desktop"
        told_to_close = re.search(r"\b(clos|quit|exit|shut)", task)
        if self._closes_window(name, args):
            if runs_me(front):
                return f"Close {where!r}? I'm running inside it, so I would stop too"
            # "Close Notepad" is enough, but only for Notepad. "Close the news tab" never closes a window.
            words = set(re.findall(r"\w{3,}", f"{where} {program(front) if front else ''}".lower())) | {"window", "app", "it"}
            if told_to_close and not re.search(r"\btabs?\b", task) and words & set(re.findall(r"\w+", task)):
                return ""
            return f"Close the WHOLE window {where!r}"
        if name == "blender" and not blender.check(args["code"]) and blender.deletes(args["code"]) and not re.search(
                r"delet|remov|eras|clear|get rid|replac|start (over|again)|empty", task):
            return "Delete things from your Blender scene"
        if name == "close_tab" and not told_to_close:
            return f"Close the tab {args.get('tab', '')!r}"
        keys = str(args.get("key") or "+".join(args.get("keys", []))).lower().replace(" ", "")
        enter = args.get("press_enter") or "\n" in args.get("text", "") or keys.endswith(("enter", "return"))
        if name in ("type", "press_key", "hotkey", "hold_key") and enter and front and program(front) in POWERFUL:
            return f"Press Enter in {where!r}, which can run commands"
        if name in ("press_key", "hotkey", "hold_key") and (
                re.search(r"\b(win|windows|cmd|meta)\+[rx]$", keys)  # these open the way to run commands
                or re.search(r"\bdel(ete)?$", keys) and not re.search(r"delet|remov|eras|clear", task)):
            return f"Press {keys} in {where!r}"
        return ""

    def _closes_window(self, name, args) -> bool:
        """The X in a window's corner, or a shortcut for it. The model is never trusted with this."""
        front = user32.GetForegroundWindow()
        if not front:
            return False
        if name in ("press_key", "hotkey", "hold_key"):
            keys = str(args.get("key") or "+".join(args.get("keys", []))).lower().replace(" ", "")
            return keys.replace("control", "ctrl") in CLOSE_KEYS
        if "click" not in name or "x" not in args:
            return False
        x, y = self._point(args)
        box = wintypes.RECT()
        user32.GetWindowRect(ctypes.c_void_p(front), ctypes.byref(box))
        in_corner = box.right - 90 <= x <= box.right + 5 and box.top - 5 <= y <= box.top + 60
        named_close = re.search(r": close( window| all.*)?$", self.what_is_at(args), re.I) and y <= box.top + 80
        return bool(in_corner or named_close)

    def _tabs(self) -> list[dict]:
        return [c for c in self._controls(self._everything_in_front()) if c["kind"] == BROWSER_TAB]

    def _close_tab(self, a) -> dict:
        tabs = self._tabs()
        wanted = next((t for t in tabs if t["name"] == a["tab"] and abs(t["x"] - a["x"]) <= 3), None)
        if not wanted:
            raise ValueError("That tab isn't there any more. Look again.")
        if len(tabs) < 2:
            raise ValueError("That is the only tab, so closing it would close the whole window. Tell the user.")
        self._mouse.position = self._point(wanted)
        time.sleep(0.05)
        self._mouse.click(Button.middle, 1)  # closes exactly the tab under the mouse, in Edge and Chrome
        time.sleep(0.8)
        left = self._tabs()
        if len(left) != len(tabs) - 1:
            raise ValueError(f"There were {len(tabs)} tabs and now there are {len(left)}. Check before doing more.")
        return {"closed_tab": wanted["name"], "tabs_left": len(left)}

    def _focused(self):
        try:
            return self._details(self._uia.GetFocusedElementBuildCache(self._want))
        except Exception:
            return None

    def glance(self) -> dict:
        """Just enough to do a simple command without a full look."""
        self._leave_my_window()
        self._looked_at = front = user32.GetForegroundWindow()
        title, box = window_title(front) if front else "", wintypes.RECT()
        if front:
            user32.GetWindowRect(ctypes.c_void_p(front), ctypes.byref(box))
        centre = (box.left + box.right) / 2 / self._size[0], (box.top + box.bottom) / 2 / self._size[1]
        x, y = centre if box.right > box.left and all(0 < c < 1 for c in centre) else (0.5, 0.5)
        in_browser = bool(front) and program(front) in BROWSERS
        return {"title": title, "in_browser": in_browser, "x": round(x * 1000), "y": round(y * 1000),
                "blank_tab": in_browser and title.lower().startswith("new tab")}

    def execute(self, name: str, args: dict, brief=False) -> dict:
        """brief: another action follows at once, so don't wait for the screen to finish changing."""
        self._check_stop()
        self._brief = brief
        try:
            front = user32.GetForegroundWindow()
            if self._only and front != self._only:
                raise Stopped("Another window came to the front, so the test stopped.")
            if name not in ("open_app", "navigate", "open_new_tab", "wait", "take_screenshot") and front != self._looked_at:
                raise ValueError("A different window came to the front, so nothing was done. Look again.")
            if name not in ("open_app", "navigate", "open_new_tab", "wait", "take_screenshot") and is_mine(front):
                raise ValueError("No other window is open, so there is nothing to act on. Open an app, or tell the user.")
            closing = self._closes_window(name, args)  # you were asked about this one
            in_browser = bool(front) and program(front) in BROWSERS
            tabs = len(self._tabs()) if in_browser and name != "close_tab" else 0
            owner, before = program(front) if front else "", set(apps._windows())
            extra = self._run(name, args) or {}
            time.sleep(0.25 if brief else 0.7)  # let the app react
            # Only if the same window is still in front: another one can have fewer tabs.
            if tabs and not closing and name != "drag" and user32.GetForegroundWindow() == front and len(self._tabs()) < tabs:
                raise Stopped("A tab closed that I didn't mean to close, so I stopped. Ctrl+Shift+T brings it back.")
            gone = front and not (user32.IsWindow(ctypes.c_void_p(front)) and user32.IsWindowVisible(ctypes.c_void_p(front)))
            if gone and not closing and name not in ("open_app", "navigate", "open_new_tab"):
                # Some windows close once you've used them, such as Chrome's list of profiles. That's fine if the same
                # program is in front next, or something new opened. If not, going on would act on whatever was behind it.
                if not self._replaced(front, owner, before):
                    raise Stopped("The window I was working in closed, so I stopped before touching anything else.")
                extra["window_closed"] = f"It closed, and {window_title(user32.GetForegroundWindow())!r} is in front now"
            return {"status": "ok", **extra}
        except Stopped:
            raise
        except Exception as e:
            return {"error": str(e)[:500]}

    def _replaced(self, closed, owner, before, wait=4) -> bool:
        end = time.time() + wait
        while True:
            self._leave_my_window()
            front = user32.GetForegroundWindow()
            if front and front != closed and (program(front) == owner or front not in before and front in apps._windows()):
                return True
            if time.time() > end:
                return False
            time.sleep(0.2)

    def _type_with_shift(self, text: str):
        """Capitals and signs like _ are normally sent as text instead of keys, which apps that draw themselves ignore."""
        for letter in text:
            found = user32.VkKeyScanW(ctypes.c_wchar(letter)) & 0xFFFF if letter <= "\uffff" else 0  # not an emoji
            if found >> 8 != 1:  # it needs no Shift, or this keyboard can't type it with Shift alone
                self._keyboard.type(letter)
                continue
            key = KeyCode.from_vk(found & 0xFF)
            capslock = letter.isalpha() and user32.GetKeyState(0x14) & 1  # Shift would then give a small letter
            if capslock:
                self._keyboard.tap(key)
            else:
                with self._keyboard.pressed(Key.shift):
                    self._keyboard.tap(key)

    def _press(self, text):
        keys = keys_in(text)
        for key in keys:
            self._keyboard.press(key)
        for key in reversed(keys):
            self._keyboard.release(key)

    @contextmanager
    def _holding(self, keys):
        """Keep keys such as 'ctrl+shift' down for a while. Always lets go, even if something fails."""
        keys = keys_in(keys) if keys else []
        try:
            for key in keys:
                self._keyboard.press(key)
            yield
        finally:
            for key in reversed(keys):
                self._keyboard.release(key)

    def _pause(self, seconds):
        """Wait, but stop at once if you press F9."""
        end = time.time() + seconds
        while time.time() < end:
            self._check_stop()
            time.sleep(min(0.05, max(0, end - time.time())))

    def _drag(self, a):
        points = [self._point({"x": x, "y": y}) for x, y in a["path"]]
        legs = list(zip(points, points[1:]))
        lengths = [math.dist(*leg) for leg in legs]
        seconds = a.get("seconds") or min(3, 0.4 + sum(lengths) / 1500)
        button = {"right": Button.right, "middle": Button.middle}.get(a.get("button"), Button.left)
        with self._holding(a.get("hold")):
            self._mouse.position = points[0]
            time.sleep(0.1)
            self._mouse.press(button)
            try:
                time.sleep(0.15)  # some apps only notice a drag after a moment
                for (start, end), length in zip(legs, lengths):
                    steps = max(3, int(length / 12))
                    for i in range(1, steps + 1):
                        self._mouse.position = tuple(round(s + (e - s) * i / steps) for s, e in zip(start, end))
                        self._pause(seconds * length / max(1, sum(lengths)) / steps)
                time.sleep(0.2)
            except Stopped:
                self._press("escape")  # so it isn't dropped halfway
                raise
            finally:
                self._mouse.release(button)

    def _mouse_click(self, a):
        button = {"right": Button.right, "middle": Button.middle}.get(a.get("button"), Button.left)
        with self._holding(a.get("hold")):
            self._mouse.position = self._point(a)
            time.sleep(0.05)
            if not a.get("seconds"):
                return self._mouse.click(button, a.get("clicks", 1))
            self._mouse.press(button)
            try:
                self._pause(a["seconds"])
            finally:
                self._mouse.release(button)

    def _blender(self, code) -> dict:
        """Turn the editor in the middle of the window into a Python console, run the script, and turn it back."""
        front = user32.GetForegroundWindow()
        if program(front) != "blender":
            raise ValueError("Blender isn't the window in front. Open it first.")
        wrong = blender.check(code)
        if wrong:
            raise ValueError(f"The script was not run: {wrong}. It may only build and change things in the scene.")
        line, answer = blender.prepare(code)
        box = wintypes.RECT()
        user32.GetWindowRect(ctypes.c_void_p(front), ctypes.byref(box))
        self._mouse.position = (box.left + (box.right - box.left) * 2 // 5, box.top + (box.bottom - box.top) * 9 // 20)
        time.sleep(0.15)
        for _ in range(2):  # Blender's welcome screen can swallow the first try
            self._press("shift+f4")
            time.sleep(0.5)
            with clipboard.holding(line):  # pasted, as typed letters would be shortcuts if the console didn't open
                self._press("ctrl+v")
                time.sleep(0.3)
            self._press("enter")
            result = self._blender_result(front, answer)
            if result:
                if "error" in result:
                    raise ValueError(f"The script failed, so nothing was added. {result['error']}")
                return {"note": blender.summary(result)}
            self._press("shift+f5")  # back to the 3D view
            time.sleep(0.5)
        raise ValueError("Blender didn't run the script. Close any pop-up in it, then try again.")

    def _blender_result(self, window, answer, wait=60):
        """None if the script never started. While one is running, Blender's window doesn't respond."""
        started = quiet_since = time.time()
        while time.time() - started < wait:
            self._pause(0.2)
            result = blender.read(answer)
            if result:
                time.sleep(0.5)  # let it draw the result
                return result
            if user32.IsHungAppWindow(ctypes.c_void_p(window)):
                quiet_since = time.time()
            elif time.time() - quiet_since > 6:
                return None
        raise ValueError("The script is taking more than a minute. Look at Blender before doing more.")

    def _go_to(self, url, new_tab):
        url = Browser._web_address(url)
        front = user32.GetForegroundWindow()
        if front and program(front) in BROWSERS:
            self._press("ctrl+t" if new_tab else "ctrl+l")
            time.sleep(0.4)
            self._keyboard.type(url)
            time.sleep(0.2)
            self._press("delete")  # drop the browser's own suggestion
            self._press("enter")
        else:
            os.startfile(url)  # your default browser, with your logins
        time.sleep(0.6 if self._brief else 2)

    def _run(self, name, a):
        if name == "open_app":
            before = set(apps._windows())
            result = apps.open_app(a["name"])
            time.sleep(0.5)
            new = [h for h in apps._windows() if h not in before]
            if new and user32.GetForegroundWindow() not in new:
                to_front(new[0])
            return result
        if name == "close_tab":
            return self._close_tab(a)
        if name == "blender":
            return self._blender(a["code"])
        if name in ("navigate", "open_new_tab"):
            return self._go_to(a["url"], new_tab=name == "open_new_tab")
        if name in ("click", "double_click", "triple_click", "right_click", "middle_click"):
            self._mouse.position = self._point(a)
            time.sleep(0.05)
            button = {"right_click": Button.right, "middle_click": Button.middle}.get(name, Button.left)
            self._mouse.click(button, {"double_click": 2, "triple_click": 3}.get(name, 1))
        elif name == "mouse_click":
            self._mouse_click(a)
        elif name == "drag":
            self._drag(a)
        elif name == "hold_key":
            with self._holding(a["key"]):
                self._pause(a["seconds"])
        elif name in ("hover", "move"):
            x, y = self._point(a)
            self._mouse.position = (x - 3, y)  # a tiny movement makes hidden buttons appear
            time.sleep(0.05)
            self._mouse.position = (x, y)
        elif name == "type":
            box = self._focused()
            if box and box["password"]:
                raise ValueError("That is a password box. The user must type it themselves.")
            # Apps that draw their own window have no real text boxes, and there Ctrl+A can do something else.
            draws_itself = bool(box) and box.get("kind") in (WINDOW, PANE)
            if a.get("replace") and not draws_itself:
                self._press("ctrl+a")
            text = a["text"]
            if box and box.get("kind") in TEXT_BOXES and (len(text) > TYPE_UP_TO or "\n" in text) and text != self._pasted:
                self._pasted = text  # if it's asked for again, pasting didn't work here, so then it's typed
                with clipboard.holding(text):
                    self._press("ctrl+v")
                    time.sleep(0.3)
            else:
                self._pasted = ""
                for letter in text:
                    self._check_stop()  # a long text takes a while, so F9 must work during it
                    self._type_with_shift(letter) if draws_itself else self._keyboard.type(letter)
                    time.sleep(0.01)  # Notepad loses or mixes up letters that come faster
            if a.get("press_enter"):
                self._press("enter")
        elif name == "press_key":
            for _ in range(a.get("times", 1)):
                self._check_stop()
                self._press(a["key"])
                time.sleep(0.04)
        elif name == "hotkey":
            self._press("+".join(a["keys"]))
        elif name == "scroll":
            self._mouse.position = self._point(a)
            n = a.get("amount", 5)
            dx, dy = {"up": (0, n), "down": (0, -n), "left": (-n, 0), "right": (n, 0)}[a["direction"]]
            self._mouse.scroll(dx, dy)
        elif name == "go_back":
            self._press("alt+left")
            time.sleep(1)
        elif name == "wait":
            time.sleep(min(a.get("seconds", 1), 30))
        elif name != "take_screenshot":
            raise ValueError(f"Unknown action: {name}")
