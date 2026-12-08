"""Cartesia Sonic, through its streaming HTTP endpoint: POST /tts/bytes returns MP3 while
it's being generated. Settings come from the environment:

  CARTESIA_API_KEY   required (or TTS_API_KEY)
  TTS_VOICE          required: a voice ID from the Cartesia playground (a long id like a1b2c3d4-...)
  TTS_MODEL          default sonic-3.6
  TTS_SPEED          optional, 0.6 to 1.5
  TTS_LANGUAGE       default en
  CARTESIA_VERSION   default 2026-08-14 (the API version header Cartesia requires)
"""
import asyncio
import os
from typing import AsyncIterator

import httpx

from .base import TTSAdapter, TTSError

URL = "https://api.cartesia.ai/tts/bytes"


class CartesiaTTS(TTSAdapter):
    max_jobs = 2  # the free plan allows 2 requests at once; raise with TTS_MAX_JOBS on a bigger plan

    def __init__(self) -> None:
        self.api_key = os.getenv("CARTESIA_API_KEY") or os.getenv("TTS_API_KEY", "")
        self.voice = os.getenv("TTS_VOICE", "")
        if not self.api_key:
            raise ValueError("TTS_PROVIDER=cartesia needs CARTESIA_API_KEY")
        if not self.voice:
            raise ValueError("TTS_PROVIDER=cartesia needs TTS_VOICE (a voice ID from the Cartesia playground)")
        self.model = os.getenv("TTS_MODEL", "sonic-3.6")
        self.speed = os.getenv("TTS_SPEED", "")
        self.language = os.getenv("TTS_LANGUAGE", "en")
        self.version = os.getenv("CARTESIA_VERSION", "2026-08-14")
        self.url = os.getenv("TTS_BASE_URL", URL)
        self._client: httpx.AsyncClient | None = None

    def fingerprint(self) -> str:
        return f"cartesia/{self.model}/{self.voice}/{self.language}/speed={self.speed or 1}"

    def _http(self) -> httpx.AsyncClient:
        # One client for the app's lifetime, so connections stay open between lines.
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))
        return self._client

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        body = {
            "model_id": self.model,
            "transcript": text,
            "voice": {"id": self.voice},
            # 24 kHz / 64 kbps is plenty for speech and keeps each line's file small
            "output_format": {"container": "mp3", "sample_rate": 24000, "bit_rate": 64000},
            "language": self.language,
        }
        if self.speed:
            body["generation_config"] = {"speed": float(self.speed)}
        headers = {"Authorization": f"Bearer {self.api_key}", "Cartesia-Version": self.version}
        # "Too many requests at once" is temporary: wait briefly and try again before giving up.
        for attempt, pause in enumerate((0.25, 0.5, 1.0, None)):
            try:
                async with self._http().stream("POST", self.url, json=body, headers=headers) as res:
                    if res.status_code == 429 and pause is not None:
                        await res.aread()
                    elif res.status_code != 200:
                        detail = (await res.aread())[:300].decode("utf-8", "replace")
                        raise TTSError(f"Cartesia returned {res.status_code}: {detail}")
                    else:
                        async for piece in res.aiter_bytes():
                            if piece:
                                yield piece
                        return
            except httpx.HTTPError as err:
                raise TTSError(f"Could not reach Cartesia: {err}") from err
            await asyncio.sleep(pause)
