import pytest

from approvals import why_ask


@pytest.mark.parametrize("hit, task, asks", [
    ("button: Sign in", "check my email", False), ("button: Subscribe", "play a song", False),
    ("button: Accept", "open the news", False), ("button: Leave", "play chess", False),
    ("button: Send", "send hi to mom", False), ("button: Send", "tell mom I'm late", False),
    ("button: Send", "email mom that I'm late", False), ("button: Reply", "open Gmail and reply yes", False),
    ("button: Send", "read my newest email", True), ("button: Send", "tell me what the last message says", True), ("button: Post", "open twitter", True),
    ("button: Delete", "delete the old photo", False), ("button: Delete", "open the old photo", True),
    ("button: Don't save", "close notepad", True), ("button: Install", "find a pdf reader", True),
    ("button: Place your order", "place the order", True), ("button: Buy now", "buy the laptop stand", True),  # always
    ("link: How to buy a house in ten steps", "read the news", False), ("a: Pay", "open my bill", True),
    ("list item: Blog posts", "read the blog", False), ("button: Undelete", "open bin", False)])
def test_asks_only_about_what_cannot_be_undone(hit, task, asks):
    assert bool(why_ask("click", {"intent": "Click it"}, hit, task)) is asks


def test_uses_the_models_words_when_a_button_has_no_name():
    assert why_ask("click", {"intent": "Press the Delete icon"}, "area: (no name)", "open the photo")
    assert not why_ask("type", {"intent": "Type delete"}, "", "x")


@pytest.mark.parametrize("onto, task, asks", [
    ("list item: Recycle Bin", "tidy my desktop", True), ("list item: Recycle Bin", "delete the old photo", False),
    ("list item: Holiday", "put the photo in Holiday", False), ("button: Cabinet", "x", False)])
def test_dragging_into_the_bin_asks(onto, task, asks):
    assert bool(why_ask("drag", {"path": [], "onto": onto}, "list item: photo.jpg", task)) is asks


def test_opening_a_right_click_menu_does_not_ask():
    assert not why_ask("mouse_click", {"button": "right"}, "button: Delete", "x")
    assert why_ask("mouse_click", {"clicks": 2}, "button: Delete", "x")


def test_an_empty_area_is_not_emptying_something():
    click = {"intent": "Close the welcome screen by clicking an empty area of the view"}
    assert not why_ask("click", click, "area: Blender", "make a robot")
    assert why_ask("click", {}, "button: Empty Recycle Bin", "tidy up") and not why_ask("click", {}, "button: Empty Recycle Bin", "empty the bin")
