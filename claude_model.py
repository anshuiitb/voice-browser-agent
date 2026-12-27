"""An optional 'brain': Claude, through the Claude Code app you're already signed in to.

Works like local_model.py, with the same prompt and checks. Only the model is different.
Your task and pictures of your screen are sent to Anthropic. Your voice is not.
Claude gets no tools here. It can only answer, and our own code does the clicking.
"""
import base64
import io
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import quote

from PIL import Image

from local_model import ACTIONS, LocalModel, describe

MODEL = "sonnet"
TIMEOUT = 60
EXTRA = """
Each message is a new look at the screen. Pictures, lists and control numbers in earlier messages are out of date.
Reply with the JSON object only.
The task was usually spoken, so a name or word in it may have been misheard as one that sounds similar. If it doesn't
make sense as written, work out from the sound and the screen what the user most likely said, and do that.
For example, "open crow" means open Chrome. If it already makes sense, don't change it.
"Then the user said" is something they added while you worked. It may add a step, correct you or replace the task.
The microphone stays on, so it can also hear the user talking to someone else. If the words are clearly not a request
for this computer, ignore them. If there is nothing else to do, use done with the text "I don't think that was for me.\""""


# The rest of the mouse and keyboard. Only Claude gets these, as more choices confuse a small model.
# Details marked "optional" can be left out.
PLACE = {"kind": "place"}  # a control's number, or [x, y]
HOLD = {"kind": "text", "pattern": r"^(ctrl|shift|alt)(\+(ctrl|shift|alt))*$", "optional": True}
MORE = {
    "mouse_click": {"at": PLACE, "button": {"kind": "text", "pattern": "^(left|right|middle)$", "optional": True},
                    "clicks": {"kind": "whole", "from": 1, "to": 3, "optional": True}, "hold": HOLD,
                    "seconds": {"kind": "number", "from": 0, "to": 10, "optional": True}},
    "drag": {"path": {"kind": "path"}, "button": {"kind": "text", "pattern": "^(left|right|middle)$", "optional": True},
             "hold": HOLD, "seconds": {"kind": "number", "from": 0, "to": 10, "optional": True}},
    "hold_key": {"key": {"kind": "text", "pattern": "^.{1,40}$"}, "seconds": {"kind": "number", "from": 0.05, "to": 10}},
    "press_key": {"times": {"kind": "whole", "from": 1, "to": 50, "optional": True}},
    "scroll": {"at": {**PLACE, "optional": True}, "amount": {"kind": "whole", "from": 1, "to": 30, "optional": True}},
    "type": {"keep": {"kind": "yes/no", "optional": True}},
}
REMEMBER, FORGET_AFTER = 6, 15 * 60  # tasks, and seconds without a new one
HOW = """
A task can have several parts, such as "open Chrome, use my work profile and then open YouTube". Do them in order, one
action at a time, and use done only when the last part is there. Opening the app is often just the first part.
If Chrome or Edge shows its list of profiles, click the one the user named, now or earlier, or the first one if they didn't.
If a browser is already open with another profile, use the profile button near the top right of its window to switch.
You also have the rest of the mouse and keyboard. A place is a control's number, or [x, y] in pixels of the screenshot.
mouse_click: "at" (place), and if needed "button" (left, right or middle), "clicks" (2 for a double-click, 3 to select a
  paragraph), "hold" (keys kept down, such as "ctrl" or "ctrl+shift"), "seconds" (to press and hold).
  Use it when an ordinary click isn't enough: a double-click opens files and desktop icons, a right-click opens a menu.
drag: "path", a list of 2 to 60 places. The button goes down at the first, moves through the others and is let go at the last.
  Use it to move files, sliders, windows and chess pieces, to resize, to select text or an area, and to draw.
  Optional: "button", "hold", "seconds" (how long the whole drag takes). Aim at the middle of the thing you drag.
  If it had no effect, check the screenshot for where the thing really is and aim again, or try a slower drag.
hold_key: "key", "seconds". For games and anything that needs a key kept down.
press_key can have "times" to press it repeatedly. Keys include arrows, tab, delete, insert, f1 to f12, volumeup, volumedown,
  mute and playpause. scroll can also go "left" and "right", with "amount" (1 to 30 notches, normally 5) and "at" (place).
type normally replaces what the box contains. Add "keep": true to type at the cursor and leave the rest alone, which you
  must do in documents, notes and code.
"""


# Told to use a 0 to 1000 scale, Claude often answers in pixels anyway and misses. So it gets pixels, and we convert.
SCALE = "from 0 to 1000 across and 0 to 1000 down"


def picture_size(picture) -> tuple[int, int]:
    return Image.open(io.BytesIO(base64.b64decode(picture))).size


