"""Simple commands done at once, without asking a model: scroll, go back, volume, open a site or an app.

Only whole sentences that can mean one thing are done here. Anything else, or anything that doesn't
go as expected, returns None and goes to the model as usual.
"""
import re

import apps
from browser import difference

POLITE = re.compile(r"^((hey|hi|ok|okay|so|and|then|now|just|please|can you|could you|would you|will you)\b[\s,]*)+", re.I)
ENDING = re.compile(r"([\s,]+(please|for me|now|thanks|thank you))+$", re.I)
SCROLL = re.compile(r"scroll (?:(?:it|the page|this page) )?(up|down)(?: (a little|a little bit|a bit|slightly|a lot|more|again|further))?", re.I)
BACK = re.compile(r"go back(?: (?:to the (?:previous|last) page|one page|a page))?", re.I)
VOLUME = re.compile(r"(?:turn |put )?(?:the )?volume (up|down)(?: a (?:bit|little))?|(?:turn )(up|down) the volume(?: a (?:bit|little))?", re.I)
OPEN = re.compile(r"(?:open|launch|start)(?: up)? (.{2,40})", re.I)
SITES = {"youtube": ("YouTube", "https://www.youtube.com"), "gmail": ("Gmail", "https://mail.google.com"),
         "google": ("Google", "https://www.google.com"), "chess.com": ("chess.com", "https://www.chess.com"),
         "linkedin": ("LinkedIn", "https://www.linkedin.com"), "github": ("GitHub", "https://github.com"),
         "reddit": ("Reddit", "https://www.reddit.com"), "instagram": ("Instagram", "https://www.instagram.com"),
         "google maps": ("Google Maps", "https://www.google.com/maps")}
AMOUNT = {"a lot": 20, "a little": 2, "a little bit": 2, "a bit": 2, "slightly": 2}
# These need a choice, which is for the model.
CHOOSER = re.compile(r"who.s using|choose (a |your )?profile", re.I)


def installed_app(name: str) -> str | None:
    """An app only if its real name was said. A near miss may be misheard, which the model is better at."""
    try:
        found = apps.find(name, apps.installed())
    except Exception:  # none, several, or the list can't be read
        return None
    said = apps.ALSO_CALLED.get(apps.plain(name), apps.plain(name))
    return found if re.search(rf"\b{re.escape(said)}\b", apps.plain(found)) else None


def understand(task: str) -> tuple | None:
    """(action, details, what to tell the user), or None if it isn't a simple command."""
    said = ENDING.sub("", POLITE.sub("", task.strip()).strip(" .!?"))
    if m := SCROLL.fullmatch(said):
        way = m[1].lower()
        return "scroll", {"direction": way, "amount": AMOUNT.get((m[2] or "").lower(), 5)}, f"Scrolled {way}."
    if BACK.fullmatch(said):
        return "go_back", {}, "Went back."
    if m := VOLUME.fullmatch(said):
        way = (m[1] or m[2]).lower()
        return "press_key", {"key": f"volume{way}", "times": 5}, f"Turned the volume {way}."
    if m := OPEN.fullmatch(said):
        site = SITES.get(m[1].lower())
        if site:
            return "open_new_tab", {"url": site[1]}, f"Opening {site[0]}."
        app = installed_app(m[1])
        if app:
            return "open_app", {"name": app}, f"{app} is open."
    return None


def do_at_once(task: str, screen) -> str | None:
    """Do it and return what to say, or None to let the model handle it. May raise Stopped."""
    plan = understand(task)
    if not plan:
        return None
    name, args, answer = plan
    where = screen.glance()
    if name == "go_back" and not where["in_browser"]:
        return None
    if name == "scroll":
        args.update(x=where["x"], y=where["y"])
    if name == "open_new_tab" and where["blank_tab"]:
        name = "navigate"
    must_change = name in ("scroll", "go_back")
    before = screen.screenshot() if must_change else b""
    result = screen.execute(name, args, brief=True)
    if "error" in result:
        return None
    if must_change and difference(before, screen.screenshot()) <= 0.001:
        return None
    if name == "open_app":
        if CHOOSER.search(result.get("its_window", "")) or CHOOSER.search(screen.glance()["title"]):
            return None
        if result.get("its_window", "").startswith("none seen"):
            return f"Opening {args['name']}. It may take a moment."
    return answer
