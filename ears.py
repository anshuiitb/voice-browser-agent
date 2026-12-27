"""Hands-free listening: hears you all the time while it's on, and passes on each thing you say when you pause.

If your speakers are playing, a video could give the agent orders. So then it only listens to
sentences that start with "computer". With headphones the microphone can't hear the video, so there's no need.
"""
import ctypes
import queue
import re
import threading
from ctypes import POINTER, c_float, c_void_p, wintypes

import comtypes
import numpy as np
import sounddevice as sd
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
from faster_whisper.vad import VadOptions, get_speech_timestamps

from timing import span
from voice import LIVE_SECONDS, RATE

GUESS_AFTER = 0.45  # start writing it down this long into the silence, in case you've finished
PAUSE = 1.1  # seconds of silence that mean you've finished a sentence
LONGEST = 30
MAX_GUESSES = 2  # for each sentence, as Google limits how often you can ask
STEP = RATE // 4
VOICE = VadOptions(min_speech_duration_ms=200, min_silence_duration_ms=100, speech_pad_ms=0)
NAME = re.compile(r"^\W*((hey|hi|ok|okay)\W+)?computer\b\W*", re.I)
STOP = re.compile(r"^\W*(please |no,? |ok(ay)?,? )?(stop|cancel|never ?mind|abort)( (it|that|this|now|please|the task))*\W*$", re.I)


class Sentences:
    """Cuts a stream of sound into sentences, at the pauses."""

    def __init__(self):
        self._sound, self.speaking, self._start, self.end = np.zeros(0, dtype="float32"), False, 0, 0

    def add(self, sound):
        """Returns a finished sentence, or None."""
        self._sound = np.concatenate([self._sound, sound])
        skipped = max(0, self._sound.size - RATE * 2)
        found = get_speech_timestamps(self._sound[skipped:], VOICE)
        if found:
            self.end = skipped + found[-1]["end"]
            if not self.speaking:
                self.speaking, self._start = True, max(0, skipped + found[0]["start"] - int(RATE * 0.4))
        if not self.speaking:
            self._sound = self._sound[-RATE:]
            return None
        if self._sound.size - self.end < PAUSE * RATE and self._sound.size - self._start < LONGEST * RATE:
            return None
        cut = min(self._sound.size, self.end + int(RATE * 0.3))
        sentence = self._sound[self._start:cut]
        self._sound, self.speaking = self._sound[cut:], False
        return sentence

    def maybe_finished(self):
        """(where it ends, the sound so far) once you go quiet. If you go on talking, it wasn't finished."""
        if not self.speaking or self._sound.size - self.end < GUESS_AFTER * RATE:
            return None
        return self.end, self._sound[self._start:min(self._sound.size, self.end + int(RATE * 0.3))]

    def so_far(self):
        return self._sound[self._start:][-RATE * LIVE_SECONDS:]


class Guess:
    """Writes a sentence down while waiting to see if you've finished it."""

    def __init__(self, transcribe, end, sound):
        self.end, self._text = end, None
        self._thread = threading.Thread(target=self._run, args=(transcribe, sound), daemon=True)
        self._thread.start()

    def _run(self, transcribe, sound):
        try:
            self._text = transcribe(sound)
        except Exception:  # then it's written down again in the ordinary way
            pass

    def same(self, end):
        return abs(self.end - end) < RATE * 0.15  # the detector's answer moves a little as time passes

    def busy(self):
        return self._thread.is_alive()

    def text(self):
        self._thread.join()
        return self._text


class _Meter(IUnknown):
    _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
    _methods_ = [COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(c_float), "peak"))]


class _Key(ctypes.Structure):
    _fields_ = [("group", GUID), ("number", wintypes.DWORD)]


class _Value(ctypes.Structure):  # a Windows PROPVARIANT; we only read whole numbers
    _fields_ = [("kind", ctypes.c_ushort), ("unused", ctypes.c_ushort * 3), ("number", ctypes.c_ulong), ("rest", ctypes.c_ulong * 3)]


