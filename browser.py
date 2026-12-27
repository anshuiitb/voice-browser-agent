"""The 'hands': turns Gemini's actions into real browser input.

desktop.py has the same methods for the whole computer, so agent.py works with either.
"""
import io
import os
import re
import struct
import subprocess
import winreg
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

from apps import open_app

WIDTH, HEIGHT = 1440, 900  # only for hidden test windows
KEYS = {
    "ctrl": "Control", "control": "Control", "alt": "Alt", "shift": "Shift",
    "meta": "Meta", "cmd": "Meta", "command": "Meta", "win": "Meta",
    "enter": "Enter", "return": "Enter", "esc": "Escape", "escape": "Escape",
    "tab": "Tab", "space": "Space", "backspace": "Backspace", "delete": "Delete",
    "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
    "arrowup": "ArrowUp", "arrowdown": "ArrowDown", "arrowleft": "ArrowLeft",
    "arrowright": "ArrowRight", "home": "Home", "end": "End",
    "pageup": "PageUp", "pagedown": "PageDown",
}

# Signs that a page is asking "are you human?"
HUMAN_CHECK_TEXT = re.compile(
    r"select all (squares|images)|made by a human|unusual traffic|not a robot|"
    r"(verify|confirm|prove|checking)( that| if)? you( are|'re|’re) (a )?(human|not a (ro)?bot)|verifying you are human", re.I)
HUMAN_CHECK_FRAME = re.compile(r"recaptcha/(api2|enterprise)/bframe|hcaptcha\.com|challenges\.cloudflare\.com")


def key(name: str) -> str:
    if "+" in name and len(name) > 1:  # "ctrl+End" -> "Control+End"
        return "+".join(key(part.strip()) for part in name.split("+") if part.strip())
    return KEYS.get(name.lower().replace("_", ""), name)


# Lists what can be pressed or filled in, with its real name and state.
# On the desktop, Windows' accessibility tree can give the same list.
CONTROLS_JS = """() => {
    const kinds = "button, a[href], input:not([type=hidden]), textarea, select, summary, [role=button], " +
        "[role=switch], [role=checkbox], [role=tab], [role=menuitem], [role=option], [role=combobox], [role=textbox]";
    const found = [];
    for (const e of document.querySelectorAll(kinds)) {
        const box = e.getBoundingClientRect();
        const x = box.x + box.width / 2, y = box.y + box.height / 2;
        if (box.width < 5 || box.height < 5 || x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) continue;
        if (!e.checkVisibility({visibilityProperty: true})) continue;
        const top = document.elementFromPoint(x, y);
        if (!top || !(e.contains(top) || top.contains(e))) continue;  // covered by something else
        const label = e.labels && e.labels[0] && e.labels[0].innerText;
        const name = (e.getAttribute("aria-label") || label || e.title || e.placeholder || e.innerText || e.name || "")
            .trim().replace(/\\s+/g, " ").slice(0, 70);
        if (!name) continue;
        const state = [];
        const on = e.getAttribute("aria-checked") || e.getAttribute("aria-pressed") ||
            (["checkbox", "radio"].includes(e.type) ? String(e.checked) : null);
        if (on) state.push(on === "true" ? "ON" : "OFF");
        if (e.getAttribute("aria-selected") === "true") state.push("selected");
        if (e.hasAttribute("aria-expanded")) state.push(e.getAttribute("aria-expanded") === "true" ? "open" : "closed");
        if (e.disabled || e.getAttribute("aria-disabled") === "true") state.push("disabled");
        const fillable = e.matches("textarea, input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit])");
        if (e.type === "password") state.push("password box");
        else if (fillable) state.push(e.value ? `contains "${e.value.slice(0, 60)}"` : "empty");
        const kind = e.getAttribute("role") || {A: "link", INPUT: fillable ? "text box" : e.type, TEXTAREA: "text box"}[e.tagName]
            || e.tagName.toLowerCase();
        found.push({kind, name, state: state.join(", "), x: x / innerWidth * 1000, y: y / innerHeight * 1000});
        if (found.length >= 60) break;
    }
    return found;
}"""


