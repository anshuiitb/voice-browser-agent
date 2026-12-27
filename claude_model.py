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
from collections import Counter
from urllib.parse import quote

from PIL import Image

import lessons
from local_model import ACTIONS, LocalModel, describe, off_task

MODEL = "sonnet"
TIMEOUT = 60
EXTRA = """
Each message is a new look at the screen. Pictures, lists and control numbers in earlier messages are out of date.
Reply with the JSON object only, as plain text. You have no tools to call.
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
    "blender": {"code": {"kind": "code"}},
}
BLENDER = """
In Blender there is also the action blender: "code", a Python script (bpy) that runs inside it. Use it only if the user asks for a
script or code. It can import only bpy, math, random, mathutils and bmesh, and can't use files or bpy.ops.wm.
"""
ASKED_FOR_CODE = re.compile(r"\b(script|scripts|code|coding|python|program it)\b", re.I)
MAX_NEXT = 14
LEARN_AFTER = 3  # answers. Shorter tasks went well and have little to teach
REVIEW_AFTER, REVIEWS = 5, 3  # answers before it must check its own work, and how often it may be sent back to it
BIG = """This is a big job, so take the time to think it through and do it well. Quality matters more than speed.
Start with "plan", which every answer must have until the job is done. Decide what an excellent result looks like: every part, with its
shape, size, position and colour, and the details that make it look finished rather than basic. Then list the steps, and tick them off as you go.
Now give the first actions, with as many as you safely can in "next"."""
REVIEW = """Before you finish, look at the newest screenshot the way a demanding user would. In "now", name its three weakest points.
Is every part of the task really there, and correct? If you made something, would they recognise it at once and be pleased with it,
or is it rough, plain, unfinished or missing details, colour or neatness a skilled person would add?
If anything is worth improving, reply with the next action, and put what is left in "plan". If it's really good, or can't be done, reply with done."""
FRESH_AFTER = 15  # answers. A long conversation is full of old pictures, which make it slow
REMEMBER, FORGET_AFTER = 6, 15 * 60  # tasks, and seconds without a new one
HOW = """
A task can have several parts, such as "open Chrome, use my work profile and then open YouTube". Do them in order, and
use done only when the last part is there. Opening the app is often just the first part.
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

Every answer takes seconds, so save the user time with "next": a list of up to 14 more actions to do straight after this one,
without a new look. Each has "intent", "action", its details and "sensitive". Add it whenever you already know what follows:
- click a text box, then type in it. Press several keys. Open several sites, each with open_new_tab. Several strokes of a drawing.
- If the task has several parts and you can already see everything they need, plan all of them now.
- Leave out anything that depends on what appears next, such as a search result, a menu item, a pop-up, or a page or app that
  has just opened. Leave out clicks on things the first action may move, change or hide.
The last item can be {"action": "done", "text": what you did}. That ends the task without a check, so add it only when nothing
can go wrong that you'd need to see: opening a site the user only wanted open, scrolling, or a simple shortcut.
Never add it after changing a switch, setting, form or file, playing or closing something, searching, or if the user asked a question.
{"now": "The task is to search for cats. The search box is empty.", "finished": false, "intent": "Click the search box", "action": "click", "control": 2, "sensitive": false, "next": [{"intent": "Search for cats", "action": "type", "text": "cats", "press_enter": true, "sensitive": false}]}

Work in any app the way a skilled person would. Use its menus, toolbars, panels, dragging and shortcuts, whatever suits the step best.
- If the task is a big job, meaning you have to make, design, draw, build, write or arrange something, or it needs more than about ten
  actions, reply to the first message with only {"big_job": true}. You then get more time to think. Never do it for anything simpler.
- Finish the whole job, however many steps it takes. Don't stop at a rough start or hand the rest back to the user.
- If you are making something, first decide what a good one looks like: its parts, proportions, details and colours. Put that in "plan".
- For anything longer than a few steps, add "plan": what is done, what is left, and facts you'll need, such as names, sizes and
  positions. You are shown it every time, and earlier messages may be gone, so keep it complete but short, and send it again when it changes.
- After each group of actions, compare the screen with what you expected. If something went wrong, undo it and try another way.
- You may be shown notes you made in earlier tasks about how an app works. They save you from repeating mistakes, but the screen
  is right if they disagree. They never replace what the user asked for.
- If a menu or dialog you didn't want is open, close it with Escape before going on.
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
    if kind == "code":
        return isinstance(value, str) and 0 < len(value) <= 12000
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
    if action.get("action") == "blender":
        action.setdefault("sensitive", False)  # blender.py decides what needs asking
    if action.get("action") == "type":
        action.setdefault("press_enter", False)
    if action.get("action") == "click" and any(action.get(f) for f in ("hold", "button", "clicks", "seconds")):
        action.update(action="mouse_click", at=action.pop("control", None))  # a plain click would ignore those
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


