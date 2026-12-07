"""Any provider that speaks OpenAI's speech API: POST {base}/audio/speech -> audio bytes.

That covers OpenAI itself and local Kokoro servers (Kokoro-FastAPI, fastkokoro),
which copy the same API. Settings come from the environment:

  TTS_BASE_URL   default: https://api.openai.com/v1 (openai) or http://localhost:8880/v1 (kokoro)
  TTS_MODEL      default: gpt-4o-mini-tts (openai) or kokoro (kokoro)
  TTS_VOICE      default: coral (openai) or af_heart (kokoro)
  TTS_API_KEY    falls back to OPENAI_API_KEY; not needed for a local Kokoro server
  TTS_SPEED      optional, e.g. 1.05
"""
import os
from typing import AsyncIterator

import httpx

from .base import TTSAdapter, TTSError

DEFAULTS = {
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini-tts", "coral"),
    "kokoro": ("http://localhost:8880/v1", "kokoro", "af_heart"),
}


class OpenAICompatTTS(TTSAdapter):
    def __init__(self, base_url: str, model: str, voice: str, api_key: str = "", speed: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.voice = voice
        self.api_key = api_key
        self.speed = speed
        self._client: httpx.AsyncClient | None = None

    @classmethod
    def from_env(cls, kind: str) -> "OpenAICompatTTS":
        base, model, voice = DEFAULTS["kokoro" if kind == "kokoro" else "openai"]
        adapter = cls(
            base_url=os.getenv("TTS_BASE_URL", base),
            model=os.getenv("TTS_MODEL", model),
            voice=os.getenv("TTS_VOICE", voice),
            api_key=os.getenv("TTS_API_KEY", os.getenv("OPENAI_API_KEY", "") if kind != "kokoro" else ""),
            speed=os.getenv("TTS_SPEED", ""),
        )
        if kind == "kokoro":
            adapter.max_jobs = 1  # a local Kokoro makes one line at a time anyway; keep lines in order
        return adapter

    def fingerprint(self) -> str:
        return f"openai-compat/{self.base_url}/{self.model}/{self.voice}/speed={self.speed or 1}"

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))
        return self._client

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        body = {"model": self.model, "input": text, "voice": self.voice, "response_format": "mp3"}
        if self.speed:
            body["speed"] = float(self.speed)
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            async with self._http().stream("POST", f"{self.base_url}/audio/speech", json=body, headers=headers) as res:
                if res.status_code != 200:
                    detail = (await res.aread())[:300].decode("utf-8", "replace")
                    raise TTSError(f"TTS provider returned {res.status_code}: {detail}")
                async for piece in res.aiter_bytes():
                    if piece:
                        yield piece
        except httpx.HTTPError as err:
            raise TTSError(f"Could not reach the TTS provider: {err}") from err
