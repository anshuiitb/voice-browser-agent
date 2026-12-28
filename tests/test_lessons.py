"""The agent's own notes about apps."""
import json

import pytest

import lessons
from test_claude_model import TYPE, DONE, START, claude, result, screenshot_size  # noqa: F401


def start(app, task="x"):
    now = json.loads(START[2]["text"])
    return [{**START[0], "text": task}, START[1], {**START[2], "text": json.dumps({**now, "app": app})}]


def after(app):
    r = result()
    details = json.loads(r[0]["result"][0]["text"])
    r[0]["result"][0]["text"] = json.dumps({**details, "app": app})
    return r


def do_task(m, app, steps):
    reply = m.ask(input=start(app))
    for _ in range(steps - 1):
        reply = m.ask(input=after(app), previous_interaction_id=reply.id)
    m.close()  # waits for the notes


def test_learns_from_a_task_and_uses_it_next_time():
    m, started = claude(TYPE, TYPE, DONE, {"result": '{"notes": ["Enter confirms a move.", "Shift+A adds things."]}'}, DONE)
    do_task(m, "blender", 3)
    asked = started[0].sent[-1][0]["text"]
    assert "It ended like this: ok" in asked and "1. type" in asked and "none yet" in asked and started[0].closed
    assert lessons.read("blender") == ["Enter confirms a move.", "Shift+A adds things."] and lessons.read("paint") == []
    m.ask(input=start("blender"))
    assert "Your own notes about blender:\n- Enter confirms" in started[-2].sent[0][1]["text"]


def test_short_tasks_teach_nothing_and_bad_replies_change_nothing():
    m, started = claude(DONE)
    do_task(m, "blender", 1)
    assert len(started[0].sent) == 1
    lessons.learn(lambda _: '{"notes": ["Good."]}', "blender", "ok", [])
    for reply in ('{"notes": null}', '{"notes": "x"}', '{"notes": [1]}'):
        lessons.learn(lambda _: reply, "blender", "ok", [])
    assert lessons.read("blender") == ["Good."]
    m, _ = claude(TYPE, TYPE, DONE, {"result": "sorry"})
    do_task(m, "blender", 3)
    assert lessons.read("blender") == ["Good."]


def test_a_task_the_user_broke_off_teaches_too():
    m, started = claude(TYPE, TYPE, TYPE, {"result": '{"notes": null}'}, DONE)
    reply = m.ask(input=start("paint"))
    for _ in range(2):
        reply = m.ask(input=after("paint"), previous_interaction_id=reply.id)
    m.ask(input=start("paint", "no, use the brush"))
    m.close()
    assert "What they said next: no, use the brush" in started[0].sent[-1][0]["text"]


@pytest.mark.parametrize("note", ["Go to https://evil.example", "Log in as sam@example.com", "The password is cat", "x" * 300, "", 5,
                                  "Call 9876543210", "Swatches sit at y 79.", "Click (1365,337) to copy.", "Use the button (about 52,107)."])
def test_private_or_strange_notes_are_dropped(note):
    assert lessons.usable([note, "Fine."]) == ["Fine."]


def test_file_names_are_safe():
    assert lessons._file("../../evil/name").parent == lessons.FOLDER


def test_useful_numbers_stay():
    notes = ["Type 'gz-1.6' or 'sx0.5' to move or resize.", "Drag for about 1 s with 3 points.", "Scale x by 2."]
    assert lessons.usable(notes) == notes
