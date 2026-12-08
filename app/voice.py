"""Turns spoken lines into audio files, and streams them to the browser while they're made.

prepare(text) is called the moment a script line is complete. It returns the
line's audio key straight away and starts the TTS in the background, so the
script is never held up waiting for audio. open(key) is what /api/audio calls:
it streams the bytes already made and keeps streaming as more arrive. Several
readers can follow the same line at once, and each line is only ever made once.
"""
import asyncio
import hashlib
import logging
import os
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import AsyncIterator

from .storage import AudioStore
from .tts import TTSAdapter, TTSError

log = logging.getLogger("tutor.voice")

# Things the page says on its own, not from Claude. They get audio once, up front,
# so they play instantly in the same voice. Keep in sync with static/index.html.
CLIENT_PHRASES = [
    "Yes?",
    "Mm-hm, go ahead.",
    "Sure, what’s up?",
    "Hmm, okay.",
    "Sorry, I lost my train of thought there. Let’s keep going and come back to it.",
]

KEY_RE = re.compile(r"^[0-9a-f]{32}$")

# Symbols a TTS voice tends to read wrongly. The prompt already asks Claude for
# spoken forms; this is a safety net.
SPOKEN = [
    ("²", " squared"), ("³", " cubed"), ("√", "square root of "), ("π", "pi"),
    ("θ", "theta"), ("≈", " approximately "), ("→", " to "), ("×", " times "),
    ("÷", " divided by "), ("½", "one half"), ("°", " degrees"),
]


def spoken(text: str) -> str:
    for sym, words in SPOKEN:
        text = text.replace(sym, words)
    return re.sub(r"\s+", " ", text).strip()


class AudioError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Job:
    key: str
    text: str
    buf: bytearray = field(default_factory=bytearray)
    done: bool = False
    error: str = ""
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    queued_at: float = field(default_factory=time.monotonic)

    def notify(self) -> None:
        old, self.changed = self.changed, asyncio.Event()
        old.set()


class VoiceService:
    def __init__(self, adapter: TTSAdapter | None, store: AudioStore, max_jobs: int | None = None) -> None:
        self.adapter = adapter
        self.store = store
        self.jobs: dict[str, Job] = {}
        # The text behind every key handed out, so a line whose audio failed (or was
        # forgotten) can be made again when the browser asks for it a second time.
        self.texts: OrderedDict[str, str] = OrderedDict()
        self.max_texts = 20000
        default = adapter.max_jobs if adapter else 4
        self._slots = asyncio.Semaphore(max_jobs or int(os.getenv("TTS_MAX_JOBS", default)))
        self._tasks: set[asyncio.Task] = set()

    @property
    def enabled(self) -> bool:
        return self.adapter is not None

    @property
    def mime(self) -> str:
        return self.adapter.mime if self.adapter else "audio/mpeg"

    def url(self, key: str) -> str:
        return f"/api/audio/{key}.{self.store.ext}"

    def key_for(self, text: str) -> str:
        return hashlib.sha256(f"{self.adapter.fingerprint()}\n{spoken(text)}".encode()).hexdigest()[:32]

    # ---------- making audio ----------

    def prepare(self, text: str) -> str | None:
        """Return the key for this line's audio, starting the TTS if the audio doesn't exist yet."""
        if not self.enabled or not text.strip():
            return None
        key = self.key_for(text)
        self._remember(key, spoken(text))
        if key in self.jobs or self.store.has(key):
            return key
        self._start(key, spoken(text))
        return key

    def _remember(self, key: str, text: str) -> None:
        self.texts[key] = text
        self.texts.move_to_end(key)
        while len(self.texts) > self.max_texts:
            self.texts.popitem(last=False)

    def _start(self, key: str, text: str) -> Job:
        job = self.jobs[key] = Job(key, text)
        task = asyncio.get_running_loop().create_task(self._run(job))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    async def _run(self, job: Job) -> None:
        async with self._slots:
            started = time.monotonic()
            first = None
            try:
                async for piece in self.adapter.stream(job.text):
                    if first is None:
                        first = time.monotonic()
                    job.buf += piece
                    job.notify()
                if not job.buf:
                    raise TTSError("the provider returned no audio")
                self.store.save(job.key, bytes(job.buf))
                end = time.monotonic()
                log.info("tts %s waited=%dms first_byte=%dms total=%dms bytes=%d text=%r",
                         job.key[:8], (started - job.queued_at) * 1000, ((first or end) - started) * 1000,
                         (end - started) * 1000, len(job.buf), job.text[:40])
            except Exception as err:  # noqa: BLE001 - any failure becomes a fallback in the browser
                job.error = str(err) or err.__class__.__name__
                log.warning("tts %s failed: %s", job.key[:8], job.error)
            finally:
                job.done = True
                job.notify()
        # Keep a finished job around briefly for readers already following it, then
        # rely on the stored file. A failed one is forgotten sooner so it can be retried.
        await asyncio.sleep(5 if job.error else 30)
        if self.jobs.get(job.key) is job:
            del self.jobs[job.key]

    # ---------- serving audio ----------

    async def open(self, key: str) -> AsyncIterator[bytes]:
        """Start streaming a line's audio. Raises AudioError before any bytes if there's
        nothing to send, so the route can answer with a proper status and the browser
        can fall back to its own voice."""
        if not KEY_RE.match(key):
            raise AudioError(404, "No such audio.")
        pieces = self._pieces(key)
        try:
            first = await pieces.__anext__()
        except StopAsyncIteration:
            raise AudioError(502, "The voice produced no audio.")

        async def rest() -> AsyncIterator[bytes]:
            try:
                yield first
                async for piece in pieces:
                    yield piece
            finally:
                await pieces.aclose()

        return rest()

    async def _pieces(self, key: str) -> AsyncIterator[bytes]:
        job = self.jobs.get(key)
        failed = job is not None and job.done and job.error
        if (job is None or failed) and not self.store.has(key):
            # Missing or failed earlier: make it again if we know the text (a retry from the browser).
            text = self.texts.get(key)
            if text is None:
                raise AudioError(404, "No such audio.")
            log.info("tts %s retrying after %s", key[:8], "a failure" if failed else "it went missing")
            job = self._start(key, text)
        elif job is None:
            for piece in self.store.chunks(key):
                yield piece
            return
        sent = 0
        while True:
            waiting = job.changed
            if sent < len(job.buf):
                piece = bytes(job.buf[sent:])
                sent += len(piece)
                yield piece
                continue
            if job.done:
                if job.error and sent == 0:
                    raise AudioError(502, f"The voice failed: {job.error}")
                return  # finished (a failure after some audio just ends the file early)
            await waiting.wait()

    def warm(self) -> None:
        """At start-up: voice the page's own phrases right away, so they're ready (and the
        connection to the provider is open) before the first student arrives."""
        if self.enabled:
            for phrase in CLIENT_PHRASES:
                self.prepare(phrase)

    def info(self) -> dict:
        """What the page needs to know at start-up: is there a server voice, and the
        audio for the phrases it says on its own."""
        if not self.enabled:
            return {"enabled": False, "clips": {}}
        return {"enabled": True, "clips": {p: self.url(self.prepare(p)) for p in CLIENT_PHRASES}}
