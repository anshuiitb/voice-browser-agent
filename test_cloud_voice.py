from types import SimpleNamespace as NS

import numpy as np
import pytest

import main
import voice
from cloud_voice import CloudTranscriber

SOUND = np.zeros(voice.RATE, dtype="float32")


def ears(reply, heard="Play K3R"):
    sent = []

    def create(**request):
        sent.append(request)
        if isinstance(reply, Exception):
            raise reply
        return NS(output_text=reply)
    local = type("Local", (), {"name": "local", "__call__": lambda _, audio, live=False: heard})()
    return CloudTranscriber("key", local, client=NS(interactions=NS(create=create))), sent


def test_only_the_final_text_uses_google():
    e, sent = ears("Play Kesariya")
    assert e(SOUND, live=True) == "Play K3R" and not sent
    assert e(SOUND) == "Play Kesariya" and len(sent) == 1
    assert sent[0]["store"] is False and sent[0]["generation_config"]["transcription_config"]["language_codes"] == ["en-IN"]


def test_silence_is_never_sent():
    e, sent = ears("x", heard="")
    assert e(SOUND) == "" and not sent


@pytest.mark.parametrize("reply", [RuntimeError("429 rate limit"), TimeoutError(), ""])
def test_local_model_takes_over(reply):
    assert ears(reply)[0](SOUND) == "Play K3R"


def test_voice_stays_here_unless_chosen(monkeypatch):
    monkeypatch.setattr(main, "Transcriber", lambda: NS(name="local"))
    monkeypatch.delenv("SPEECH", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert not isinstance(main.choose_ears(), CloudTranscriber)
    monkeypatch.setenv("SPEECH", "gemini")
    assert isinstance(main.choose_ears(), CloudTranscriber)
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(SystemExit):
        main.choose_ears()