def to_scale(action, size):
    """Pixels to the 0 to 1000 scale the rest of the program uses. Anything odd is left for problem_with()."""
    def change(value, length):
        return round(value * 1000 / length, 1) if type(value) in (int, float) else value

    def place(value):
        return [change(v, length) for v, length in zip(value, size)] if isinstance(value, list) and len(value) == 2 else value
    if isinstance(action, dict):
        action = {**action, **{f: place(action[f]) for f in ("at",) if f in action}}
        if isinstance(action.get("path"), list):
            action["path"] = [place(p) for p in action["path"]]
        for field, length in zip("xy", size):
            if type(action.get(field)) in (int, float):
                action[field] = round(change(action[field], length))
    return action


def is_place(value, numbers) -> bool:
    if type(value) is int:
        return value in numbers
    return isinstance(value, list) and len(value) == 2 and all(type(v) in (int, float) and 0 <= v <= 1000 for v in value)


def fits(rule, value, numbers) -> bool:
    kind = rule["kind"]
    if kind == "place":
        return is_place(value, numbers)
    if kind == "path":
        return isinstance(value, list) and 2 <= len(value) <= 60 and all(is_place(v, numbers) for v in value)
    if kind == "text":
        return isinstance(value, str) and re.search(rule["pattern"], value) is not None
    if kind == "yes/no":
        return type(value) is bool
    return type(value) in ((int,) if kind == "whole" else (int, float)) and rule["from"] <= value <= rule["to"]


# The limits in local_model.py keep a small model from rambling. Claude needs room for real answers and addresses.
LONGEST = {"text": 5000, "url": 2000}


def first_object(text):
    """The first JSON object in a reply, whatever is written around it."""
    return json.JSONDecoder(strict=False).raw_decode(text, text.index("{"))[0]


def tidy(action):
    """Put harmless slips right, so they don't cost another question."""
    if not isinstance(action, dict):
        return action
    action = dict(action)
    if isinstance(action.get("intent"), str):
        action["intent"] = action["intent"][:250]
    if isinstance(action.get("control"), str) and action["control"].strip().isdigit():
        action["control"] = int(action["control"])
    if isinstance(action.get("url"), str) and action["url"].strip():
        url = action["url"].strip()
        url = url if "://" in url else "https://" + url
        action["url"] = quote(url, safe="%/:?#[]@!$&'()*+,;=~-._")  # spaces and other alphabets
    return action


def problem_with(action, schema) -> str:
    """Ollama can't produce a wrong answer shape, but Claude can, so check it before anything is pressed."""
    if not isinstance(action, dict):
        return "it isn't a JSON object"
    name = str(action.get("action"))
    shapes = {s["properties"]["action"]["enum"][0]: s["properties"] for s in schema["anyOf"]}
    if name not in shapes and name not in MORE:
        return f"{name[:40]!r} isn't an action you can use now"
    shape = shapes.get(name) or shapes["wait"]  # every action has "intent" and "sensitive"
    if name == "scroll":
        shape = {**shape, "direction": {"type": "string", "enum": ["up", "down", "left", "right"]}}
    for field in ("intent", "sensitive", *ACTIONS.get(name, ())):
        rule, value = shape[field], action.get(field)
        kind = {"string": str, "integer": int, "boolean": bool}[rule["type"]]
        good = type(value) is kind and ("enum" not in rule or value in rule["enum"])
        if good and field in LONGEST:
            good = 0 < len(value) <= LONGEST[field] and (field != "url" or re.match(r"https?://[^/\s]", value) is not None)
        elif good and kind is str:
            good = rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", 250)
            good = good and re.search(rule.get("pattern", ""), value) is not None
        elif good and kind is int and "minimum" in rule:
            good = rule["minimum"] <= value <= rule["maximum"]
        if not good:
            return f'"{field}" is missing or not allowed'
    numbers = shapes.get("click", {}).get("control", {}).get("enum", [])
    for field, rule in MORE.get(name, {}).items():
        if action.get(field) is None and rule.get("optional"):
            continue
        if not fits(rule, action.get(field), numbers):
            return f'"{field}" is missing or not allowed'
    return ""


