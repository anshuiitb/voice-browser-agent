import queue
import threading
import time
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


def hear_live(parts, transcribe):
    """Feeds the sound in real time, as a microphone would."""
    said, off, sounds, times = [], threading.Event(), queue.Queue(), []
    e = Ears(transcribe, lambda _: None, lambda text: (said.append(text), times.append(time.monotonic())), None, playing=lambda: False)
    thread = threading.Thread(target=e._listen, args=(sounds, off))
    thread.start()
    sound = np.concatenate(parts)
    for i in range(0, sound.size, STEP):
        sounds.put(sound[i:i + STEP])
        time.sleep(STEP / RATE)
    time.sleep(0.3)
    off.set()
    thread.join()
    return said


def test_writes_it_down_during_the_pause():
    full = []

    def transcribe(sound, live=False):
        if not live:
            full.append(sound.size)
        return "open youtube"
    assert hear_live([quiet(0.5), SPEECH, quiet(1.8)], transcribe) == ["open youtube"]
    assert len(full) == 1  # the early one was used, not done twice


def test_going_on_after_a_short_pause_is_one_sentence():
    full = []

    def transcribe(sound, live=False):
        if not live:
            full.append(sound.size)
            return f"{sound.size / RATE:.0f} seconds"
        return "words"
    said = hear_live([quiet(0.5), SPEECH[:int(RATE * 1.75)], quiet(0.7), SPEECH, quiet(1.8)], transcribe)
    assert len(said) == 1 and max(full) > SPEECH.size * 1.8 and said == [f"{max(full) / RATE:.0f} seconds"]


def test_a_failed_early_try_is_done_again():
    tries = []

    def transcribe(_, live=False):
        if not live:
            tries.append(1)
            if len(tries) == 1:
                raise OSError("no internet")
        return "open youtube"
    assert hear_live([quiet(0.5), SPEECH, quiet(1.8)], transcribe) == ["open youtube"]
