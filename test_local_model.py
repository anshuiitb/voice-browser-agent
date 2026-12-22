import json
from types import SimpleNamespace as NS

import httpx
import pytest

import main
from gemini import Gemini
import local_model
from local_model import LocalModel, schema_for

CONTROLS = [{"number": 1, "kind": "button", "name": "Pause", "state": "", "x": 30, "y": 790},
            {"number": 2, "kind": "button", "name": "Place order", "state": "", "x": 500, "y": 600},
            {"number": 3, "kind": "switch", "name": "Dark mode", "state": "ON", "x": 800, "y": 200}]
SCREEN = {"url": "https://a.test", "controls": CONTROLS, "something_is_moving": True}
START = [{"type": "text", "text": "pause the video"}, {"type": "image", "data": "PNG1"},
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
    assert isinstance(main.choose_brain(desktop=True), LocalModel)
    monkeypatch.setenv("BRAIN", "gemini")
    with pytest.raises(SystemExit):
        main.choose_brain(desktop=False)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert isinstance(main.choose_brain(desktop=False), Gemini)
    with pytest.raises(SystemExit):  # it would see the whole screen
        main.choose_brain(desktop=True)


@pytest.mark.parametrize("record", [False, True])
def test_recording_is_off_unless_asked_for(monkeypatch, tmp_path, record):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BRAIN", "local")
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main, "Transcriber", lambda: NS(name="stub"))
    monkeypatch.setattr(main, "Browser", lambda **_: NS(close=lambda: None, screenshot=lambda: b"",
                                                      take_over=lambda: None, hand_back=lambda: None))
    monkeypatch.setattr(main, "run_task", lambda *_: "ok")
    typed = iter(["hello", "q"])
    monkeypatch.setattr("builtins.input", lambda *_: next(typed))
    main.main(record, browser=True) if record else main.main(browser=True)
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


def test_a_button_that_vanished_counts_as_worked():
    m, sent = model({"action": "click", "control": 1}, {"action": "click", "control": 1}, {"action": "done", "text": "ok"})
    m.ask(input=START)
    m.ask(input=result(hit="button: Skip ad", now_there="area: (no name)", screen_changed=True), previous_interaction_id="1")
    assert "Skip ad. It has gone from the screen now" in sent[1]["messages"][1]["content"]
    m.ask(input=result(hit="button: Pause", now_there="area: (no name)", screen_changed=True), previous_interaction_id="1")
    assert "Pause, which is now area" in sent[2]["messages"][1]["content"]  # Pause is still in the list


def test_window_buttons_are_only_offered_when_asked_for():
    close = {"number": 4, "kind": "button", "name": "Close", "state": "", "x": 985, "y": 20}
    popup = {**close, "number": 5, "name": "Close", "y": 400}
    now = {"type": "text", "text": json.dumps({**SCREEN, "controls": [*CONTROLS, close, popup]})}
    m, sent = model(*[{"action": "done", "text": "ok"}] * 2)
    m._prompt = local_model.DESKTOP_PROMPT
    m.ask(input=[*START[:2], now])
    m.ask(input=[{"type": "text", "text": "close this window"}, START[1], now])
    first, second = (s["messages"][1]["content"] for s in sent)
    assert "4. button" not in first and "5. button" in first and "4. button" in second


def test_does_not_press_something_other_than_it_said():
    wrong = {"action": "click", "control": 1, "intent": "Click the 'Dark mode' switch"}
    m, sent = model(wrong, {**wrong, "control": 3})
    args = m.ask(input=START).steps[0].arguments
    assert args["x"] == 800 and len(sent) == 2
    assert 'control 1 is "Pause", which is something else' in sent[1]["messages"][1]["content"]
    m, _ = model(wrong, wrong)
    assert m.ask(input=START).steps[0].name == "wait"


def test_last_result_is_spelled_out():
    m, sent = model({"action": "click", "control": 1}, {"action": "wait"}, {"action": "done", "text": "ok"})
    m.ask(input=START)
    m.ask(input=result(hit="button: Start camera", now_there="button: Stop camera", screen_changed=True), previous_interaction_id="1")
    assert "last action: it is ON or running now" in sent[1]["messages"][1]["content"]
    m.ask(input=result(screen_changed=True), previous_interaction_id="1")
    assert "Result of your last action" not in sent[2]["messages"][1]["content"]


def test_closing_a_tab_names_the_tab():
    tab = {"number": 4, "kind": "browser tab", "name": "Weather today", "state": "", "x": 200, "y": 20}
    now = {"type": "text", "text": json.dumps({**SCREEN, "controls": [*CONTROLS, tab]})}
    m, sent = model({"action": "close_tab", "control": 4, "intent": "Close the weather tab"}, {"action": "done", "text": "ok"})
    step = m.ask(input=[*START[:2], now]).steps[0]
    assert (step.name, step.arguments["tab"], step.arguments["x"]) == ("close_tab", "Weather today", 200)
    m.ask(input=result(closed_tab="Weather today", tabs_left=3), previous_interaction_id="1")
    assert "closed the tab 'Weather today'. 3 tabs are left" in sent[1]["messages"][1]["content"]
    names = [s["properties"]["action"]["enum"][0] for s in schema_for(CONTROLS)["anyOf"]]
    assert "close_tab" not in names


