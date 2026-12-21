"""Calls Gemini, and moves to the next model when one is overloaded."""
import time

import httpx
from google import genai
from google.genai import types

# All support computer use. The first one that answers is kept.
MODELS = ["gemini-helium", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"]
TIMEOUT_SECONDS = 60


def make_client(api_key: str) -> genai.Client:
    # attempts=1: by default the SDK waits and retries silently for minutes.
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(
        timeout=TIMEOUT_SECONDS * 1000, retry_options=types.HttpRetryOptions(attempts=1)))


def _why_busy(error) -> str | None:
    if isinstance(error, (httpx.TimeoutException, TimeoutError)) or "Timeout" in type(error).__name__:
        return "took too long"
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    return "is overloaded" if status in (503, 504) else None


class Gemini:
    def __init__(self, client, models=MODELS):
        self.client, self.models = client, list(models)

    def ask(self, **request):
        """Only 'busy' errors try another model. Anything else (bad key, no
        quota, a safety block) is raised so you can see it."""
        for model in list(self.models):
            print(f"  [thinking with {model}]", flush=True)
            started = time.time()
            try:
                reply = self.client.interactions.create(model=model, **request)
            except Exception as e:
                why = _why_busy(e)
                if not why:
                    raise
                print(f"  [{model} {why}]")
                self.models.append(self.models.pop(self.models.index(model)))  # try it last
                continue
            print(f"  [answered in {time.time() - started:.0f}s]")
            return reply
        raise RuntimeError("All Gemini models are busy right now. Try again in a minute.")
