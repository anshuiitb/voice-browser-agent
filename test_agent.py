"""Real LangGraph loop and real Edge, with a scripted stand-in for Gemini."""
import contextlib
import json
from pathlib import Path
from types import SimpleNamespace as NS
from urllib.parse import quote

import pytest

import agent as agent_module
from agent import build_agent, run_task
from browser import Browser
from recorder import Recorder

# The input covers the centre of the page, grid point (500, 500).
PAGE = "data:text/html," + quote(
    "<body style='margin:0'><input id=box style='position:absolute;left:620px;top:400px;"
    "width:200px;height:100px' onkeydown=\"if(event.key=='Enter')document.title=this.value\">")


def call(name, **args):
    return NS(type="function_call", id="c-" + name, name=name, arguments=args)


def say(text):
    return NS(type="model_output", content=[NS(type="text", text=text)])


class FakeGemini:
    def __init__(self, *turns):
        self.turns, self.sent = list(turns), []

    def ask(self, **kw):
        self.sent.append(kw)
        steps = self.turns.pop(0) if len(self.turns) > 1 else self.turns[0]
        return NS(id=f"i{len(self.sent)}", steps=steps)


@pytest.fixture
def screen():
    b = Browser(headless=True, start_url=PAGE)
    yield b
    b.close()


def test_clicks_types_and_finishes(screen):
    g = FakeGemini([call("click", x=500, y=500), call("type", text="hello", press_enter=True)],
                   [say("Done")])
    assert run_task(build_agent(g, screen, lambda _: False), screen, "say hello") == "Done"
    assert screen.page.title() == "hello"
    assert "previous_interaction_id" not in g.sent[0]
    assert g.sent[1]["previous_interaction_id"] == "i1"
    assert [r["call_id"] for r in g.sent[1]["input"]] == ["c-click", "c-type"]


@pytest.mark.parametrize("allowed", [True, False])
def test_sensitive_action_needs_approval(screen, allowed):
    risky = call("click", x=500, y=500, safety_decision={"decision": "require_confirmation", "explanation": "Buy"})  # Gemini
    g = FakeGemini([risky], [say("Done")])
    answer = run_task(build_agent(g, screen, lambda _: allowed), screen, "buy")
    focused = screen.page.evaluate("document.activeElement.id")
    if allowed:
        assert answer == "Done" and focused == "box"
        assert json.loads(g.sent[1]["input"][0]["result"][0]["text"])["safety_acknowledgement"] is True
    else:
        assert "declined" in answer and focused != "box" and len(g.sent) == 1


def test_errors_go_back_to_gemini(screen):
    g = FakeGemini([call("navigate", url="file:///C:/Windows/win.ini")], [say("ok")])
    run_task(build_agent(g, screen, lambda _: True), screen, "x")
    assert "error" in json.loads(g.sent[1]["input"][0]["result"][0]["text"])


def test_stops_at_step_limit(screen, monkeypatch):
    monkeypatch.setattr(agent_module, "MAX_STEPS", 3)
    g = FakeGemini([call("take_screenshot")])
    assert "Stopped after 3" in run_task(build_agent(g, screen, lambda _: True), screen, "x")


def test_new_tab_opens_switches_and_recovers_when_closed(screen):
    screen.page.context.route("https://example.test/", lambda r: r.fulfill(body="hi", content_type="text/html"))
    first = screen.page
    g = FakeGemini([call("open_new_tab", url="example.test")], [say("Opened")])
    assert run_task(build_agent(g, screen, lambda _: False), screen, "x") == "Opened"
    assert screen.location() == "https://example.test/" and len(first.context.pages) == 2
    screen.page.close()
    assert screen.page == first


def test_never_attempts_human_checks(screen):
    g = FakeGemini([call("click", x=500, y=500, intent="Click the checkbox to verify I'm not a robot")])
    assert "yourself" in run_task(build_agent(g, screen, lambda _: True), screen, "x")
    assert len(g.sent) == 1 and screen.page.evaluate("document.activeElement.id") != "box"


