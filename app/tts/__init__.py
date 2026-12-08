"""Text-to-speech providers. Pick one with TTS_PROVIDER:

  off      no server voice; the browser uses its own voice (the default, same as before)
  fake     a quiet hum of the right length, for development and tests
  kokoro   a local Kokoro server with the OpenAI-style API (see openai_compat.py)
  openai   OpenAI's speech API (needs TTS_API_KEY or OPENAI_API_KEY)
  cartesia Cartesia Sonic (needs CARTESIA_API_KEY and TTS_VOICE; see cartesia.py)
"""
import os

from .base import TTSAdapter, TTSError


def load() -> TTSAdapter | None:
    name = os.getenv("TTS_PROVIDER", "off").strip().lower()
    if name in ("", "off", "none"):
        return None
    if name == "fake":
        from .fake import FakeTTS
        return FakeTTS()
    if name == "cartesia":
        from .cartesia import CartesiaTTS
        return CartesiaTTS()
    if name in ("kokoro", "openai"):
        from .openai_compat import OpenAICompatTTS
        return OpenAICompatTTS.from_env(name)
    raise ValueError(f"Unknown TTS_PROVIDER {name!r}: use off, fake, kokoro, openai or cartesia")


__all__ = ["TTSAdapter", "TTSError", "load"]
