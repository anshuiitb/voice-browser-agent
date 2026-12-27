import json

import pytest

import claude_model
import main
from claude_model import ClaudeModel, Conversation, problem_with
from local_model import DESKTOP_PROMPT, schema_for
from test_local_model import CONTROLS, START, result

DONE = {"now": "n", "finished": True, "intent": "x", "action": "done", "text": "ok", "sensitive": False}
CLICK = {"now": "n", "finished": False, "intent": "x", "action": "click", "control": 1, "sensitive": False}


class Fake:
    def __init__(self, replies):
        self.replies, self.sent, self.closed = replies, [], False

    def alive(self):
        return not self.closed

    def close(self):
        self.closed = True

    def ask(self, content):
        self.sent.append(content)
        reply = self.replies.pop(0)
        return reply if "result" in reply else {"result": json.dumps(reply), "usage": {"input_tokens": 5, "output_tokens": 2}}


def claude(*replies, **options):
    replies, started = list(replies), []

    def start(model, prompt):
        started.append(Fake(replies))
        started[-1].prompt = prompt
        return started[-1]
    return ClaudeModel(start=start, **options), started


def test_steps_share_one_conversation_and_tasks_do_not():
    m, started = claude(CLICK, DONE, DONE, desktop=True)
    first = m.ask(input=START)
    assert first.steps[0].arguments["x"] == 30 and first.timing == {"read_tokens": 5, "write_tokens": 2}
    assert m.ask(input=result(), previous_interaction_id=first.id).steps[0].content[0].text == "ok"
    assert len(started) == 1 and started[0].prompt.startswith(DESKTOP_PROMPT)
    m.ask(input=START)
    assert len(started) == 2 and started[0].closed and len(started[1].sent) == 1


def test_bad_answer_gets_one_more_chance_and_is_never_pressed():
    m, started = claude({**CLICK, "control": 99}, {"result": "```json\n" + json.dumps(CLICK) + "\n```"})
    assert m.ask(input=START).steps[0].arguments["x"] == 30
    assert '"control"' in started[0].sent[1][0]["text"]
    with pytest.raises(RuntimeError, match="unusable"):
        claude({"result": "I can't help"}, {"result": "no"})[0].ask(input=START)


@pytest.mark.parametrize("change", [
    {"control": 99}, {"control": True}, {"control": "1"}, {"sensitive": None}, {"intent": ""}, {"action": "run_code"},
    {"action": ["click"]}, {"action": "close_tab"}, {"action": "navigate", "url": "file:///C:/x"},
    {"action": "navigate"}, {"action": "click_at", "x": 5000, "y": 1}, {"action": "scroll", "direction": "left"}])
def test_wrong_shapes_are_refused(change):
    assert problem_with({**CLICK, **change}, schema_for(CONTROLS))


def test_right_shapes_are_allowed():
    for good in (CLICK, DONE, {**CLICK, "action": "navigate", "url": "https://a.test/?q=1"}, {**CLICK, "action": "wait"}):
        assert problem_with(good, schema_for(CONTROLS)) == ""


@pytest.mark.parametrize("said, shown", [("Not logged in · Please run /login", "sign in"),
                                         ("You've hit your limit · resets 3pm", "resets 3pm")])
def test_sign_in_and_limit_problems_are_explained(said, shown):
    with pytest.raises(RuntimeError, match=shown):
        claude({"is_error": True, "result": said})[0].ask(input=START)


def test_claude_gets_no_tools_and_uses_the_plan(monkeypatch):
    seen = {}

    class Closed:
        stdout = iter(["something broke\n"])
        stdin = type("In", (), {"write": lambda *_: None, "flush": lambda *_: None})()

    def popen(command, **options):
        seen.update(options, command=command)
        return Closed()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    monkeypatch.setattr(claude_model.shutil, "which", lambda _: "claude.exe")
    monkeypatch.setattr(claude_model.subprocess, "Popen", popen)
    talk = Conversation("sonnet", "prompt")
    command = seen["command"]
    assert command[command.index("--tools") + 1] == "" and "--strict-mcp-config" in command
    assert "--no-session-persistence" in command and "ANTHROPIC_API_KEY" not in seen["env"]
    with pytest.raises(RuntimeError, match="something broke"):
        talk.ask([])


def test_silence_does_not_hang(monkeypatch):
    talk = Conversation.__new__(Conversation)
    talk._lines, killed = claude_model.queue.Queue(), []
    talk._process = type("P", (), {"kill": lambda _: killed.append(1), "stdin": type(
        "In", (), {"write": lambda *_: None, "flush": lambda *_: None})()})()
    monkeypatch.setattr(claude_model, "TIMEOUT", 0.05)
    with pytest.raises(RuntimeError, match="didn't answer"):
        talk.ask([])
    assert killed


def test_claude_is_only_used_when_chosen(monkeypatch, capsys):
    monkeypatch.setattr(main, "ClaudeModel", lambda desktop: f"claude {desktop}")
    monkeypatch.delenv("BRAIN", raising=False)
    assert main.choose_brain(desktop=True) != "claude True"
    monkeypatch.setenv("BRAIN", "claude")
    assert main.choose_brain(desktop=True) == "claude True"
    assert "sent to Anthropic" in capsys.readouterr().out
