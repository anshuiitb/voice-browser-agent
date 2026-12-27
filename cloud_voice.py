"""Optional: Google's speech model for the final text. On only with SPEECH=gemini in .env.

It knows more names than the local model, such as songs and people, but your voice is sent to Google.
The live words still come from the local model, which also takes over if Google doesn't answer.
"""
import base64
import io
import wave

import numpy as np
from google import genai
from google.genai import types

import voice

MODEL = "gemini-transcribe-1"  # gemini-3.5-transcribe allows only 3 requests a minute on the free plan
TIMEOUT_SECONDS = 10  # Google doesn't accept less


class CloudTranscriber:
    def __init__(self, api_key, local, client=None):
        self._local = local
        self.name = f"{MODEL} at Google, with {local.name} for live text"
        # attempts=1: by default it waits out the per-minute limit, which can take most of a minute.
        self._client = client or genai.Client(api_key=api_key, http_options=types.HttpOptions(
            api_version="v1beta", timeout=TIMEOUT_SECONDS * 1000, retry_options=types.HttpRetryOptions(attempts=1)))

    def __call__(self, audio: np.ndarray, live=False) -> str:
        on_laptop = self._local(audio, live=live)
        if live or not on_laptop:  # nothing was said, so there's nothing to send
            return on_laptop
        settings = {"custom_vocabulary": voice.NAMES.rstrip(".").split(", ")}
        if voice.LANGUAGE != "auto":
            settings["language_codes"] = ["en-IN" if voice.LANGUAGE == "en" else voice.LANGUAGE]
        try:
            reply = self._client.interactions.create(
                model=MODEL, store=False, generation_config={"transcription_config": settings},
                input=[{"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(as_wav(audio)).decode()}])
            return (reply.output_text or "").strip() or on_laptop
        except Exception as e:
            print(f"  [Google didn't answer ({type(e).__name__}), so I used the local speech model]")
            return on_laptop


def as_wav(audio) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(voice.RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()