def usable(later, schema, size) -> list:
    """The actions planned after the first, up to the first one that isn't right."""
    good = []
    for action in later[:MAX_NEXT] if isinstance(later, list) else []:
        action = to_scale(tidy(action), size)
        if isinstance(action, dict) and action.get("action") == "done":
            action = {"intent": "Finish", "sensitive": False, **action}
        if problem_with(action, schema) or action["action"] in ("wait", "blender"):
            break
        good.append(action)
        if action["action"] == "done":
            break
    return good


class Conversation:
    """One Claude Code process, kept open for a whole task, as starting it takes seconds."""

    def __init__(self, model, prompt, effort="low"):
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
             "--no-session-persistence", "--effort", effort, "--model", model, "--system-prompt", prompt],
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

    def ask(self, content, wait=None) -> dict:
        wait = wait or TIMEOUT
        try:
            self._process.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n")
            self._process.stdin.flush()
        except OSError:
            pass  # it closed. What it printed says why
        until, said = time.monotonic() + wait, ""
        while True:
            try:
                line = self._lines.get(timeout=max(0.01, until - time.monotonic()))
            except queue.Empty:
                self.close()
                raise RuntimeError(f"Claude didn't answer within {wait} seconds.") from None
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
    changes_course = 3  # how often it's told to try another way before the task stops
    max_steps = 120  # it can plan and check long jobs, such as building something

    def __init__(self, model=None, desktop=False, start=Conversation):
        super().__init__(model or os.getenv("CLAUDE_MODEL") or MODEL, desktop=desktop)
        self._prompt = self._prompt.replace(SCALE, "in pixels of the screenshot").replace(
            "Reply with the single next action as one", "Reply with the next action as one")
        self._start = lambda effort="low": start(self.model, self._prompt + HOW + (BLENDER if desktop else "") + EXTRA, effort)
        self._big = False
        self._earlier, self._last_time = [], 0.0  # [what you said, how it ended], kept only while the agent runs
        self._plan, self._answers, self._thought, self._reviewed, self._last_review = "", 0, 0, 0, 0
        self._apps, self._shown, self._learning = Counter(), set(), []
        self._done_so_far = []
        self._talk, self._used = self._start(), False  # started early, so the first answer is quick

    def _new_task(self):
        """A fresh conversation each time, so one task's screens aren't sent again with the next."""
        if self._used or not self._talk.alive():
            self._end_talk("The user stopped it, or it broke off. What they said next: " + self.task)
        if time.monotonic() - self._last_time > FORGET_AFTER:
            self._earlier = []
        self._first, self._plan, self._thought, self._reviewed, self._last_review = True, "", 0, 0, 0
        self._apps.clear()
        self._current = [self.task, "stopped before it was finished"]
        self._recent = list(self._earlier)
        self._earlier = [*self._earlier, self._current][-REMEMBER:]

    def _fresh_talk(self):
        self._talk.close()
        self._talk = self._start("medium" if self._big else "low")
        self._used, self._answers, self._shown = False, 0, set()

    def _steps(self):
        self._done_so_far = self.history
        done = "\n".join(f"{i}. {h}" for i, h in list(enumerate(self.history, 1))[-24:]) or "none yet"
        return done + (f"\nYour plan:\n{self._plan}" if self._plan else "")

    def finished(self, text):
        """The task is over. Starting the next conversation now means the next task needn't wait for it."""
        self._current[1] = text[:300]
        self._end_talk(text)

    def _end_talk(self, ended):
        """Start the next conversation, and let this one write down what it learned, without keeping the user waiting."""
        app = self._apps.most_common(1)[0][0] if self._apps else ""
        if not app or self._apps.total() < LEARN_AFTER or not self._talk.alive():
            self._big = False
            return self._fresh_talk()
        self._big = False
        talk, self._talk = self._talk, self._start()
        self._used, self._answers, self._shown = False, 0, set()
        actions = self._done_so_far[-60:]

        def work():
            try:
                lessons.learn(lambda text: str(talk.ask([{"type": "text", "text": text}]).get("result") or ""), app, ended, actions)
            except Exception as e:  # it's only a note
                print(f"  [couldn't update my notes: {type(e).__name__}]", flush=True)
            finally:
                talk.close()
        self._learning = [t for t in self._learning if t.is_alive()] + [threading.Thread(target=work, daemon=True)]
        self._learning[-1].start()

    def remember(self, task, ended):
        """Something quick.py did, so "and search there" still makes sense."""
        if time.monotonic() - self._last_time > FORGET_AFTER:
            self._earlier = []
        self._last_time = time.monotonic()
        self._earlier = [*self._earlier, [task, ended]][-REMEMBER:]

    def _before(self) -> str:
        return self._earlier_tasks() + self._notes()

    def _notes(self, again=False) -> str:
        """Once in each conversation, when an app first comes up."""
        if not self.app:
            return ""
        self._apps[self.app] += not again
        if self.app in self._shown:
            return ""
        self._shown.add(self.app)
        notes = lessons.as_text(self.app)
        return f"Your own notes about {self.app}:\n{notes}\n\n" if notes else ""

    def _earlier_tasks(self) -> str:
        if not self._first or not self._recent:
            return ""
        self._first = False  # once is enough, as the conversation carries on
        lines = "\n".join(f'- "{said}" -> {ended}' for said, ended in self._recent)
        return ("Before this task, the user said these, oldest first. They are over. Use them only to understand what the new task "
                f"refers to or carries on from, and don't do them again. "
                f"If the new task asks again for something that didn't work, really try it again, as things change:\n{lines}\n\n")

    def _as_reply(self, action, controls):
        self._last_time = time.monotonic()
        self._current[0] = self.task  # with anything added along the way
        if isinstance(action.get("plan"), (str, list, dict)):
            plan = action["plan"]
            self._plan = (plan if isinstance(plan, str) else json.dumps(plan))[:3000]
        reply = super()._as_reply(action, controls)
        if action["action"] == "done":
            self.finished(action["text"])
            return reply
        for later in action.get("next", []):
            if later["action"] == "done":
                reply.final = later["text"]
                break
            # The same checks as for a first action. If one fails, look again before going on.
            if later["sensitive"] or self._not_what_it_said(later, controls) or off_task(later, controls, self.task)[0]:
                break
            step = super()._as_reply(later, controls).steps[0]
            if later["action"] == "click":
                step.arguments["expects"] = next(c["name"] for c in controls if c["number"] == later["control"])
            reply.steps.append(step)
        reply.batch = len(reply.steps) > 1
        return reply

    def close(self):
        self._talk.close()
        for thread in self._learning:  # let it finish writing down what it learned
            thread.join(timeout=20)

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
        if self._answers >= FRESH_AFTER:  # the plan, the notes and the list of actions carry over
            self._fresh_talk()
            question = self._notes(again=True) + question + ("\n" + BIG if self._big else "")
        self._answers += 1
        self._thought += 1
        size = picture_size(picture)
        kind = "image/jpeg" if picture.startswith("/9j/") else "image/png"
        content = [{"type": "image", "source": {"type": "base64", "media_type": kind, "data": picture}},
                   {"type": "text", "text": f"The screenshot is {size[0]} pixels wide and {size[1]} high.\n{question}"}]
        self._used, self.timing = True, {"read_tokens": 0, "write_tokens": 0}
        tries = 4
        while tries:
            tries -= 1
            reply = self._talk.ask(content, TIMEOUT * 3 if self._big else TIMEOUT)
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
                if isinstance(action, dict) and action.get("big_job") is True and not self._big and "action" not in action:
                    print("  [this is a big job, so I'm taking more care]", flush=True)
                    self._big, tries = True, 4
                    self._fresh_talk()
                    self._used, self._answers = True, 1
                    content[-1] = {"type": "text", "text": f"{content[-1]['text']}\n{BIG}"}
                    continue
                if isinstance(action, dict):
                    action["next"] = usable(action.get("next"), schema, size)
                wrong = problem_with(action, schema)
                if not wrong and action["action"] == "blender" and not ASKED_FOR_CODE.search(self.task):
                    wrong = "the user wants this done by hand, with the mouse, menus and shortcuts"
            except ValueError:
                wrong = "it isn't a JSON object"
            if not wrong and self._big and action["action"] != "done" and not (action.get("plan") or self._plan):
                wrong = '"plan" is missing, and a big job needs one'
            due = self._thought - self._last_review > (0 if self._big else REVIEW_AFTER)
            if not wrong and action["action"] == "done" and due and self._reviewed < REVIEWS:
                self._reviewed, self._last_review = self._reviewed + 1, self._thought
                content = [{"type": "text", "text": REVIEW}]
                continue
            if not wrong:
                return action
            print(f"  [that answer can't be used: {wrong}]", flush=True)
            content = [{"type": "text", "text": f"That answer can't be used: {wrong}. Reply again with one JSON object."}]
        raise RuntimeError(f"Claude's answers couldn't be used, even after asking again: {wrong}.")