def test_human_check_is_spotted_on_the_page_itself(screen):
    screen.page.set_content("<p>Select all squares containing a duck:</p><input id=box>")
    g = FakeGemini([call("click", x=20, y=60, intent="Click the first square")])
    assert "yourself" in run_task(build_agent(g, screen, lambda _: True), screen, "x")
    screen.page.set_content("<p>An article about ducks</p><p hidden>Select all squares</p>")
    assert not screen.human_check()


def test_clicks_land_where_the_model_aimed(screen):
    screen.page.set_content("<body style='margin:0;height:100vh'><script>window.got=[];"
                            "addEventListener('mousedown',e=>got=[e.clientX,e.clientY],true)</script>")
    screen.screenshot()
    for x, y in [(10, 10), (500, 500), (990, 15), (15, 990), (990, 990)]:
        screen.execute("click", {"x": x, "y": y})
        got = screen.page.evaluate("got")
        assert abs(got[0] - x * 1.44) <= 1 and abs(got[1] - y * 0.9) <= 1


def test_carries_on_after_the_tab_or_window_is_closed(screen):
    screen._start_url = PAGE
    screen.page.close()
    assert screen.screenshot() and not screen.page.is_closed()
    screen._browser.close()
    assert screen.screenshot() and screen._browser.is_connected()


def test_recording_shows_aim_and_what_was_hit(screen, tmp_path):
    recorder = Recorder("say <hello>", root=tmp_path)
    g = FakeGemini([call("click", x=500, y=500, intent="Click the box")], [say("Done")])
    recorder.finish(run_task(build_agent(g, screen, lambda _: False, recorder), screen, "x"), screen.screenshot())
    step = json.loads((recorder.folder / "steps.jsonl").read_text())
    assert step["landed_on"] == "input: box" and step["args"]["x"] == 500
    assert (recorder.folder / "01_aim.png").exists() and (recorder.folder / "final.png").exists()
    assert "say &lt;hello&gt;" in (recorder.folder / "report.html").read_text()


def test_reopens_a_crashed_page(screen):
    crashed = screen.page
    with crashed.expect_event("crash", timeout=10_000):
        with contextlib.suppress(Exception):  # the page dies before it can answer
            crashed.goto("chrome://crash", timeout=5000)
    assert screen._crashed
    assert screen.screenshot() and screen.page != crashed and not screen._crashed


def test_reads_names_states_and_movement(screen):
    screen.page.goto((Path(__file__).parent / "test_pages/settings.html").as_uri())
    view = screen.observe()
    states = {c["name"]: c["state"] for c in view["controls"]}
    assert states["Dark mode"] == "ON" and states["Email alerts"] == "OFF"
    assert states["Display name"] == 'contains "Guest"' and states["Show advanced options"] == "closed"
    assert "Offline copy" not in states and not view["moving"]
    screen.page.goto((Path(__file__).parent / "test_pages/player.html").as_uri())
    assert screen.observe()["moving"]


def test_result_says_what_changed(screen):
    screen.page.set_content("<button id=b style='position:fixed;inset:0;width:100%' onclick=\"b.innerText='Play'\">Pause</button>")
    g = FakeGemini([call("click", x=500, y=500)], [call("click", x=500, y=500)], [say("Done")])
    run_task(build_agent(g, screen, lambda _: True), screen, "x")
    first, second = (json.loads(g.sent[i]["input"][0]["result"][0]["text"]) for i in (1, 2))
    assert (first["hit"], first["now_there"], first["screen_changed"]) == ("button: Pause", "button: Play", True)
    assert "now_there" not in second


def test_declined_actions_are_recorded(screen, tmp_path):
    recorder = Recorder("x", root=tmp_path)
    risky = call("click", x=500, y=500, safety_decision={"explanation": "Buy it"})
    run_task(build_agent(FakeGemini([risky]), screen, lambda _: False, recorder), screen, "x")
    assert "you said no to: Buy it" in (recorder.folder / "steps.jsonl").read_text()


def open_page(screen, name):
    screen.page.goto((Path(__file__).parent / "test_pages" / name).as_uri())


def test_sees_errors_but_not_pages_about_errors(screen):
    open_page(screen, "broken.html")
    assert screen.observe()["problem"].startswith("Something went wrong")
    for page in ("help.html", "player.html", "settings.html"):
        open_page(screen, page)
        assert screen.observe()["problem"] == ""


