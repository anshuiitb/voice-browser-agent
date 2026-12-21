import json
from types import SimpleNamespace as NS

import httpx
import pytest

import main
from gemini import Gemini
from local_model import LocalModel, schema_for

CONTROLS = [{"number": 1, "kind": "button", "name": "Pause", "state": "", "x": 30, "y": 790},
            {"number": 2, "kind": "button", "name": "Place order", "state": "", "x": 500, "y": 600},
            {"number": 3, "kind": "switch", "name": "Dark mode", "state": "ON", "x": 800, "y": 200}]
SCREEN = {"url": "https://a.test", "controls": CONTROLS, "something_is_moving": True}
START = [{"type": "text", "text": "open youtube"}, {"type": "image", "data": "PNG1"},
         {"type": "text", "text": json.dumps(SCREEN)}]


def result(**text):
    return [{"result": [{"type": "text", "text": json.dumps({**SCREEN, **text})}, {"type": "image", "data": "PNG2"}]}]


def model(*replies):
    replies, sent = list(replies), []

    def post(url, json=None, timeout=None):
        sent.append(json)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return NS(status_code=reply)
        body = {"message": {"content": __import__("json").dumps({"now": "n", "intent": "x", "sensitive": False, **reply})}}
        return NS(status_code=200, raise_for_status=lambda: None, json=lambda: body)
    return LocalModel(post=post), sent


def test_steps_history_and_finish():
    m, sent = model({"action": "navigate", "url": "youtube.com"}, {"action": "done", "text": "Opened"})
    first = m.ask(input=START, tools=[])
    assert (first.steps[0].name, first.steps[0].arguments["url"]) == ("navigate", "youtube.com")
    last = m.ask(input=result(url="https://youtube.com", error="offline"), previous_interaction_id=first.id)
    assert last.steps[0].content[0].text == "Opened"
    user = sent[1]["messages"][1]
    assert user["images"] == ["PNG2"] and "FAILED: offline" in user["content"]


def test_model_can_only_pick_real_controls():
    shapes = {s["properties"]["action"]["enum"][0]: s["properties"] for s in schema_for(CONTROLS)["anyOf"]}
    assert shapes["click"]["control"]["enum"] == [1, 2, 3]
    assert "url" in shapes["navigate"] and list(shapes["click"])[:2] == ["now", "finished"]
    assert "click" not in [s["properties"]["action"]["enum"][0] for s in schema_for([])["anyOf"]]


def test_model_is_told_what_is_true_now():
    m, sent = model({"action": "click", "control": 1}, {"action": "done", "text": "ok"})
    args = m.ask(input=START).steps[0].arguments
    assert (args["x"], args["y"]) == (30, 790)
    question = sent[0]["messages"][1]["content"]
    assert '1. button "Pause" (it is PLAYING now)' in question and '"Dark mode" (ON)' in question
    assert "something is moving" in question
    m.ask(input=result(hit="button: Pause", now_there="button: Play", screen_changed=False), previous_interaction_id="1")
    history = sent[1]["messages"][1]["content"]
    assert "now button: Play (it is PAUSED" in history and "nothing visible changed" in history


def test_memory_is_cleared_between_tasks():
    m, sent = model(*[{"action": "done", "text": "ok"}] * 3)
    m.requests = 20
    m.ask(input=START)
    assert sent[0]["keep_alive"] == 0 and m.requests == 1
    m.ask(input=START)
    assert len(sent) == 3


@pytest.mark.parametrize("reply, asks", [
    ({"intent": "Click the search box"}, False),
    ({"intent": "Click Place order"}, True),
    ({"action": "click", "control": 2, "intent": "Continue"}, True),  # the button's real name counts
    ({"intent": "Click the button", "sensitive": True}, True),
])
def test_risky_actions_ask_first(reply, asks):
    m, _ = model({"action": "click_at", "x": 1, "y": 1, **reply})
    assert ("safety_decision" in m.ask(input=START).steps[0].arguments) is asks


@pytest.mark.parametrize("failure, message", [
    (httpx.ConnectError("no"), "Ollama isn't running"), (404, "ollama pull")])
def test_setup_problems_are_explained(failure, message):
    m, _ = model(failure)
    with pytest.raises(RuntimeError, match=message):
        m.ask(input=START)


def test_choosing_the_brain(monkeypatch):
    monkeypatch.delenv("BRAIN", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert isinstance(main.choose_brain(), LocalModel)
    monkeypatch.setenv("BRAIN", "gemini")
    with pytest.raises(SystemExit):
        main.choose_brain()
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert isinstance(main.choose_brain(), Gemini)


@pytest.mark.parametrize("record", [False, True])
def test_recording_is_off_unless_asked_for(monkeypatch, tmp_path, record):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BRAIN", "local")
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main, "Transcriber", lambda: NS(name="stub"))
    monkeypatch.setattr(main, "Browser", lambda **_: NS(close=lambda: None, screenshot=lambda: b""))
    monkeypatch.setattr(main, "run_task", lambda *_: "ok")
    typed = iter(["hello", "q"])
    monkeypatch.setattr("builtins.input", lambda *_: next(typed))
    main.main(record) if record else main.main()
    assert (tmp_path / "logs").exists() is record


def test_model_is_told_about_page_errors():
    m, sent = model(*[{"action": "done", "text": "ok"}] * 2)
    m.ask(input=START)
    assert "shows this error" not in sent[0]["messages"][1]["content"]
    m.ask(input=[*START[:2], {"type": "text", "text": json.dumps({**SCREEN, "page_problem": "Something went wrong"})}])
    assert 'shows this error: "Something went wrong"' in sent[1]["messages"][1]["content"]


def test_errors_do_not_lead_to_help_pages():
    m, sent = model(*[{"action": "wait"}] * 3, {"action": "done", "text": "ok"})
    link = {"number": 4, "kind": "link", "name": "Learn more", "state": "", "x": 1, "y": 1}
    broken = {**SCREEN, "controls": [*CONTROLS, link], "page_problem": "Something went wrong"}
    m.ask(input=[*START[:2], {"type": "text", "text": json.dumps(broken)}])
    for _ in range(2):
        m.ask(input=result(**broken), previous_interaction_id="1")
    questions = [s["messages"][1]["content"] for s in sent]
    assert not any("Learn more" in q for q in questions)
    assert "still there after" not in questions[1] and "still there after 2 actions" in questions[2]
    m.ask(input=[{"type": "text", "text": "open the help page"}, START[1], {"type": "text", "text": json.dumps(broken)}])
    question = sent[3]["messages"][1]["content"]
    assert "Learn more" in question and "still there after" not in question
