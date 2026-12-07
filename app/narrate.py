"""Between Claude and the browser: cut Claude's text into whole script lines, start each
spoken line's audio, and add an "audio" link to the line before passing it on.

The browser receives the same line-by-line format as before; each spoken line just
gains {"audio": {"key": ..., "url": ...}}. Lines are forwarded as soon as they are
complete; nothing waits for audio.
"""
import json
import logging
import os
import time
from pathlib import Path
from typing import AsyncIterator

from .voice import VoiceService

log = logging.getLogger("tutor.narrate")
LOG_DIR = Path(os.getenv("LOG_DIR", "logs"))


class LineSplitter:
    """Collects streamed text and hands back each line once it is complete."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, text: str) -> list[str]:
        self._buf += text
        *lines, self._buf = self._buf.split("\n")
        return [s for s in (l.strip() for l in lines) if s]

    def flush(self) -> list[str]:
        rest, self._buf = self._buf.strip(), ""
        return [rest] if rest else []


def _process(line: str, voice: VoiceService) -> str | None:
    if not line.startswith("{"):
        return None  # stray text such as a code fence; the page ignored these before too
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        log.warning("dropped a line that isn't valid JSON: %.120s", line)
        return None
    if not isinstance(obj, dict):
        return None
    say = obj.get("say")
    if isinstance(say, str) and say.strip():
        key = voice.prepare(say)
        if key:
            obj["audio"] = {"key": key, "url": voice.url(key)}
    return json.dumps(obj, ensure_ascii=False) + "\n"


async def narrate(pieces: AsyncIterator[str], voice: VoiceService, kind: str) -> AsyncIterator[str]:
    """kind is "lesson" or "answer"; it names the raw log file (logs/last_<kind>.ndjson)."""
    start = time.monotonic()
    split = LineSplitter()
    raw: list[str] = []
    count = 0
    try:
        async for piece in pieces:
            raw.append(piece)
            for line in split.feed(piece):
                out = _process(line, voice)
                if out:
                    count += 1
                    if count <= 2:
                        log.info("%s line %d ready after %dms", kind, count, (time.monotonic() - start) * 1000)
                    yield out
        for line in split.flush():
            out = _process(line, voice)
            if out:
                yield out
    finally:
        # Stops Claude when the browser goes away (hand raised, new topic).
        await pieces.aclose()
        _save_raw(kind, "".join(raw))


def _save_raw(kind: str, text: str) -> None:
    """Keep Claude's exact output of the last lesson and answer, for debugging the board."""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / f"last_{kind}.ndjson").write_text(text, encoding="utf-8")
    except OSError as err:
        log.warning("could not save the raw %s: %s", kind, err)