def test_stops_when_going_in_circles(screen):
    open_page(screen, "broken.html")
    play = next(c for c in screen.observe()["controls"] if c["name"] == "Play")
    g = FakeGemini([call("click", x=play["x"], y=play["y"])])
    answer = run_task(build_agent(g, screen, lambda _: True), screen, "play")
    # The first click only highlights the button, so the screens match from the second one on.
    assert len(g.sent) <= 4 and "Something went wrong" in answer


def test_repeating_is_fine_while_it_works(screen):
    screen.page.set_content("<button style='position:fixed;inset:0;width:100%;font-size:90px' "
                            "onclick='this.innerText=+this.innerText+1'>0</button>")
    g = FakeGemini(*[[call("click", x=500, y=500)]] * 5, [say("Done")])
    assert run_task(build_agent(g, screen, lambda _: True), screen, "press it 5 times") == "Done"
    assert screen.page.inner_text("button") == "5"


def test_small_label_changes_count_as_changes(screen):
    screen.page.set_content("<button id=b style='font-size:5px' onclick=\"b.innerText='Stop'\">Start</button>")
    button = screen.observe()["controls"][0]
    g = FakeGemini([call("click", x=button["x"], y=button["y"])], [say("Done")])
    run_task(build_agent(g, screen, lambda _: True), screen, "x")
    result = json.loads(g.sent[1]["input"][0]["result"][0]["text"])
    assert result["now_there"] == "button: Stop" and result["screen_changed"]


class Listener:
    """Says each thing once, at the given call to hear()."""
    def __init__(self, **said):
        self.said, self.calls = {int(k[1:]): v for k, v in said.items()}, 0

    def __call__(self):
        self.calls += 1
        return self.said.get(self.calls, "")


def test_words_said_while_thinking_come_before_the_waiting_action(screen):
    g = FakeGemini([call("click", x=500, y=500)], [say("Done")])
    # hear() is called before thinking, then before the action
    run_task(build_agent(g, screen, lambda _: True, hear=Listener(_2="no, the other one")), screen, "x")
    assert screen.page.evaluate("document.activeElement.id") != "box"
    result, words = g.sent[1]["input"]
    assert "just said something new" in result["result"][0]["text"] and "no, the other one" in words["text"]


def test_local_and_claude_models_are_told_the_new_words(screen):
    from local_model import LocalModel
    brain, tasks = LocalModel(), []
    replies = [{"action": "wait", "intent": "x"}, {"action": "done", "intent": "x", "text": "ok"}]

    def chat(question, *_):
        tasks.append(question)
        return {"now": "", "sensitive": False, **replies.pop(0)}
    brain._chat = chat
    run_task(build_agent(brain, screen, lambda _: True, hear=Listener(_3="and mute it")), screen, "pause it")
    assert "Then the user said" not in tasks[0] and "Task: pause it\nThen the user said: and mute it" in tasks[1]


class Planner(FakeGemini):
    """Plans several actions from one look, like ClaudeModel."""
    def __init__(self, *turns, final=""):
        super().__init__(*turns)
        self.final, self.ended = final, []

    def ask(self, **kw):
        reply = super().ask(**kw)
        reply.batch, reply.final = len(reply.steps) > 1, self.final if len(self.sent) == 1 else ""
        return reply

    def finished(self, text):
        self.ended.append(text)


CLICK_THEN_TYPE = [call("click", x=500, y=500), call("type", text="hello", press_enter=True)]


def result(g, turn, i):
    return json.loads(g.sent[turn]["input"][i]["result"][0]["text"])


def test_a_plan_runs_with_one_look_and_can_end_the_task(screen, monkeypatch):
    looks, observe = [], screen.observe
    monkeypatch.setattr(screen, "observe", lambda: looks.append(1) or observe())
    g = Planner(CLICK_THEN_TYPE, final="Typed it")
    assert run_task(build_agent(g, screen, lambda _: False), screen, "x") == "Typed it"
    assert screen.page.title() == "hello" and len(g.sent) == 1 and len(looks) == 2 and g.ended == ["Typed it"]


