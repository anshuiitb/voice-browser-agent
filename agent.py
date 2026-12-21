"""The 'brain loop', as a LangGraph graph:

    START -> think -> act and check -> think -> ... -> END

think: send the model the task or the latest results, get back actions or an answer
act:   run those actions, look again, and report what really changed
"""
import base64
import json
import re
from typing import Any, TypedDict

from browser import difference
from timing import span
from langgraph.graph import END, START, StateGraph

MAX_STEPS = 30
# "Are you human?" checks are for you, not the agent.
HUMAN_CHECK = re.compile(r"captcha|not a robot|are (you )?human|google\.[a-z.]+/sorry/", re.I)
HUMAN_CHECK_MESSAGE = ("This page wants to check you're human, so I stopped. "
                       "Complete it in the browser yourself, then ask me again.")
TOOLS = [
    {"type": "computer_use", "environment": "browser", "enable_prompt_injection_detection": True},
    # Our own extra action: Gemini's built-in browser actions can't open a tab.
    {"type": "function", "name": "open_new_tab",
     "description": "Open a new browser tab at a web address and switch to it.",
     "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
]


class State(TypedDict, total=False):
    message: list[dict]          # what we send to Gemini next
    view: dict                   # what the model is looking at: picture, controls, movement
    interaction_id: str | None   # Gemini keeps the history; this points to it
    calls: list[Any]             # actions Gemini asked for
    answer: str
    steps: int


def image(png: bytes) -> dict:
    return {"type": "image", "data": base64.b64encode(png).decode(), "mime_type": "image/png"}


def about(view: dict) -> dict:
    return {"controls": view["controls"], "something_is_moving": view["moving"]}


def build_agent(brain, screen, confirm, recorder=None):
    """confirm(explanation) -> bool is asked before actions flagged as sensitive.
    brain is Gemini or LocalModel: anything with a matching ask()."""

    def note(state, *step):
        if recorder:
            recorder.step(state["view"], *step)

    def think(state: State) -> State:
        extra = {}
        if state.get("interaction_id"):
            extra["previous_interaction_id"] = state["interaction_id"]
        with span("think") as numbers:
            reply = brain.ask(input=state["message"], tools=TOOLS, **extra)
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
        }

    def act(state: State) -> State:
        results, view = [], state["view"]
        for call in state["calls"]:
            args = dict(call.arguments or {})
            print(f"  -> {call.name}: {args.get('intent') or args.get('url', '')}")
            with span("human_check"):
                blocked = screen.human_check()
            if blocked or HUMAN_CHECK.search(f"{args.get('intent', '')} {screen.location()}"):
                note(state, call.name, args, "", {"error": "stopped at a human check"})
                return {"calls": [], "answer": HUMAN_CHECK_MESSAGE}
            outcome = {}
            safety = args.get("safety_decision")
            if safety:
                question = safety.get("explanation", call.name)
                with span("waiting_for_you"):
                    allowed = confirm(question)
                if not allowed:
                    note(state, call.name, args, "", {"error": f"you said no to: {question}"})
                    return {"calls": [], "answer": "Stopped: you declined that action."}
                outcome["safety_acknowledgement"] = True
            hit = screen.what_is_at(args)
            with span("do_action", action=call.name):
                outcome.update(screen.execute(call.name, args))
            after = screen.what_is_at(args)
            with span("look"):
                new_view = screen.observe()
            if hit:
                outcome["hit"] = hit
                if after != hit:
                    outcome["now_there"] = after
            outcome["screen_changed"] = difference(view["png"], new_view["png"]) > 0.001
            note({"view": view}, call.name, args, hit, outcome)
            view = new_view
            results.append({
                "type": "function_result", "name": call.name, "call_id": call.id,
                "result": [
                    {"type": "text", "text": json.dumps({"url": screen.location(), **outcome, **about(view)})},
                    image(view["png"]),
                ],
            })
        return {"message": results, "view": view}

    def after_think(state: State):
        if not state["calls"]:
            return END
        return "act" if state["steps"] < MAX_STEPS else "give_up"

    def give_up(state: State) -> State:
        return {"answer": f"Stopped after {MAX_STEPS} steps without finishing."}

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
        start = {"view": view, "message": [
            {"type": "text", "text": task}, image(view["png"]),
            {"type": "text", "text": json.dumps({"url": screen.location(), **about(view)})}]}
        end = agent.invoke(start, {"recursion_limit": MAX_STEPS * 2 + 5})
        numbers["steps"] = end["steps"]
        return end["answer"]
