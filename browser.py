"""The 'hands': turns Gemini's actions into real browser input.

To go desktop-wide later, write a class with the same three methods
(screenshot, location, execute) using PyAutoGUI. agent.py's graph stays as is.
"""
import re
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

WIDTH, HEIGHT = 1440, 900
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
    r"(verify|confirm|prove|checking)( that| if)? you( are|'re) (a )?human|verifying you are human", re.I)
HUMAN_CHECK_FRAME = re.compile(r"recaptcha/(api2|enterprise)/bframe|hcaptcha\.com|challenges\.cloudflare\.com")


def key(name: str) -> str:
    return KEYS.get(name.lower().replace("_", ""), name)


class Browser:
    def __init__(self, headless=False, start_url="https://duckduckgo.com"):
        self._pw = sync_playwright().start()
        try:
            # channel="msedge" uses the Edge already installed on Windows.
            self._browser = self._pw.chromium.launch(channel="msedge", headless=headless)
            context = self._browser.new_context(viewport={"width": WIDTH, "height": HEIGHT})
            # Links that open a new tab become the page the agent sees.
            context.on("page", self._switch_to)
            self.page = context.new_page()
            self.page.goto(start_url)
        except Exception:
            self._pw.stop()
            raise

    def _switch_to(self, page):
        self.page = page
        page.on("close", self._tab_closed)

    def _tab_closed(self, page):
        others = [p for p in page.context.pages if p != page]
        if page == self.page and others:
            self.page = others[-1]

    def close(self):
        self._browser.close()
        self._pw.stop()

    def screenshot(self) -> bytes:
        return self.page.screenshot(type="png")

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

    def execute(self, name: str, args: dict) -> dict:
        """Run one action. Errors are returned so Gemini can try another way."""
        try:
            self._run(name, args)
            self.page.wait_for_timeout(700)  # let the page react
            return {"status": "ok"}
        except Exception as e:
            return {"error": str(e)[:500]}

    @staticmethod
    def _web_address(url):
        url = url if "://" in url else "https://" + url
        if urlparse(url).scheme not in ("http", "https"):
            raise ValueError("Only http and https addresses are allowed")
        return url

    @staticmethod
    def _point(args, prefix=""):
        # Gemini uses a 0-1000 grid whatever the screen size; scale to pixels.
        return (int(args[prefix + "x"] / 1000 * WIDTH),
                int(args[prefix + "y"] / 1000 * HEIGHT))

    def _run(self, name, a):
        mouse, keyboard = self.page.mouse, self.page.keyboard
        clicks = {"click": {}, "double_click": {"click_count": 2},
                  "triple_click": {"click_count": 3},
                  "middle_click": {"button": "middle"}, "right_click": {"button": "right"}}
        if name in clicks:
            mouse.click(*self._point(a), **clicks[name])
        elif name == "move":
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
            keyboard.type(a["text"])
            if a.get("press_enter"):
                keyboard.press("Enter")
        elif name == "press_key":
            keyboard.press(key(a["key"]))
        elif name == "key_down":
            keyboard.down(key(a["key"]))
        elif name == "key_up":
            keyboard.up(key(a["key"]))
        elif name == "hotkey":
            keyboard.press("+".join(key(k) for k in a["keys"]))
        elif name == "scroll":
            mouse.move(*self._point(a))
            n = a.get("magnitude_in_pixels", 300)
            dx, dy = {"up": (0, -n), "down": (0, n), "left": (-n, 0), "right": (n, 0)}[a["direction"]]
            mouse.wheel(dx, dy)
        elif name == "navigate":
            self.page.goto(self._web_address(a["url"]), wait_until="domcontentloaded")
        elif name == "open_new_tab":
            url = self._web_address(a["url"])
            self.page = self.page.context.new_page()
            self.page.goto(url, wait_until="domcontentloaded")
        elif name == "go_back":
            self.page.go_back()
        elif name == "go_forward":
            self.page.go_forward()
        elif name == "wait":
            self.page.wait_for_timeout(min(a.get("seconds", 1), 30) * 1000)
        elif name != "take_screenshot":  # a screenshot is sent after every action anyway
            raise ValueError(f"Unknown action: {name}")