# Finds an error message on the page, such as "Something went wrong". Only short text that
# starts like an error counts, so an article about errors doesn't.
PROBLEM_JS = """() => {
    const error = /^(sorry[,.]? |oops|uh[- ]oh|an (unknown |unexpected )?error|error\\b|something went wrong|playback error|(this|the) (video|page|site|content|item)( is|'s|’s| isn't| isn’t| can't| can’t).{0,20}(unavailable|available|reached|found|played)|(unable|failed) to |can(no|'|’)t (play|load|connect|reach)|connection (lost|failed)|no internet|try again later)/i;
    for (const e of document.querySelectorAll("body *")) {
        if (["SCRIPT", "STYLE", "NOSCRIPT"].includes(e.tagName)) continue;
        const own = [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim());
        if (!own) continue;
        const text = (e.innerText || "").trim().replace(/\\s+/g, " ");
        if (text.length > 200 || !error.test(text)) continue;
        const box = e.getBoundingClientRect();
        if (box.width < 5 || box.height < 5 || box.bottom < 0 || box.top > innerHeight) continue;
        if (e.checkVisibility({visibilityProperty: true, opacityProperty: true})) return text.slice(0, 150);
    }
    return "";
}"""


# The agent's own browser profile. It keeps logins, so it lives outside the project folder and Git.
# Edge and Chrome don't let programs control your everyday profile, so this one is separate.
PROFILES = Path.home() / ".voice-browser-agent"
BROWSERS = {"edge": "msedge", "chrome": "chrome"}


def chosen_browser() -> str:
    """BROWSER=edge (default) or BROWSER=chrome, set in .env."""
    name = os.getenv("BROWSER", "edge").strip().lower()
    if name not in BROWSERS:
        raise SystemExit("BROWSER in .env must be edge or chrome")
    return name


def profile_folder() -> Path:
    return PROFILES / chosen_browser()


