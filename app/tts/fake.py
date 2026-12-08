"""A stand-in voice for development and tests: a quiet hum as long as the line would
take to say, streamed in pieces with a short start-up delay like a real provider.

No account, no key, no network. Words in a line that trigger test behaviour:
  TTSFAIL  the provider fails before sending any audio
  TTSSLOW  audio arrives slower than it plays
  TTSFLAKY the provider fails the first time it sees a line, then works
"""
import asyncio
import base64
import os
from typing import AsyncIterator

from ._fake_segment import SEGMENT_B64
from .base import TTSAdapter, TTSError

SEGMENT = base64.b64decode("".join(SEGMENT_B64))
SEGMENT_SECONDS = 0.312  # one segment, including the encoder's padding


class FakeTTS(TTSAdapter):
    def __init__(self) -> None:
        self.first_byte = float(os.getenv("FAKE_TTS_FIRST_BYTE", "0.15"))  # seconds before audio starts
        self.speed = float(os.getenv("FAKE_TTS_SPEED", "3"))  # how many times faster than real time

    def fingerprint(self) -> str:
        return "fake/hum-1"

    _flaky_seen: set[str] = set()

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        if "TTSFAIL" in text:
            await asyncio.sleep(self.first_byte)
            raise TTSError("fake provider failure (TTSFAIL)")
        if "TTSFLAKY" in text and text not in self._flaky_seen:
            self._flaky_seen.add(text)
            await asyncio.sleep(self.first_byte)
            raise TTSError("fake provider failure, first attempt only (TTSFLAKY)")
        speed = 0.5 if "TTSSLOW" in text else self.speed
        seconds = max(0.6, len(text.split()) * 0.33 + 0.2)  # about how long the line takes to say
        count = max(1, round(seconds / SEGMENT_SECONDS))
        await asyncio.sleep(self.first_byte)
        for _ in range(count):
            yield SEGMENT
            await asyncio.sleep(SEGMENT_SECONDS / speed)
