"""The 'brain loop', as a LangGraph graph:

    START -> think -> act -> think -> ... -> END

think: send the model the task or the latest results, get back actions or an answer
act:   run those actions, take a new screenshot
"""
import base64
import json
import re
from typing import Any, TypedDict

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
    seen: bytes                  # the screenshot the model is looking at
    interaction_id: str | None   # Gemini keeps the history; this points to it
    calls: list[Any]             # actions Gemini asked for
    answer: str
    steps: int


def image(png: bytes) -> dict:
    return {"type": "image", "data": base64.b64encode(png).decode(), "mime_type": "image/png"}


def build_agent(brain, screen, confirm, recorder=None):
    """confirm(explanation) -> bool is asked before actions flagged as sensitive.
    brain is Gemini or LocalModel: anything with a matching ask()."""

    def think(state: State) -> State:
        extra = {}
        if state.get("interaction_id"):
            extra["previous_interaction_id"] = state["interaction_id"]
        reply = brain.ask(input=state["message"], tools=TOOLS, **extra)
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
        results = []
        for call in state["calls"]:
            args = dict(call.arguments or {})
            print(f"  -> {call.name}: {args.get('intent') or args.get('url', '')}")
            if screen.human_check() or HUMAN_CHECK.search(f"{args.get('intent', '')} {screen.location()}"):
                return {"calls": [], "answer": HUMAN_CHECK_MESSAGE}
            outcome = {}
            safety = args.get("safety_decision")
            if safety:
                if not confirm(safety.get("explanation", call.name)):
                    return {"calls": [], "answer": "Stopped: you declined that action."}
                outcome["safety_acknowledgement"] = True
            landed_on = screen.what_is_at(args) if recorder else ""
            outcome.update(screen.execute(call.name, args))
            if recorder:
                recorder.step(state["seen"], call.name, args, landed_on, outcome)
            seen = screen.screenshot()
            results.append({
                "type": "function_result", "name": call.name, "call_id": call.id,
                "result": [
                    {"type": "text", "text": json.dumps({"url": screen.location(), **outcome})},
                    image(seen),
                ],
            })
        return {"message": results, "seen": seen}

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
    seen = screen.screenshot()
    start = {"seen": seen, "message": [{"type": "text", "text": task}, image(seen)]}
    return agent.invoke(start, {"recursion_limit": MAX_STEPS * 2 + 5})["answer"]