class Conversation:
    """One Claude Code process, kept open for a whole task, as starting it takes seconds."""

    def __init__(self, model, prompt):
        program = shutil.which("claude")
        if not program:
            raise RuntimeError("Install Claude Code first: https://claude.com/claude-code")
        folder = os.path.join(tempfile.gettempdir(), "voice-agent-claude")  # empty, so it reads no project files
        os.makedirs(folder, exist_ok=True)
        # With an API key it would charge that key instead of using the plan you're signed in to.
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        self._process = subprocess.Popen(
            [program, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
             "--tools", "", "--strict-mcp-config", "--safe-mode", "--disable-slash-commands",
             "--no-session-persistence", "--effort", "low", "--model", model, "--system-prompt", prompt],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", cwd=folder, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self._process.stdout:
            self._lines.put(line)
        self._lines.put(None)  # it closed

    def alive(self):
        return self._process.poll() is None

    def ask(self, content) -> dict:
        try:
            self._process.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n")
            self._process.stdin.flush()
        except OSError:
            pass  # it closed. What it printed says why
        until, said = time.monotonic() + TIMEOUT, ""
        while True:
            try:
                line = self._lines.get(timeout=max(0.01, until - time.monotonic()))
            except queue.Empty:
                self.close()
                raise RuntimeError(f"Claude didn't answer within {TIMEOUT} seconds.") from None
            if line is None:
                raise RuntimeError(f"Claude Code closed: {said or 'no reason given'}")
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                said = line.strip()[:200] or said
                continue
            if isinstance(event, dict) and event.get("type") == "result":
                return event

    def close(self):
        self._process.kill()


class ClaudeModel(LocalModel):
    where = "at Anthropic"

    def __init__(self, model=None, desktop=False, start=Conversation):
        super().__init__(model or os.getenv("CLAUDE_MODEL") or MODEL, desktop=desktop)
        self._prompt = self._prompt.replace(SCALE, "in pixels of the screenshot")
        self._start = lambda: start(self.model, self._prompt + HOW + EXTRA)
        self._earlier, self._last_time = [], 0.0  # [what you said, how it ended], kept only while the agent runs
        self._talk, self._used = self._start(), False  # started early, so the first answer is quick

    def _new_task(self):
        """A fresh conversation each time, so one task's screens aren't sent again with the next."""
        if self._used or not self._talk.alive():
            self._talk.close()
            self._talk, self._used = self._start(), False
        if time.monotonic() - self._last_time > FORGET_AFTER:
            self._earlier = []
        self._first = True
        self._current = [self.task, "stopped before it was finished"]
        self._recent = list(self._earlier)
        self._earlier = [*self._earlier, self._current][-REMEMBER:]

    def _before(self) -> str:
        if not self._first or not self._recent:
            return ""
        self._first = False  # once is enough, as the conversation carries on
        lines = "\n".join(f'- "{said}" -> {ended}' for said, ended in self._recent)
        return ("Before this task, the user said these, oldest first. They are over. Use them only to understand what the new task "
                f"refers to or carries on from, and don't do them again:\n{lines}\n\n")

    def _as_reply(self, action, controls):
        self._last_time = time.monotonic()
        self._current[0] = self.task  # with anything added along the way
        if action["action"] == "done":
            self._current[1] = action["text"][:300]
        return super()._as_reply(action, controls)

    def close(self):
        self._talk.close()

    def _more(self, name, action, controls) -> dict:
        found = {f: action[f] for f in MORE.get(name, ()) if action.get(f) is not None}
        at = {c["number"]: c for c in controls}

        def spot(place):
            return [at[place]["x"], at[place]["y"]] if isinstance(place, int) else place
        if "at" in found:
            place = found.pop("at")
            found["x"], found["y"] = spot(place)
            if isinstance(place, int):
                found["control"] = describe(at[place])
        if "path" in found:
            found["path"] = [spot(p) for p in found["path"]]
            found["x"], found["y"] = found["path"][0]
        if "keep" in found:
            found["replace"] = not found.pop("keep")
        return found

    def _chat(self, question, picture, schema):
        size = picture_size(picture)
        kind = "image/jpeg" if picture.startswith("/9j/") else "image/png"
        content = [{"type": "image", "source": {"type": "base64", "media_type": kind, "data": picture}},
                   {"type": "text", "text": f"The screenshot is {size[0]} pixels wide and {size[1]} high.\n{question}"}]
        self._used, self.timing = True, {"read_tokens": 0, "write_tokens": 0}
        for _ in range(3):
            reply = self._talk.ask(content)
            text = str(reply.get("result") or "")
            if reply.get("is_error"):
                if re.search(r"/login|not logged in|authenticat", text, re.I):
                    raise RuntimeError("Claude Code isn't signed in. Run claude in a terminal, sign in, then try again.")
                raise RuntimeError(f"Claude couldn't answer: {text[:200] or reply.get('subtype')}")
            usage = reply.get("usage") or {}
            self.timing["read_tokens"] += sum(usage.get(k) or 0 for k in (
                "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            self.timing["write_tokens"] += usage.get("output_tokens") or 0
            try:
                action = to_scale(tidy(first_object(text)), size)
                wrong = problem_with(action, schema)
            except ValueError:
                wrong = "it isn't a JSON object"
            if not wrong:
                return action
            print(f"  [that answer can't be used: {wrong}]", flush=True)
            content = [{"type": "text", "text": f"That answer can't be used: {wrong}. Reply again with one JSON object."}]
        raise RuntimeError(f"Claude's answers couldn't be used, even after asking again: {wrong}.")
