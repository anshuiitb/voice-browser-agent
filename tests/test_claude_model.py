import json

import pytest

import claude_model
from local_model import schema_for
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

    def ask(self, content, wait=60):
        self.sent.append(content)
        reply = self.replies.pop(0)
        return reply if "result" in reply else {"result": json.dumps(reply), "usage": {"input_tokens": 5, "output_tokens": 2}}


@pytest.fixture(autouse=True)
def screenshot_size(monkeypatch):
    monkeypatch.setattr(claude_model, "picture_size", lambda _: (2000, 1000))


def claude(*replies, **options):
    replies, started = list(replies), []

    def start(model, prompt, effort="low"):
        started.append(Fake(replies))
        started[-1].effort = effort
        started[-1].prompt = prompt
        return started[-1]
    return ClaudeModel(start=start, **options), started


def test_steps_share_one_conversation_and_tasks_do_not():
    m, started = claude(CLICK, DONE, DONE, desktop=True)
    first = m.ask(input=START)
    assert first.steps[0].arguments["x"] == 30 and first.timing == {"read_tokens": 5, "write_tokens": 2}
    assert m.ask(input=result(), previous_interaction_id=first.id).steps[0].content[0].text == "ok"
    assert started[0].prompt.startswith(DESKTOP_PROMPT[:100])
    assert "0 to 1000" not in started[0].prompt and "2000 pixels wide and 1000 high" in started[0].sent[0][1]["text"]
    m.ask(input=START)
    assert started[0].closed and len(started[0].sent) == 2 and len(started[1].sent) == 1


def test_bad_answer_gets_one_more_chance_and_is_never_pressed():
    m, started = claude({**CLICK, "control": 99}, {"result": "```json\n" + json.dumps(CLICK) + "\n```"})
    assert m.ask(input=START).steps[0].arguments["x"] == 30
    assert '"control"' in started[0].sent[1][0]["text"]
    with pytest.raises(RuntimeError, match="couldn.t be used"):
        claude(*[{"result": "no"}] * 4)[0].ask(input=START)


@pytest.mark.parametrize("change", [
    {"control": 99}, {"control": True}, {"control": "1"}, {"sensitive": None}, {"intent": ""}, {"action": "run_code"},
    {"action": ["click"]}, {"action": "close_tab"}, {"action": "navigate", "url": "file:///C:/x"},
    {"action": "navigate"}, {"action": "click_at", "x": 5000, "y": 1}, {"action": "scroll", "direction": "sideways"},
    {"action": "drag"}, {"action": "drag", "path": [[1, 2]]}, {"action": "drag", "path": [99, [1, 2]]},
    {"action": "drag", "path": [[1, 2], [3, 4000]]}, {"action": "mouse_click", "at": 1, "clicks": 9},
    {"action": "mouse_click", "at": 1, "hold": "win"}, {"action": "hold_key", "key": "w", "seconds": 99},
    {"action": "press_key", "key": "a", "times": 1000}])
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


def act(**action):
    m, _ = claude({"now": "n", "finished": False, "intent": "x", "sensitive": False, **action})
    step = m.ask(input=START).steps[0]
    return step.name, step.arguments


def test_pixels_become_the_scale_the_mouse_uses():
    assert act(action="click_at", x=1000, y=500)[1]["x"] == 500  # half way across 2000 pixels
    name, args = act(action="drag", path=[1, [1000, 250.5]], hold="shift", seconds=1)
    assert name == "drag" and args["path"] == [[30, 790], [500, 250.5]]
    assert (args["x"], args["y"], args["hold"]) == (30, 790, "shift")  # where it starts, to check what is grabbed


def test_the_other_actions():
    name, args = act(action="mouse_click", at=2, button="right")
    assert (name, args["x"], args["button"]) == ("mouse_click", 500, "right") and "Place order" in args["control"]
    assert act(action="type", text="eggs", press_enter=False, keep=True)[1]["replace"] is False
    assert act(action="type", text="eggs", press_enter=False)[1]["replace"] is True
    assert act(action="scroll", direction="right", amount=2, at=[200, 100])[1]["x"] == 100
    assert act(action="press_key", key="down", times=4)[1]["times"] == 4


def test_remembers_recent_tasks_but_only_mentions_them_once(monkeypatch):
    m, started = claude({**DONE, "text": "Chrome is open"}, CLICK, DONE, CLICK, DONE)

    def asked(talk, step=0):
        return started[talk].sent[step][1]["text"]
    m.ask(input=[{**START[0], "text": "open chrome"}, *START[1:]])
    assert "Before this task" not in asked(0)
    first = m.ask(input=[{**START[0], "text": "now pause it"}, *START[1:]])
    assert '- "open chrome" -> Chrome is open' in asked(1) and "Task: now pause it" in asked(1)
    m.ask(input=result(), previous_interaction_id=first.id)
    assert "Before this task" not in asked(1, 1)
    m.ask(input=START)  # this one is never finished
    m.ask(input=START)
    assert '"pause the video" -> stopped before' in asked(3)


def test_forgets_after_a_while(monkeypatch):
    m, started = claude(DONE, DONE)
    m.ask(input=START)
    monkeypatch.setattr(claude_model, "FORGET_AFTER", -1)
    m.ask(input=START)
    assert "Before this task" not in started[1].sent[0][1]["text"]


@pytest.mark.parametrize("url, typed", [
    ("https://www.youtube.com/@veritasium", "https://www.youtube.com/@veritasium"),
    ("https://www.google.com/maps/search/coffee,+Delhi", "https://www.google.com/maps/search/coffee,+Delhi"),
    ("https://en.wikipedia.org/wiki/C++_(language)", "https://en.wikipedia.org/wiki/C++_(language)"),
    ("youtube.com/results?search_query=arijit singh", "https://youtube.com/results?search_query=arijit%20singh")])
