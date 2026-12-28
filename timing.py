"""Measures how long each stage takes. Off unless you turn it on.

- On this computer: main.py --time (or --record) saves numbers to logs/timings/.
  See them with: uv run python tests/latency.py
- LangSmith (cloud): put LANGSMITH_TRACING=true and LANGSMITH_API_KEY=... in .env.
  Only names, timings and token counts are sent. What you said, what the model saw
  and what it answered stay here unless you set LANGSMITH_HIDE_INPUTS and
  LANGSMITH_HIDE_OUTPUTS to false.
"""
import json
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import langsmith
from langsmith.run_trees import get_cached_client

_file: Path | None = None
_task = ""


def save_timings(folder="logs/timings") -> Path:
    global _file
    _file = Path(folder, time.strftime("%Y-%m-%d_%H-%M-%S") + ".jsonl")
    _file.parent.mkdir(parents=True, exist_ok=True)
    return _file


def _langsmith_on() -> bool:
    return os.getenv("LANGSMITH_TRACING", "").lower() == "true" and bool(os.getenv("LANGSMITH_API_KEY"))


def set_up_langsmith() -> bool:
    """Call after .env is loaded and before anything is traced."""
    if not _langsmith_on():
        os.environ["LANGSMITH_TRACING"] = "false"  # no key, so don't let LangGraph try
        return False
    os.environ.setdefault("LANGSMITH_PROJECT", "voice-browser-agent")
    os.environ.setdefault("LANGSMITH_HIDE_INPUTS", "true")
    os.environ.setdefault("LANGSMITH_HIDE_OUTPUTS", "true")
    if os.environ["LANGSMITH_HIDE_OUTPUTS"].lower() == "true":
        langsmith.configure(client=PrivateClient())
    return True


def _without_details(fields):
    if fields.get("error"):
        kind = re.match(r"\w+", str(fields["error"]))
        fields["error"] = kind[0] if kind else "Error"
    return fields


class PrivateClient(langsmith.Client):
    """LangSmith's hide settings don't cover errors, which can quote the page or your folders.
    This sends only the kind of error, such as RuntimeError."""

    def create_run(self, *args, **fields):
        return super().create_run(*args, **_without_details(fields))

    def update_run(self, *args, **fields):
        return super().update_run(*args, **_without_details(fields))


def send_remaining():
    if _langsmith_on():
        get_cached_client().flush(timeout=10)


@contextmanager
def span(stage: str, **numbers):
    """Time a stage. Only put numbers and fixed labels here, never what was said or seen."""
    global _task
    if stage == "task":
        _task = uuid4().hex[:8]
    started, worked = time.perf_counter(), False
    try:
        if _langsmith_on():
            with langsmith.trace(stage, run_type="llm" if stage == "think" else "chain") as run:
                yield numbers
                run.add_metadata(numbers)
        else:
            yield numbers
        worked = True
    finally:
        if _file:
            row = {"task": _task, "stage": stage, "seconds": round(time.perf_counter() - started, 4),
                   "worked": worked, **numbers}
            with open(_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
