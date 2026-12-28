"""Runs a real task against a pretend LangSmith on this computer, to see exactly what is sent."""
import gzip
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import latency
import timing

SCRIPT = '''
import sys
from types import SimpleNamespace as NS
import timing
print("on" if timing.set_up_langsmith() else "off")
from agent import build_agent, run_task
from browser import Browser
import base64
screen = Browser(headless=True, start_url="data:text/html,<title>SECRET-TITLE</title><button>SECRET-BUTTON</button>")
def call(**a): return NS(type="function_call", id="1", name="type", arguments=a)
turns = [[call(text="SECRET-TYPED", intent="SECRET-INTENT")], [NS(type="model_output", content=[NS(type="text", text="SECRET-ANSWER")])]]
def ask(**k):
    if not turns: raise RuntimeError("SECRET-ERROR")
    return NS(id="1", steps=turns.pop(0), timing={"read_tokens": 1234})
agent = build_agent(NS(ask=ask), screen, lambda _: True)
print(run_task(agent, screen, "SECRET-TASK"))
try: run_task(agent, screen, "SECRET-TASK")
except RuntimeError: print("failed as planned")
screen.close(); timing.send_remaining()
'''


@pytest.fixture
def pretend_langsmith():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def _reply(self):
            if self.headers.get("Transfer-Encoding") == "chunked":
                body = b""
                while size := int(self.rfile.readline(), 16):
                    body += self.rfile.read(size)
                    self.rfile.readline()
                self.rfile.readline()
            else:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            coding = self.headers.get("Content-Encoding")
            if coding == "gzip":
                body = gzip.decompress(body)
            elif coding == "zstd":
                import zstandard
                body = zstandard.ZstdDecompressor().decompressobj().decompress(body)
            received.append((self.path, body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")
        do_GET = do_POST = do_PATCH = _reply

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", received
    server.shutdown()


def run(url, **settings):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LANGSMITH", "LANGCHAIN"))}
    return subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True, timeout=60,
                          env={**env, "LANGSMITH_ENDPOINT": url, **settings})


def test_langsmith_gets_timings_but_nothing_private(pretend_langsmith):
    url, received = pretend_langsmith
    out = run(url, LANGSMITH_TRACING="true", LANGSMITH_API_KEY="pretend")
    assert "SECRET-ANSWER" in out.stdout and "failed as planned" in out.stdout, out.stderr
    sent = b"\n".join(body for _, body in received)
    for stage in (b"think", b"look", b"do_action", b"read_tokens"):
        assert stage in sent
    home = os.path.expanduser("~")
    for private in (b"SECRET", b"iVBORw0KGgo", b"\x89PNG", home.encode(), json.dumps(home)[1:-1].encode()):
        assert private not in sent, sent[max(0, sent.find(private) - 300):sent.find(private) + 200]


@pytest.mark.parametrize("settings", [{}, {"LANGSMITH_TRACING": "true"}])
def test_nothing_is_sent_unless_set_up(pretend_langsmith, settings):
    url, received = pretend_langsmith
    assert run(url, **settings).stdout.startswith("off")
    assert not received


def test_saved_timings_and_report(tmp_path, monkeypatch):
    monkeypatch.setattr(timing, "_file", None)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    with timing.span("task"):
        pass  # nothing saved while it is off
    path = timing.save_timings(tmp_path)
    with timing.span("task"):
        with timing.span("think") as numbers:
            numbers.update(load_seconds=0, read_seconds=1, write_seconds=2, read_tokens=10, write_tokens=5)
    monkeypatch.setattr(timing, "_file", None)
    assert [json.loads(x)["stage"] for x in path.read_text().splitlines()] == ["think", "task"]
    assert "writing 2.00s (5 tokens)" in latency.report(path)