def test_real_addresses_are_accepted(url, typed):
    assert act(action="navigate", url=url) == ("navigate", {"intent": "x", "url": typed})


@pytest.mark.parametrize("url", ["file:///C:/secret.txt", "javascript://alert(1)", "https://", ""])
def test_other_addresses_are_still_refused(url):
    good = {"intent": "x", "sensitive": False, "action": "navigate"}
    assert claude_model.problem_with(claude_model.tidy({**good, "url": url}), schema_for([]))


def test_long_answers_and_extra_words_are_fine():
    long = {**DONE, "text": "It shows a video. " * 60}
    assert claude_model.problem_with(claude_model.tidy(long), schema_for([])) == ""
    assert claude_model.first_object('Sure: {"a": "x\ny"} and then {"b": 2}') == {"a": "x\ny"}


TYPE = {"intent": "type it", "action": "type", "text": "cats", "press_enter": True, "sensitive": False}
END = {"action": "done", "text": "Searched."}


def several(*later, first=CLICK):
    m, started = claude({**first, "next": list(later)}, DONE)
    return m.ask(input=START), started


def test_several_actions_in_one_answer():
    reply, _ = several(TYPE, CLICK, END)
    assert [s.name for s in reply.steps] == ["click", "type", "click"] and reply.batch and reply.final == "Searched."
    assert "expects" in reply.steps[2].arguments and "expects" not in reply.steps[0].arguments


@pytest.mark.parametrize("later, kept", [
    ([{**TYPE, "sensitive": True}, END], 1), ([{**CLICK, "control": 99}, TYPE], 1), (["x", TYPE], 1), ([{"action": "wait"}], 1),
    ([TYPE, {"action": "run_code"}, END], 2), ([END, TYPE], 1), ([TYPE] * 30, 15), ("nonsense", 1)])
def test_later_actions_get_the_same_checks(later, kept):
    m, _ = claude({**CLICK, "next": later})
    reply = m.ask(input=START)
    assert len(reply.steps) == kept
    assert getattr(reply, "final", "") == ("Searched." if later == [END, TYPE] else "")


def test_remembers_what_was_done_without_it():
    m, started = claude(DONE)
    m.remember("open youtube", "Opening YouTube.")
    m.ask(input=START)
    assert '- "open youtube" -> Opening YouTube.' in started[0].sent[0][1]["text"]


def test_a_click_with_a_key_held_keeps_the_key():
    name, args = act(action="click", control=2, hold="ctrl")
    assert (name, args["hold"], args["x"]) == ("mouse_click", "ctrl", 500)
    assert act(action="type", text="eggs", keep=True)[1]["press_enter"] is False


def test_a_long_task_keeps_its_plan_in_a_fresh_conversation(monkeypatch):
    monkeypatch.setattr(claude_model, "FRESH_AFTER", 2)
    m, started = claude({**CLICK, "plan": "body done, head left"}, CLICK, CLICK)
    reply = m.ask(input=START)
    for _ in range(2):
        reply = m.ask(input=result(), previous_interaction_id=reply.id)
    assert started[0].closed and len(started[1].sent) == 1
    text = started[1].sent[0][1]["text"]
    assert "body done, head left" in text and "1. click" in text and "2. click" in text


def test_blender_scripts_only_if_you_ask_for_code():
    script = {"intent": "x", "action": "blender", "code": "import bpy"}
    m, started = claude(script, TYPE)
    assert m.ask(input=[{**START[0], "text": "make a robot"}, *START[1:]]).steps[0].name == "type"
    assert "by hand" in started[0].sent[1][0]["text"]
    m, _ = claude(script)
    assert m.ask(input=[{**START[0], "text": "make a robot with a python script"}, *START[1:]]).steps[0].name == "blender"


def test_a_long_task_is_checked_before_it_ends(monkeypatch):
    monkeypatch.setattr(claude_model, "REVIEW_AFTER", 1)
    m, started = claude(TYPE, DONE, TYPE, DONE)
    reply = m.ask(input=START)
    reply = m.ask(input=result(), previous_interaction_id=reply.id)
    assert reply.steps[0].name == "type" and "demanding user" in started[0].sent[2][0]["text"]  # it found more to do
    assert m.ask(input=result(), previous_interaction_id=reply.id).steps[0].type == "model_output"
    m, started = claude(DONE)
    m.ask(input=START)
    assert len(started[0].sent) == 1  # short tasks end at once


def test_a_big_job_gets_more_thought_and_must_have_a_plan():
    m, started = claude({"big_job": True}, TYPE, {**TYPE, "plan": ["head", "body"]}, DONE, TYPE, DONE, DONE, DONE)
    reply = m.ask(input=[{**START[0], "text": "make a robot"}, *START[1:]])
    assert reply.steps[0].name == "type" and [s.effort for s in started] == ["low", "medium"]
    assert "Task: make a robot" in started[1].sent[0][1]["text"] and "excellent result" in started[1].sent[0][1]["text"]
    assert "needs one" in started[1].sent[1][0]["text"]
    reply = m.ask(input=result(), previous_interaction_id=reply.id)
    assert "weakest" in started[1].sent[3][0]["text"] and reply.steps[0].name == "type"
    while reply.steps[0].type != "model_output":
        reply = m.ask(input=result(), previous_interaction_id=reply.id)
    m.ask(input=START) if started[-1].replies else None
    assert started[-1].effort == "low"  # the next task is quick again
