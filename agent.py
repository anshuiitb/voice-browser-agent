"""The 'brain loop', as a LangGraph graph:

    START -> think -> act and check -> think -> ... -> END

think: send the model the task or the latest results, get back actions or an answer
act:   run those actions, look again, and report what really changed
"""
import base64
import hashlib
import json
import re
from typing import Any, TypedDict

from approvals import why_ask
from browser import difference
from timing import span
from langgraph.graph import END, START, StateGraph

MAX_STEPS = 30
MAX_WAITS = 4  # waiting longer than this for a screen that isn't changing is pointless
MAX_REPEATS = 2  # the same action in the same situation; a third time means it is stuck
# "Are you human?" checks are for you, not the agent.
HUMAN_CHECK = re.compile(r"captcha|not a robot|are (you )?human|google\.[a-z.]+/sorry/", re.I)
NEEDS_A_LOOK = re.compile(HUMAN_CHECK.pattern + r"|who.s using|choose (a |your )?profile", re.I)
HUMAN_CHECK_MESSAGE = ("This page wants to check you're human, so I stopped. "
                       "Complete it in the browser yourself, then ask me again.")
TOOLS = [
    {"type": "computer_use", "environment": "browser", "enable_prompt_injection_detection": True},
    # Our own extra action: Gemini's built-in browser actions can't open a tab.
    {"type": "function", "name": "open_new_tab",
     "description": "Open a new browser tab at a web address and switch to it.",
     "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
    {"type": "function", "name": "open_app",
     "description": "Open an app installed on this Windows computer, by name. It only opens it: "
                    "you can't see or control what is inside. For websites, use the browser instead.",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
]


class State(TypedDict, total=False):
    task: str                    # what the user asked for
    message: list[dict]          # what we send to Gemini next
    view: dict                   # what the model is looking at: picture, controls, movement
    interaction_id: str | None   # Gemini keeps the history; this points to it
    calls: list[Any]             # actions Gemini asked for
    answer: str
    steps: int
    batch: bool                  # the actions were planned from one look, so check before each one
    final: str                   # what to tell the user if they all go well
    added: str                   # what the user said while an action was waiting
    tried: dict                  # how often each action was tried in each situation
    stuck: int                   # how often it was told to try another way


def image(png: bytes) -> dict:
    return {"type": "image", "data": base64.b64encode(png).decode(), "mime_type": "image/png"}


def about(view: dict) -> dict:
    return {"controls": view["controls"], "something_is_moving": view["moving"],
            "page_problem": view["problem"]}


def app_of(screen, url: str) -> str:
    """The website or program being used, which is what the brain keeps notes about."""
    site = re.match(r"https?://(?:www\.)?([^/:?# ]+)", url)
    return site[1] if site else getattr(screen, "program", lambda: "")()


def situation(view: dict, url: str, name: str, args: dict, hit: str) -> tuple:
    """The same value again means the same action on a screen that looks the same."""
    controls = tuple((c["name"], c["state"]) for c in view["controls"])
    # Apps that draw their own window, such as Blender and games, list no controls and are one big "area" to Windows.
    # There the picture is the only sign of progress, and where you click matters.
    picture = "" if view["moving"] and controls else hashlib.sha256(view["png"]).hexdigest()
    skip = ("intent", "safety_decision", "control") + (("x", "y") if hit and not hit.startswith(("area", "unknown")) else ())
    return url, controls, picture, name, hit, json.dumps({k: v for k, v in args.items() if k not in skip})


def add_words(brain, message, task, added) -> list:
    """Tell the brain what the user said while it was working."""
    if hasattr(brain, "task"):  # LocalModel and ClaudeModel are told the task at every step
        brain.task = task
        return message if "result" in message[0] else [{**message[0], "text": task}, *message[1:]]
    return [*message, {"type": "text", "text": f"The user just said: {added}"}]


def build_agent(brain, screen, confirm, recorder=None, show=print, hear=lambda: ""):
    """confirm(explanation) -> bool is asked before the few things in approvals.py and needs_ok().
    brain is LocalModel, ClaudeModel or Gemini: anything with a matching ask().
    show(text) is told each action, just before it happens.
    hear() returns anything the user said since it was last called, and may raise to stop the task."""

    max_steps = getattr(brain, "max_steps", MAX_STEPS)

    def ended(answer):
        """Tell the brain, so it can learn from a task that went wrong too."""
        if hasattr(brain, "finished"):
            brain.finished(answer)
        return answer

    def note(state, *step):
        if recorder:
            recorder.step(state["view"], *step)

    def think(state: State) -> State:
        extra = {}
        if state.get("interaction_id"):
            extra["previous_interaction_id"] = state["interaction_id"]
        message, task, added = state["message"], state["task"], state.get("added", "") or hear()
        if added:
            task = f"{task}\nThen the user said: {added}"
            message = add_words(brain, message, task, added)
        with span("think") as numbers:
            reply = brain.ask(input=message, tools=TOOLS, **extra)
            numbers.update(getattr(reply, "timing", {}))
        text = " ".join(
            block.text
            for step in reply.steps if step.type == "model_output"
            for block in (step.content or []) if block.type == "text"
        )
        return {
            "interaction_id": reply.id,
            "calls": [s for s in reply.steps if s.type == "function_call"],
            "answer": text,
            "steps": state.get("steps", 0) + 1,
            "task": task, "added": "",
            "batch": getattr(reply, "batch", False), "final": getattr(reply, "final", ""),
        }

    def act(state: State) -> State:
        results, view, tried, added = [], state["view"], dict(state.get("tried", {})), ""
        stuck = state.get("stuck", 0)
        batch, off_plan, url = state.get("batch"), "", screen.location()

        def answer(call, outcome):
            results.append({
                "type": "function_result", "name": call.name, "call_id": call.id,
                "result": [
                    {"type": "text", "text": json.dumps({"url": url, "app": app_of(screen, url), **outcome, **about(view)})},
                    image(view["png"]),
                ],
            })
        for i, call in enumerate(state["calls"]):
            args, last = dict(call.arguments or {}), i == len(state["calls"]) - 1
            expected = args.pop("expects", "")
            if off_plan:
                answer(call, {"error": f"not done, as {off_plan}", "screen_changed": False})
                continue
            added = added or hear()  # they may have changed their mind while it was thinking
            if added:
                answer(call, {"error": "not done, as the user just said something new", "screen_changed": False})
                continue
            show(f"  -> {call.name}: {args.get('intent') or args.get('url') or args.get('name', '')}")
            with span("human_check"):
                blocked = screen.human_check()
            if blocked or HUMAN_CHECK.search(f"{args.get('intent', '')} {url}"):
                note(state, call.name, args, "", {"error": "stopped at a human check"})
                return {"calls": [], "answer": HUMAN_CHECK_MESSAGE}
            hit = screen.what_is_at(args)
            if expected and expected[:40] not in hit:  # the action before moved or changed things
                off_plan = "the screen changed after the action before it. Look again"
                view, url = screen.observe(), screen.location()
                answer(call, {"error": f"not done, as {off_plan}", "screen_changed": True})
                continue
            if call.name == "drag":
                args["onto"] = screen.what_is_at(dict(zip("xy", args["path"][-1])))
            # Several actions planned together count as one, as nobody has looked at the screen in between.
            now = situation(view, url, call.name, args, hit) + (tuple(
                json.dumps([c.name, c.arguments], default=str) for c in state["calls"][1:]) if batch else ())
            tried[now] = tried.get(now, 0) + (not batch or i == 0)
            limit = MAX_WAITS if call.name in ("wait", "take_screenshot") else MAX_REPEATS
            if tried[now] > limit:
                note({"view": view}, call.name, args, hit, {"error": "stopped: going in circles"})
                stuck += 1
                if stuck <= getattr(brain, "changes_course", 0):
                    off_plan = ("you already did exactly this on this same screen and it didn't help. "
                                "Work out why, then try a completely different way")
                    answer(call, {"error": f"not done, as {off_plan}", "screen_changed": False})
                    continue
                says = f' The page says: "{view["problem"]}"' if view["problem"] else ""
                return {"calls": [], "answer": ended(f"I tried several ways and couldn't get it to work, so I stopped.{says}" if stuck > 1 else
                                                     f"I kept trying the same thing and it isn't working, so I stopped.{says}")}
            outcome = {}
            safety = args.get("safety_decision")  # only Gemini sends this, and Google requires asking then
            why = (why_ask(call.name, args, hit, state["task"])
                   or screen.needs_ok(call.name, {**args, "task": state["task"]}))
            if why:
                safety = safety or {"explanation": why}
            if safety:
                question = safety.get("explanation", call.name)
                with span("waiting_for_you"):
                    allowed = confirm(question)
                if not allowed:
                    note(state, call.name, args, "", {"error": f"you said no to: {question}"})
                    return {"calls": [], "answer": "Stopped: you declined that action."}
                outcome["safety_acknowledgement"] = True
            with span("do_action", action=call.name):
                outcome.update(screen.execute(call.name, args, **({"brief": True} if batch and not last else {})))
            if batch and not last and "error" not in outcome:
                note({"view": view}, call.name, args, hit, outcome)
                answer(call, {**outcome, **({"hit": hit} if hit else {})})
                continue
            if batch and "error" in outcome:
                off_plan = "the action before it failed"
            after = screen.what_is_at(args)
            with span("look"):
                new_view = screen.observe()
            if hit:
                outcome["hit"] = hit
                if after != hit:
                    outcome["now_there"] = after
            # A new label can be too small to show in the picture, so compare the controls too.
            states = [[(c["name"], c["state"]) for c in v["controls"]] for v in (view, new_view)]
            outcome["screen_changed"] = ("now_there" in outcome or states[0] != states[1]
                                         or difference(view["png"], new_view["png"]) > 0.001)
            note({"view": view}, call.name, args, hit, outcome)
            view, url = new_view, screen.location()
            answer(call, outcome)
            if (state.get("final") and last and not off_plan and not added and outcome["screen_changed"]
                    and not view["problem"] and not NEEDS_A_LOOK.search(url) and not screen.human_check()):
                brain.finished(state["final"])
                return {"calls": [], "answer": state["final"], "view": view}
        return {"message": results, "view": view, "tried": tried, "added": added, "stuck": stuck}

    def after_think(state: State):
        if not state["calls"]:
            return END
        return "act" if state["steps"] < max_steps else "give_up"

    def give_up(state: State) -> State:
        return {"answer": ended(f"Stopped after {max_steps} steps without finishing.")}

    graph = StateGraph(State)
    graph.add_node("think", think)
    graph.add_node("act", act)
    graph.add_node("give_up", give_up)
    graph.add_edge(START, "think")
    graph.add_conditional_edges("think", after_think, ["act", "give_up", END])
    graph.add_conditional_edges("act", lambda s: "think" if s["calls"] else END, ["think", END])
    graph.add_edge("give_up", END)
    return graph.compile()


def run_task(agent, screen, task: str) -> str:
    with span("task") as numbers:
        with span("look"):
            view = screen.observe()
        url = screen.location()
        start = {"task": task, "view": view, "message": [
            {"type": "text", "text": task}, image(view["png"]),
            {"type": "text", "text": json.dumps({"url": url, "app": app_of(screen, url), **about(view)})}]}
        end = agent.invoke(start, {"recursion_limit": 1000})
        numbers["steps"] = end["steps"]
        return end["answer"]
