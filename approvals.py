"""Decides when to stop and ask you. Only for things that can't be undone, and only if you didn't say to do it.

Paying is the exception: it always asks. Closing windows and running commands are in desktop.py.
"""
import re

MONEY = re.compile(r"\b(buy|purchase|pay|place (the |an |your )?order|(send|transfer) money)\b", re.I)
BIN = re.compile(r"\b(recycle bin|trash|bin)\b", re.I)
# What the button says, and the words in your task that mean you asked for it.
SERIOUS = [(re.compile(rf"\b({button})\b", re.I), re.compile(rf"\b({said})", re.I)) for button, said in [
    ("send|post|publish|reply|comment",
     # "email mom" asks to send something, but "read my newest email" doesn't.
     r"send\b|publish|respond|write|share\b|submit|say\b|tell (?!me\b|us\b)|"
     r"(^|(and|then|please|you|to|just|also) )(e-?mail|mail|text|message|post|reply|comment)\b"),
    ("delete|remove|erase|empty (?=(the |your |my )?(recycle|trash|bin|basket|cart|folder))|don.?t save|discard|overwrite",
     r"delet|remov|eras|empty|clear|clean|get rid|discard|overwrit|don.?t save|without saving"),
    ("install|uninstall", r"install|uninstall|set ?up|get rid|remov"),
    ("deactivate|shut ?down|restart|format", r"deactivat|shut|turn off|restart|reboot|format"),
]]


def why_ask(name: str, args: dict, hit: str, task: str) -> str:
    """Why you should be asked before this click. Empty if there's no need."""
    if name == "drag" and BIN.search(args.get("onto", "")) and not SERIOUS[1][1].search(task):
        return f"Drag {hit.partition(': ')[2] or 'this'!r} to {args['onto'].partition(': ')[2]!r}"
    if "click" not in name or args.get("button", "left") != "left":  # a right-click only opens a menu
        return ""
    kind, _, label = hit.partition(": ")
    if not label or label == "(no name)" or kind == "area":
        label = str(args.get("intent", ""))  # the control has no name, so go by what the model says it is
    elif kind in ("a", "link") and len(label.split()) > 4:
        return ""  # a headline, such as "How to buy a house"
    if MONEY.search(label) or any(button.search(label) and not said.search(task) for button, said in SERIOUS):
        return f"Press {label!r}"
    return ""
