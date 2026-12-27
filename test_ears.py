import queue
import threading
import wave
from pathlib import Path

import numpy as np
import pytest

import ears
from ears import NAME, STEP, STOP, Ears, Sentences
from voice import RATE

with wave.open(str(Path(__file__).parent / "test_audio" / "close_weather_tab_in_chrome.wav")) as w:
    SPEECH = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768


def quiet(seconds):
    return np.zeros(int(RATE * seconds), dtype="float32")


def cut(sound):
    sentences = Sentences()
    return [s for i in range(0, sound.size, STEP) if (s := sentences.add(sound[i:i + STEP])) is not None]


def test_cuts_at_pauses_and_ignores_silence():
    found = cut(np.concatenate([quiet(3), SPEECH, quiet(2), SPEECH, quiet(2)]))
    assert len(found) == 2 and all(abs(s.size - SPEECH.size) < RATE for s in found)
    assert cut(quiet(5)) == []


def listen(heard, playing):
    """What gets passed on, and whether the full transcription (which may be Google's) was used."""
    said, full, off, sounds = [], [], threading.Event(), queue.Queue()

    def transcribe(_, live=False):
        full.append(1) if not live else None
        return heard
    e = Ears(transcribe, lambda _: None, said.append, None, playing=lambda: playing)
    sound = np.concatenate([quiet(1), SPEECH, quiet(2)])
    for i in range(0, sound.size, STEP):
        sounds.put(sound[i:i + STEP])
    threading.Timer(1.5, off.set).start()
    e._listen(sounds, off)
    return said, bool(full)


@pytest.mark.parametrize("heard, playing, said, full", [
    ("Skip the ad.", False, ["Skip the ad."], True),
    ("Buy this now!", True, [], False),  # perhaps the video talking: ignored, and never sent to Google
    ("Computer, skip the ad.", True, ["skip the ad."], True),
    ("Hey computer skip the ad", False, ["skip the ad"], True),
    ("Stop.", True, ["Stop."], False)])
def test_videos_cannot_give_orders(heard, playing, said, full):
    assert listen(heard, playing) == (said, full)


@pytest.mark.parametrize("text, stops", [("Stop.", True), ("Okay, stop it", True), ("Never mind", True), ("Cancel that please", True),
                                         ("Stop the video", False), ("Cancel my subscription", False)])
def test_stop_words(text, stops):
    assert bool(STOP.match(text)) is stops


def test_the_name_must_come_first():
    assert not NAME.match("My computer is slow") and NAME.sub("", "OK computer, go back") == "go back"


def test_speaker_check_works_on_this_computer():
    assert ears.speakers_playing() in (True, False)
