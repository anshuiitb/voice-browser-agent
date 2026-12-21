from types import SimpleNamespace as NS

import httpx
import pytest

from gemini import Gemini


class Failure(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.status_code = status


def gemini(outcomes):
    asked = []

    def create(model, **_):
        asked.append(model)
        if isinstance(outcomes[model], Exception):
            raise outcomes[model]
        return outcomes[model]
    return Gemini(NS(interactions=NS(create=create)), list(outcomes)), asked


def test_busy_models_are_skipped_and_working_one_is_kept():
    g, asked = gemini({"a": Failure(503), "b": httpx.ReadTimeout("slow"), "c": "reply"})
    assert g.ask(input="x") == "reply" and g.ask(input="x") == "reply"
    assert asked == ["a", "b", "c", "c"]


@pytest.mark.parametrize("status", [400, 401, 429])
def test_other_errors_are_shown(status):
    g, asked = gemini({"a": Failure(status), "b": "reply"})
    with pytest.raises(Failure):
        g.ask(input="x")
    assert asked == ["a"]


def test_all_busy():
    g, _ = gemini({"a": Failure(503)})
    with pytest.raises(RuntimeError, match="busy"):
        g.ask(input="x")