class _Properties(IUnknown):
    _iid_ = GUID("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
    _methods_ = [COMMETHOD([], HRESULT, "GetCount"), COMMETHOD([], HRESULT, "GetAt"),
                 COMMETHOD([], HRESULT, "GetValue", (["in"], POINTER(_Key)), (["in"], POINTER(_Value)))]


class _Device(IUnknown):
    _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
    _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID)), (["in"], wintypes.DWORD),
                           (["in"], c_void_p), (["out"], POINTER(c_void_p))),
                 COMMETHOD([], HRESULT, "OpenPropertyStore", (["in"], wintypes.DWORD),
                           (["out"], POINTER(POINTER(_Properties))))]


class _Devices(IUnknown):
    _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _methods_ = [COMMETHOD([], HRESULT, "EnumAudioEndpoints"),
                 COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], wintypes.DWORD), (["in"], wintypes.DWORD),
                           (["out"], POINTER(POINTER(_Device))))]


SHAPE = _Key(GUID("{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E}"), 0)
HEADPHONES = (3, 5)  # headphones, headset


def speakers_playing() -> bool:
    """Is sound coming out of open speakers now? Asks Windows for the level only, not the sound itself."""
    try:
        devices = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), _Devices)
        device, shape = devices.GetDefaultAudioEndpoint(0, 1), _Value()
        device.OpenPropertyStore(0).GetValue(ctypes.byref(SHAPE), ctypes.byref(shape))
        if shape.number in HEADPHONES:
            return False
        meter = device.Activate(ctypes.byref(_Meter._iid_), 23, None)
        return ctypes.cast(meter, POINTER(_Meter)).GetPeakValue() > 0.005
    except (OSError, comtypes.COMError):  # no speakers
        return False


class Ears:
    """on_words(text) gets the words as you speak, on_sentence(text) each finished sentence."""

    def __init__(self, transcribe, on_words, on_sentence, on_problem, playing=speakers_playing):
        self._transcribe, self._playing = transcribe, playing
        self._on_words, self._on_sentence, self._on_problem = on_words, on_sentence, on_problem
        self._off, self._thread = threading.Event(), None

    def start(self):
        self.stop()
        self._off = threading.Event()  # a new one, so an old thread that is still finishing stays off
        self._thread = threading.Thread(target=self._run, args=(self._off,), daemon=True)
        self._thread.start()

    def stop(self):
        self._off.set()

    def _run(self, off):
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        sounds = queue.Queue()
        try:
            with sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=STEP,
                                callback=lambda data, *_: sounds.put(data[:, 0].copy())):
                self._listen(sounds, off)
        except Exception as e:
            if not off.is_set():
                self._on_problem(f"I can't hear you: {e}")

    def _listen(self, sounds, off):
        sentences, noisy, guess, guesses = Sentences(), False, None, 0
        while not off.is_set():
            try:
                sound = sounds.get(timeout=0.2)
            except queue.Empty:
                continue
            noisy = noisy or self._playing()
            sentence = sentences.add(sound)
            if sentence is not None:
                text = self._understand(sentence, noisy, guess if guess and guess.same(sentences.end) else None)
                noisy, guess, guesses = False, None, 0
                if text and not off.is_set():
                    self._on_sentence(text)
            elif not sentences.speaking:
                noisy = False
            elif not noisy and guesses < MAX_GUESSES and (quiet := sentences.maybe_finished()) and not (
                    guess and guess.same(quiet[0])):
                guess, guesses = Guess(self._transcribe, *quiet), guesses + 1
            elif sounds.empty() and not noisy and not (guess and guess.busy()):  # skip the live words if we're behind
                with span("speech_live"):
                    words = self._transcribe(sentences.so_far(), live=True)
                if words and not off.is_set():
                    self._on_words(words)

    def _understand(self, sentence, noisy, guess=None) -> str:
        if noisy:  # check on this computer first, so a video's sound is never sent to Google
            heard = self._transcribe(sentence, live=True)
            if STOP.match(heard):
                return heard
            if not NAME.match(heard):
                return ""
        with span("speech_final"):
            text = guess.text() if guess and not noisy else None
            return NAME.sub("", self._transcribe(sentence) if text is None else text).strip()
