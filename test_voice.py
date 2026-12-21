from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

import voice
from voice import GPU, RATE, Transcriber

SECOND = np.zeros(RATE, dtype="float32")
real_load = voice._load


def gpu_fails(monkeypatch, message):
    def load(option):
        if option == GPU:
            raise RuntimeError(message)
        return real_load(option)
    monkeypatch.setattr(voice, "_load", load)


def test_uses_gpu_first_and_ignores_silence():
    t = Transcriber()
    assert t.device == "cuda" and t.model.model.device == "cuda"
    assert t(SECOND) == "" and t(SECOND[:0]) == ""


def test_full_gpu_at_startup_uses_cpu(monkeypatch):
    gpu_fails(monkeypatch, "CUDA failed with error out of memory")
    assert Transcriber().device == "cpu"


def test_other_gpu_errors_are_not_hidden(monkeypatch):
    gpu_fails(monkeypatch, "Library cublas64_12.dll is not found")
    with pytest.raises(RuntimeError, match="cublas"):
        Transcriber()


def test_gpu_filling_up_later_retries_on_cpu(monkeypatch):
    t = Transcriber()

    def full(*_, **__):
        raise RuntimeError("CUDA failed with error out of memory")
    monkeypatch.setattr(t.model, "transcribe", full)
    assert t(SECOND) == "" and t.device == "cpu"


def test_listen_shows_live_text_then_transcribes_everything(monkeypatch, capsys):
    class Mic:  # delivers 30 seconds of sound at once
        def __init__(self, callback, **_):
            for _ in range(30):
                callback(SECOND.reshape(-1, 1))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    calls = []

    def transcribe(audio, live=False):
        calls.append((audio.size // RATE, live))
        return "open you" if live else "open youtube"

    monkeypatch.setattr(voice.sd, "InputStream", Mic)
    presses = iter([False, True])
    assert voice.listen(transcribe, lambda: next(presses)) == "open youtube"
    assert calls == [(voice.LIVE_SECONDS, True), (30, False)]
    shown = capsys.readouterr().out
    assert shown.index("open you") < shown.index("open youtube")


def test_hears_browser_names_in_english():
    """Made with Windows' own voice. Before the name hint, "Chrome" came out as "Crow"."""
    import wave
    with wave.open(str(Path(__file__).parent / "test_audio" / "close_weather_tab_in_chrome.wav")) as w:
        speech = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768
    assert Transcriber()(np.concatenate([SECOND, speech, SECOND])) == "Close the weather tab in Chrome."


@pytest.mark.parametrize("heard, kept", [(" Thank you.", ""), (" Okay.", ""), (" So", ""),
                                         (" Okay, open YouTube.", "Okay, open YouTube."), (" Play.", "Play.")])
def test_filler_on_its_own_is_dropped(monkeypatch, heard, kept):
    t = Transcriber()
    used = {}

    def fake(audio, **options):
        used.update(options)
        return [NS(text=heard)], None
    monkeypatch.setattr(t.model, "transcribe", fake)
    assert t(SECOND) == kept
    assert used["language"] == "en" and "Chrome" in used["initial_prompt"]