def test_looks_again_instead_of_ending_if_nothing_changed(screen):
    g = Planner([call("press_key", key="shift"), call("press_key", key="shift")], [say("Checked")], final="Did it")
    assert run_task(build_agent(g, screen, lambda _: False), screen, "x") == "Checked"


def test_the_rest_of_a_plan_is_dropped_if_a_step_fails(screen):
    g = Planner([call("navigate", url="file:///C:/x"), *CLICK_THEN_TYPE], [say("ok")], final="Did it")
    assert run_task(build_agent(g, screen, lambda _: False), screen, "x") == "ok"
    assert screen.page.title() != "hello" and len(g.sent[1]["input"]) == 3 and "not done" in result(g, 1, 2)["error"]


def test_a_planned_click_must_still_be_on_the_same_thing(screen):
    g = Planner([call("press_key", key="shift"), call("click", x=500, y=500, expects="Delete account"), call("type", text="a", press_enter=True)],
                [say("ok")])
    run_task(build_agent(g, screen, lambda _: False), screen, "x")
    assert "changed" in result(g, 1, 1)["error"] and screen.page.evaluate("document.activeElement.id") != "box"


def test_each_planned_action_still_needs_approval(screen):
    g = Planner([call("press_key", key="shift"), call("click", x=500, y=500, intent="Pay now")], final="Paid")
    screen.page.evaluate("document.body.innerHTML = '<button style=\"position:absolute;left:620px;top:400px;width:200px;height:100px\">Pay now</button>'")
    asked = []
    assert "declined" in run_task(build_agent(g, screen, lambda q: asked.append(q) or False), screen, "x") and asked


def test_something_said_during_a_plan_stops_the_rest(screen):
    words = iter(["", "", "no, wait"])
    g = Planner(CLICK_THEN_TYPE, [say("ok")], final="Did it")
    assert run_task(build_agent(g, screen, lambda _: False, hear=lambda: next(words, "")), screen, "x") == "ok"
    assert screen.page.title() != "hello"


def test_shortcuts_can_be_written_the_usual_way():
    from browser import key
    assert key("ctrl+End") == "Control+End" and key("Escape") == "Escape" and key("+") == "+" and key("shift+a") == "Shift+a"


def test_clicks_in_different_places_are_not_repeats_in_apps_that_draw_themselves():
    from agent import situation
    blank = {"controls": [], "moving": True, "png": b"1"}
    listed = {**blank, "controls": [{"name": "Play", "state": ""}]}

    def same(view_a, a, view_b, b, hit):
        return situation(view_a, "w", "click", a, hit) == situation(view_b, "w", "click", b, hit)
    here, there = {"x": 100, "y": 200}, {"x": 700, "y": 600}
    assert not same(blank, here, blank, there, "area: Blender") and same(blank, here, blank, here, "area: Blender")
    assert not same(blank, here, {**blank, "png": b"2"}, here, "area: Blender")  # something changed, so it isn't stuck
    assert same(listed, here, {**listed, "png": b"2"}, there, "button: Play")  # still caught for real controls


def test_the_same_key_twice_in_a_plan_is_not_being_stuck(screen):
    g = Planner([call("press_key", key="shift")] * 5, [say("ok")])
    assert run_task(build_agent(g, screen, lambda _: False), screen, "x") == "ok"
    assert not any("error" in result(g, 1, i) for i in range(5))


def test_told_to_try_another_way_before_giving_up(screen):
    again = [call("click", x=20, y=20)]
    g = Planner(again)
    g.changes_course = 2
    assert "tried several ways" in run_task(build_agent(g, screen, lambda _: False), screen, "x")
    assert "different way" in result(g, 3, 0)["error"] and len(g.sent) == 5 and len(g.ended) == 1


def test_the_brain_knows_which_site_it_is_on():
    from agent import app_of
    assert app_of(None, 'https://www.youtube.com/watch in the window "x"') == "youtube.com"
    assert app_of(NS(program=lambda: "blender"), '"Untitled - Blender"') == "blender" and app_of(NS(), "file:///x") == ""
