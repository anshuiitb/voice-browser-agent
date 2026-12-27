"""The 'ears': record the microphone and transcribe it on this computer.

Audio never leaves the laptop unless you turn on cloud_voice.py. Only the text goes to the brain.
The model comes from Hugging Face once, then loads from the local cache.
"""
import msvcrt
import os
import re
import shutil
import sysconfig
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

from timing import span

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
# Let Windows find the NVIDIA libraries installed inside this project.
for _bin in Path(sysconfig.get_paths()["purelib"], "nvidia").glob("*/bin"):
    os.environ["PATH"] = f"{_bin}{os.pathsep}{os.environ['PATH']}"

from faster_whisper import WhisperModel  # noqa: E402  (needs PATH set first)
from huggingface_hub.errors import LocalEntryNotFoundError  # noqa: E402

RATE = 16_000  # what Whisper expects
LIVE_SECONDS = 20  # how much recent audio the live text covers
GPU = ("large-v3-turbo", "cuda", "int8_float16")
CPU = ("small", "cpu", "int8")
# Guessing the language afresh on every short pass can pick the wrong one. "auto" turns guessing back on.
LANGUAGE = os.getenv("SPEECH_LANGUAGE", "en").strip().lower()
# Names it would otherwise mishear ("Chrome" came out as "Crow"). Only names, as whole phrases here
# can leak into the text when the audio is very short.
NAMES = "Microsoft Edge, Google Chrome, Firefox, YouTube, Gmail, chess.com, Spotify, WhatsApp."
# What Whisper writes for a breath or a fraction of a word. Never a useful task on its own.
FILLER = {"thank you", "thanks", "thank you for watching", "thanks for watching", "okay", "ok", "so",
          "you", "bye", "uh", "um", "hmm", "mm"}


def _enter_pressed() -> bool:
    while msvcrt.kbhit():
        pressed = msvcrt.getwch()
        if pressed == "\x03":  # Ctrl+C
            raise KeyboardInterrupt
        if pressed in "\r\n":
            return True
    return False


def _show(text):
    """Redraw one line, keeping the newest words if it is too long to fit."""
    width = shutil.get_terminal_size().columns - 5
    if len(text) > width:
        text = "..." + text[-(width - 3):]
    print(f"\r\x1b[K> {text}", end="", flush=True)


def _forget_keys():
    """An extra Enter from before you started speaking would otherwise end the recording at once."""
    while msvcrt.kbhit():
        msvcrt.getwch()


def listen(transcribe, finished=_enter_pressed, show=_show) -> str:
    """Record until finished() says so, showing the words live, and return the full text.

    Whisper can't stream, so we re-transcribe the recent audio over and over.
    Words may change as more context arrives; the last pass covers everything.
    """
    chunks = []

    def heard():
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype="float32")

    if finished is _enter_pressed:
        _forget_keys()
        print("Listening... speak now, and press Enter when you're done.")
    show("")
    done_samples = 0
    with sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                        callback=lambda data, *_: chunks.append(data[:, 0].copy())):
        while not finished():
            audio = heard()
            if audio.size - done_samples < RATE * 0.4:  # wait for some new sound
                time.sleep(0.03)
                continue
            done_samples = audio.size
            with span("speech_live"):
                words = transcribe(audio[-RATE * LIVE_SECONDS:], live=True)
            show(words)
    with span("speech_final"):
        text = transcribe(heard())
    show(text)
    if show is _show:
        print()
    return text


def _load(option):
    name, device, compute_type = option
    try:
        return WhisperModel(name, device=device, compute_type=compute_type, local_files_only=True)
    except LocalEntryNotFoundError:  # first run: download it
        return WhisperModel(name, device=device, compute_type=compute_type)


def _gpu_is_full(error) -> bool:
    return "out of memory" in str(error).lower()


class Transcriber:
    """Create once at startup and reuse: loading is the slow part.

    Always starts on the GPU. Moves to the CPU only if GPU memory is full;
    any other GPU problem is raised, so it never silently runs slow.
    """

    def __init__(self):
        try:
            self._use(GPU)
        except RuntimeError as e:
            if not _gpu_is_full(e):
                raise
            self._switch_to_cpu()

    def _use(self, option):
        self.model = None  # free the old model first
        self.model = _load(option)
        self.device = option[1]
        self.name = f"{option[0]} on {option[1]}"
        # Some GPU errors only show up on first use, so do a tiny run now.
        self._run(np.zeros(RATE, dtype="float32"), vad=False)

    def _switch_to_cpu(self):
        print("GPU memory is full, so speech is using the CPU until you restart.")
        self._use(CPU)

    def _run(self, audio, vad=True, live=False):
        segments, _ = self.model.transcribe(audio, vad_filter=vad, beam_size=1 if live else 5,
                                            language=None if LANGUAGE == "auto" else LANGUAGE,
                                            initial_prompt=NAMES)
        text = "".join(s.text for s in segments).strip()
        return "" if re.sub(r"[^a-z ]", "", text.lower()).strip() in FILLER else text

    def __call__(self, audio: np.ndarray, live=False) -> str:
        if not audio.size:
            return ""
        try:
            return self._run(audio, live=live)
        except RuntimeError as e:
            if self.device != "cuda" or not _gpu_is_full(e):
                raise
        self._switch_to_cpu()
        return self._run(audio, live=live)
