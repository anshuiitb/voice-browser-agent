"""An optional 'brain': Claude, through the Claude Code app you're already signed in to.

Works like local_model.py, with the same prompt and checks. Only the model is different.
Your task and pictures of your screen are sent to Anthropic. Your voice is not.
Claude gets no tools here. It can only answer, and our own code does the clicking.
"""
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time

from local_model import ACTIONS, LocalModel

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


def problem_with(action, schema) -> str:
    """Ollama can't produce a wrong answer shape, but Claude can, so check it before anything is pressed."""
    if not isinstance(action, dict):
        return "it isn't a JSON object"
    shape = next((s["properties"] for s in schema["anyOf"]
                  if s["properties"]["action"]["enum"] == [action.get("action")]), None)
    if not shape:
        return f"{str(action.get('action'))[:40]!r} isn't an action you can use now"
    for name in ("intent", "sensitive", *ACTIONS[action["action"]]):
        rule, value = shape[name], action.get(name)
        kind = {"string": str, "integer": int, "boolean": bool}[rule["type"]]
        good = type(value) is kind and ("enum" not in rule or value in rule["enum"])
        if good and kind is str:
            good = rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", 250)
            good = good and re.search(rule.get("pattern", ""), value) is not None
        elif good and kind is int and "minimum" in rule:
            good = rule["minimum"] <= value <= rule["maximum"]
        if not good:
            return f'"{name}" is missing or not allowed'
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
        self._start = lambda: start(self.model, self._prompt + EXTRA)
        self._talk, self._used = self._start(), False  # started early, so the first answer is quick

    def _new_task(self):
        """A fresh conversation each time, so one task's screens aren't sent again with the next."""
        if self._used or not self._talk.alive():
            self._talk.close()
            self._talk, self._used = self._start(), False

    def close(self):
        self._talk.close()

    def _chat(self, question, picture, schema):
        kind = "image/jpeg" if picture.startswith("/9j/") else "image/png"
        content = [{"type": "image", "source": {"type": "base64", "media_type": kind, "data": picture}},
                   {"type": "text", "text": question}]
        self._used, self.timing = True, {"read_tokens": 0, "write_tokens": 0}
        for _ in range(2):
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
                action = json.loads(text[text.index("{"):text.rindex("}") + 1])
                wrong = problem_with(action, schema)
            except ValueError:
                wrong = "it isn't a JSON object"
            if not wrong:
                return action
            content = [{"type": "text", "text": f"That answer can't be used: {wrong}. Reply again with one JSON object."}]
        raise RuntimeError("Claude gave an unusable answer. Try rewording the task.")
