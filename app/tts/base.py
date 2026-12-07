"""What every text-to-speech provider has to offer the rest of the app.

An adapter turns one line of text into audio and hands the bytes over as they
are produced, so playback can start before the whole line is ready.
Swapping providers means writing one of these; nothing else changes.
"""
from typing import AsyncIterator


class TTSError(Exception):
    """The provider failed to make audio for a line."""


class TTSAdapter:
    mime = "audio/mpeg"
    ext = "mp3"
    max_jobs = 4  # how many lines may be voiced at once; TTS_MAX_JOBS overrides it

    def fingerprint(self) -> str:
        """Everything except the text that changes how a line sounds: provider, model,
        voice, settings. Audio is stored under a key made from this plus the text, so
        changing the voice gives new keys and old audio is never mixed in."""
        raise NotImplementedError

    def stream(self, text: str) -> AsyncIterator[bytes]:
        """Yield the audio for `text` piece by piece as it is generated.
        Raise TTSError if the provider fails."""
        raise NotImplementedError
