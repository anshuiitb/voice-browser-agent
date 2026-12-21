import json
from types import SimpleNamespace as NS

import httpx
import pytest

import main
from gemini import Gemini
from local_model import SCHEMA, LocalModel

START = [{"type": "text", "text": "open youtube"}, {"type": "image", "data": "PNG1"}]


def result(**text):
    return [{"result": [{"type": "text", "text": json.dumps(text)}, {"type": "image", "data": "PNG2"}]}]


def model(*replies):
    replies, sent = list(replies), []

    def post(url, json=None, timeout=None):
        sent.append(json)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return NS(status_code=reply)
        body = {"message": {"content": __import__("json").dumps({"intent": "x", "sensitive": False, **reply})}}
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


def test_every_action_must_be_complete():
    shapes = {s["properties"]["action"]["enum"][0]: s["required"] for s in SCHEMA["anyOf"]}
    assert "url" in shapes["open_new_tab"] and {"x", "y"} <= set(shapes["click"])


@pytest.mark.parametrize("reply, asks", [
    ({"intent": "Click the search box"}, False),
    ({"intent": "Click Place order"}, True),
    ({"intent": "Click the button", "sensitive": True}, True),
])
def test_risky_actions_ask_first(reply, asks):
    m, _ = model({"action": "click", "x": 1, "y": 1, **reply})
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
    monkeypatch.setattr(main, "Browser", lambda: NS(close=lambda: None))
    monkeypatch.setattr(main, "run_task", lambda *_: "ok")
    typed = iter(["hello", "q"])
    monkeypatch.setattr("builtins.input", lambda *_: next(typed))
    main.main(record) if record else main.main()
    assert (tmp_path / "logs").exists() is record