def open_login_window(*addresses):
    """Open the agent's profile as an ordinary window, with no agent in it, so you can sign in."""
    program = BROWSERS[chosen_browser()] + ".exe"
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            path = winreg.QueryValue(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{program}")
            break
        except OSError:
            continue
    else:
        raise SystemExit(f"{chosen_browser()} isn't installed.")
    profile_folder().mkdir(parents=True, exist_ok=True)
    subprocess.Popen([path.strip('"'), f"--user-data-dir={profile_folder()}", "--no-first-run",
                      "--no-default-browser-check", "--disable-sync", *addresses])


def difference(png_a: bytes, png_b: bytes) -> float:
    """How much of the picture differs, from 0 to 1."""
    a, b = (Image.open(io.BytesIO(p)).convert("L").resize((160, 100)) for p in (png_a, png_b))
    counts = ImageChops.difference(a, b).histogram()
    return sum(counts[12:]) / sum(counts)


class Browser:
    def __init__(self, headless=False, start_url="https://duckduckgo.com", profile=None):
        """profile is a folder that keeps logins. Without one, everything is forgotten on closing."""
        self._headless, self._start_url, self._profile = headless, start_url, profile
        self._pw = sync_playwright().start()
        try:
            self._open()
        except Exception:
            self._pw.stop()
            raise

    def _open(self):
        # channel uses the Edge or Chrome already installed on Windows.
        launch = {"channel": BROWSERS[chosen_browser()], "headless": self._headless, "args": ["--start-maximized"]}
        # A visible page follows its window, so maximise and full screen really work.
        size = {"viewport": {"width": WIDTH, "height": HEIGHT}} if self._headless else {"no_viewport": True}
        if self._profile:
            try:
                self._context = self._pw.chromium.launch_persistent_context(str(self._profile), **launch, **size)
            except Exception as e:
                raise RuntimeError("Couldn't open the agent's browser. If its sign-in window or another copy of "
                                   f"the agent is still open, close it and try again. ({str(e).splitlines()[0]})") from None
            self._browser = self._context.browser
        else:
            self._browser = self._pw.chromium.launch(**launch)
            self._context = self._browser.new_context(**size)
        # Links that open a new tab become the page the agent sees.
        self._context.on("page", self._switch_to)
        if self._context.pages:  # a saved profile starts with a tab
            self._switch_to(self._context.pages[0])
        else:
            self._context.new_page()  # becomes self.page
        self.page.goto(self._start_url)

    def _switch_to(self, page):
        self.page, self._crashed = page, False
        page.on("close", self._tab_closed)
        page.on("crash", self._tab_crashed)

    def _tab_closed(self, page):
        others = [p for p in self._context.pages if p != page]
        if page == self.page and others:
            self.page = others[-1]

    def _tab_crashed(self, page):
        if page == self.page:
            self._crashed = True

    def ensure_open(self):
        """Carry on if the page crashed, or the user closed the tab or the whole window."""
        if self._crashed and self._browser.is_connected():
            print("  [the page crashed, so I'm reopening it]")
            crashed, address = self.page, self.page.url
            self._context.new_page()  # becomes self.page
            crashed.close()
            self.page.goto(address, wait_until="domcontentloaded")
            return
        if self._browser.is_connected() and not self.page.is_closed():
            return
        print("  [the browser tab was closed, so I'm opening a new one]")
        if self._browser.is_connected():
            self._shut()
        self._open()

    def _shut(self):
        self._context.close()  # first, so a saved profile is written properly
        self._browser.close()

    def close(self):
        self._shut()
        self._pw.stop()

    def screenshot(self) -> bytes:
        self.ensure_open()
        png = self.page.screenshot(type="png", scale="css")
        self._size = struct.unpack(">II", png[16:24])  # clicks are scaled to exactly this picture
        return png

    def observe(self) -> dict:
        """Everything the model may know: the picture, the controls, and if anything is moving."""
        first = self.screenshot()
        self.page.wait_for_timeout(400)
        png = self.screenshot()
        try:
            controls, problem = self.page.evaluate(CONTROLS_JS), self.page.evaluate(PROBLEM_JS)
        except Exception:  # the page is changing; the picture still works
            controls, problem = [], ""
        for number, control in enumerate(controls, 1):
            control.update(number=number, x=round(control["x"]), y=round(control["y"]))
        return {"png": png, "controls": controls, "moving": difference(first, png) > 0.004,
                "problem": problem}

    def what_is_at(self, args) -> str:
        """Name whatever is under a click, to compare with what the model meant to hit."""
        if "x" not in args or "y" not in args:
            return ""
        try:
            return self.page.evaluate("""([x, y]) => {
                const at = document.elementFromPoint(x, y);
                if (!at) return "nothing";
                const e = at.closest("button, a, input, textarea, select, [role=button]") || at;
                const name = e.getAttribute("aria-label") || e.title || e.placeholder || e.innerText || e.id || "";
                const on = e.getAttribute("aria-checked") || e.getAttribute("aria-pressed");
                return `${e.tagName.toLowerCase()}: ${name.trim().slice(0, 80) || "(no name)"}` +
                    (on ? (on === "true" ? " (ON)" : " (OFF)") : "");
            }""", list(self._point(args)))
        except Exception:
            return "unknown"

    # Only desktop.py needs these: the browser has its own window and its own mouse.
    def take_over(self):
        pass

    def hand_back(self):
        pass

    def needs_ok(self, name, args) -> str:
        return ""

    def location(self) -> str:
        return self.page.url

    def human_check(self) -> bool:
        """Is a CAPTCHA or similar visible? Those are for the user, not the agent."""
        for frame in self.page.frames:
            try:
                if frame != self.page.main_frame:
                    if not frame.frame_element().is_visible():
                        continue
                    if HUMAN_CHECK_FRAME.search(frame.url):
                        return True
                if HUMAN_CHECK_TEXT.search(frame.locator("body").inner_text(timeout=1000)):
                    return True
            except Exception:  # the frame went away while loading
                continue
        return False

    def glance(self) -> dict:
        """Just enough to do a simple command without a full look."""
        return {"title": self.page.title(), "in_browser": True, "x": 500, "y": 500, "blank_tab": True}

    def execute(self, name: str, args: dict, brief=False) -> dict:
        """Run one action. Errors are returned so Gemini can try another way."""
        try:
            if name == "open_app":
                return {"status": "ok", **open_app(args["name"])}
            self._run(name, args)
            self.page.wait_for_timeout(250 if brief else 700)  # let the page react
            return {"status": "ok"}
        except Exception as e:
            return {"error": str(e)[:500]}

    @staticmethod
    def _web_address(url):
        url = url if "://" in url else "https://" + url
        if urlparse(url).scheme not in ("http", "https"):
            raise ValueError("Only http and https addresses are allowed")
        return url

    def _point(self, args, prefix=""):
        # Gemini uses a 0-1000 grid whatever the screen size; scale to pixels.
        return (int(args[prefix + "x"] / 1000 * self._size[0]),
                int(args[prefix + "y"] / 1000 * self._size[1]))

    @contextmanager
    def _holding(self, keys):
        """Keep keys such as 'ctrl+shift' down for a while."""
        keys = [key(k) for k in keys.split("+")] if keys else []
        try:
            for k in keys:
                self.page.keyboard.down(k)
            yield
        finally:
            for k in reversed(keys):
                self.page.keyboard.up(k)

    def _run(self, name, a):
        mouse, keyboard = self.page.mouse, self.page.keyboard
        clicks = {"click": {}, "double_click": {"click_count": 2},
                  "triple_click": {"click_count": 3},
                  "middle_click": {"button": "middle"}, "right_click": {"button": "right"}}
        if name in clicks:
            mouse.click(*self._point(a), **clicks[name])
        elif name == "mouse_click":
            with self._holding(a.get("hold")):
                mouse.click(*self._point(a), button=a.get("button", "left"), click_count=a.get("clicks", 1),
                            delay=a.get("seconds", 0) * 1000)
        elif name == "drag":
            points = [self._point({"x": x, "y": y}) for x, y in a["path"]]
            with self._holding(a.get("hold")):
                mouse.move(*points[0])
                mouse.down(button=a.get("button", "left"))
                for point in points[1:]:
                    mouse.move(*point, steps=15)
                mouse.up(button=a.get("button", "left"))
        elif name == "hold_key":
            with self._holding(a["key"]):
                self.page.wait_for_timeout(a["seconds"] * 1000)
        elif name in ("move", "hover"):
            mouse.move(*self._point(a))
        elif name == "mouse_down":
            mouse.move(*self._point(a))
            mouse.down()
        elif name == "mouse_up":
            mouse.move(*self._point(a))
            mouse.up()
        elif name == "drag_and_drop":
            mouse.move(*self._point(a, "start_"))
            mouse.down()
            mouse.move(*self._point(a, "end_"), steps=15)
            mouse.up()
        elif name == "type":
            if a.get("replace"):
                keyboard.press("Control+A")
            keyboard.type(a["text"])
            if a.get("press_enter"):
                keyboard.press("Enter")
        elif name == "press_key":
            for _ in range(a.get("times", 1)):
                keyboard.press(key(a["key"]))
        elif name == "key_down":
            keyboard.down(key(a["key"]))
        elif name == "key_up":
            keyboard.up(key(a["key"]))
        elif name == "hotkey":
            keyboard.press("+".join(key(k) for k in a["keys"]))
        elif name == "scroll":
            mouse.move(*self._point(a))
            n = a["amount"] * 100 if "amount" in a else a.get("magnitude_in_pixels", 300)
            dx, dy = {"up": (0, -n), "down": (0, n), "left": (-n, 0), "right": (n, 0)}[a["direction"]]
            mouse.wheel(dx, dy)
        elif name == "navigate":
            self.page.goto(self._web_address(a["url"]), wait_until="domcontentloaded")
        elif name == "open_new_tab":
            url = self._web_address(a["url"])
            self.page = self._context.new_page()
            self.page.goto(url, wait_until="domcontentloaded")
        elif name == "go_back":
            self.page.go_back()
        elif name == "go_forward":
            self.page.go_forward()
        elif name == "wait":
            self.page.wait_for_timeout(min(a.get("seconds", 1), 30) * 1000)
        elif name != "take_screenshot":  # a screenshot is sent after every action anyway
            raise ValueError(f"Unknown action: {name}")