@pytest.mark.parametrize("intent, does", [("Close the weather tab", "close_tab"), ("Switch to the weather tab", "click")])
def test_clicking_a_tab_to_close_it_really_closes_it(intent, does):
    tab = {"number": 4, "kind": "browser tab", "name": "Weather today", "state": "", "x": 200, "y": 20}
    now = {"type": "text", "text": json.dumps({**SCREEN, "controls": [*CONTROLS, tab]})}
    m, _ = model({"action": "click", "control": 4, "intent": intent})
    assert m.ask(input=[*START[:2], now]).steps[0].name == does


CAMERA = {"number": 5, "kind": "button", "name": "Start camera", "state": "", "x": 400, "y": 900}


def task(text, *controls):
    return [{"type": "text", "text": text}, {"type": "image", "data": "PNG1"},
            {"type": "text", "text": json.dumps({**SCREEN, "controls": [*CONTROLS, *controls]})}]


@pytest.mark.parametrize("words, button, wrong", [
    ("Turn my camera off", "Start camera", "would turn it ON, but the user wants it OFF"),  # already off
    ("Play the video", "Pause", "would turn it OFF, but the user wants it ON"),  # already playing
])
def test_does_not_press_a_switch_that_undoes_the_task(words, button, wrong):
    number = 5 if button == "Start camera" else 1
    press = {"action": "click", "control": number}
    m, sent = model(press, {"action": "done", "text": "Already done"})
    assert m.ask(input=task(words, CAMERA)).steps[0].content[0].text == "Already done"
    assert wrong in sent[1]["messages"][1]["content"]
    m, _ = model(press, press)  # if it insists, nothing is pressed and the user is told why
    text = m.ask(input=task(words, CAMERA)).steps[0].content[0].text
    assert button in text and "already done" in text


@pytest.mark.parametrize("words, button", [("start a chess game against the computer", "Play"),
                                           ("I can't hear anything", "Unmute"), ("Continue where I left off", "Resume")])
def test_unrelated_looking_switch_gets_a_second_look_but_is_not_refused(words, button):
    extra = {"number": 9, "kind": "button", "name": button, "state": "", "x": 77, "y": 1}
    press = {"action": "click", "control": 9}
    m, sent = model(press, press)
    assert m.ask(input=task(words, extra)).steps[0].arguments["x"] == 77
    assert "really a step towards the task?" in sent[1]["messages"][1]["content"]
    m, _ = model(press, {"action": "done", "text": "I can't see an ad"})
    assert m.ask(input=task(words, extra)).steps[0].type == "model_output"


@pytest.mark.parametrize("words, intent, does", [
    ("Open Gmail in a new tab", "Open Gmail in a new tab", "open_new_tab"),
    ("Open another tab and open chess.com", "Go to chess.com in the new tab", "open_new_tab"),
    ("Open Gmail", "Open Gmail in a new tab", "navigate"), ("Open Gmail in a new tab", "Go to Gmail", "navigate")])
def test_new_tab_keeps_the_page_you_are_on(words, intent, does):
    m, _ = model({"action": "navigate", "url": "https://gmail.com", "intent": intent})
    assert m.ask(input=task(words)).steps[0].name == does


@pytest.mark.parametrize("words, number", [
    ("Turn my camera on", 5), ("Stop the video", 1), ("Pause the video", 1), ("Mute the video", 6),
    ("Turn the sound on", 7), ("Click on pause", 1), ("Turn on offline copy", 8),  # opening a section is fine
    ("Pause the video and turn on my camera", 5),
])
def test_switches_that_fit_the_task_are_pressed(words, number):
    extra = [CAMERA, {"number": 6, "kind": "button", "name": "Mute (m)", "state": "", "x": 1, "y": 1},
             {"number": 7, "kind": "button", "name": "Unmute", "state": "", "x": 1, "y": 1},
             {"number": 8, "kind": "button", "name": "Show advanced options", "state": "", "x": 1, "y": 1}]
    m, sent = model({"action": "click", "control": number})
    assert m.ask(input=task(words, *extra)).steps[0].name == "click" and len(sent) == 1


def test_never_pauses_for_a_task_that_is_not_about_playback():
    press = {"action": "click", "control": 1}
    m, _ = model(press, press)
    assert "I can't see anything here for that" in m.ask(input=task("Skip the ad")).steps[0].content[0].text
