"""Live board tutor: FastAPI backend.

Routes
  POST /api/lesson   {"topic": "..."}                     -> streams the lesson (one JSON object per line)
  POST /api/answer   {question + where the lesson is}     -> streams the answer, same format
  POST /api/related  {topic, level, plan}                 -> {"before": [...], "next": [...]} topics to learn around the lesson
  GET  /api/voice                                        -> is there a server voice, plus audio for the page's own phrases
  GET  /api/audio/{key}.mp3                              -> one line's audio, streamed while it's being made
  GET  /             the page (static/index.html) and its script

With TTS_PROVIDER set (see app/tts), every spoken line in the lesson and answer
streams gets an "audio" link. Without it, nothing changes: the page uses the
browser's own voice.

Run:  uvicorn app.main:app --reload
"""
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import llm, tts
from .narrate import LOG_DIR, narrate
from .prompts import answer_prompt, lesson_prompt, plan_prompt, related_prompt
from .schemas import PLAN_LIMIT, AnswerRequest, LessonRequest, RelatedRequest
from .storage import AudioStore
from .voice import AudioError, VoiceService

logging.basicConfig(level=logging.INFO)
STATIC = Path(__file__).resolve().parent.parent / "static"
log = logging.getLogger("tutor.main")

app = FastAPI(title="Live board tutor")
voice = VoiceService(tts.load(), AudioStore(os.getenv("AUDIO_DIR", "audio")))


@app.on_event("startup")
async def _warm_voice() -> None:
    voice.warm()


# ---------- routes ----------

async def _stream(prompt: str, model: str, effort: str, kind: str, picture=None,
                  first_line: str | None = None, started: float | None = None) -> StreamingResponse:
    try:
        pieces = await llm.open_stream(prompt, model, effort, picture=picture)
    except llm.LLMError as err:
        raise HTTPException(status_code=err.status, detail=str(err))
    if started is not None:
        log.info("%s: first text from Claude %dms after the request", kind, (time.monotonic() - started) * 1000)
    if first_line is not None:
        pieces = _after(first_line, pieces)
    return StreamingResponse(
        narrate(pieces, voice, kind),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},  # don't let proxies hold the stream back
    )


async def _after(first_line: str, pieces: AsyncIterator[str]) -> AsyncIterator[str]:
    """Send our own line first (the outline and plan), then Claude's lesson."""
    try:
        yield first_line + "\n"
        async for text in pieces:
            yield text
    finally:
        await pieces.aclose()  # stops the request to Claude if the browser goes away


_STEP = re.compile(r"^[\s#*]*STEP\s*\d+\s*[:.)\-–]\s*(.+?)[\s*]*$", re.IGNORECASE | re.MULTILINE)


def _read_plan(text: str) -> tuple[list[str], str]:
    """The plan call's text -> (outline = the step titles, plan text). No STEP lines -> empty outline."""
    plan = text.strip().strip("`").strip()
    return [t.split("|")[0].strip() for t in _STEP.findall(plan)], plan  # title = text before the first "|"


def _save_plan(text: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / "last_plan.txt").write_text(text, encoding="utf-8")
    except OSError as err:
        log.warning("could not save the plan: %s", err)


@app.post("/api/lesson")
async def lesson(req: LessonRequest):
    has_picture = req.picture is not None
    started = time.monotonic()
    if not llm.TWO_CALL:
        return await _stream(lesson_prompt(req.topic, req.level, has_picture, inline=llm.INLINE_PLAN), llm.LESSON_MODEL, llm.LESSON_EFFORT, "lesson", req.picture, started=started)

    # TWO_CALL: one call designs the plan, then the lesson follows it.
    try:
        text = await llm.complete(plan_prompt(req.topic, req.level, has_picture), llm.PLAN_MODEL, llm.PLAN_EFFORT, picture=req.picture)
    except llm.LLMError as err:
        raise HTTPException(status_code=err.status, detail=str(err))
    _save_plan(text)
    outline, plan = _read_plan(text)
    log.info("plan: ready after %dms, %d steps, %d characters", (time.monotonic() - started) * 1000, len(outline), len(plan))
    if not outline:
        log.warning("plan: no STEP lines found, so the lesson plans for itself (one call)")
        return await _stream(lesson_prompt(req.topic, req.level, has_picture), llm.LESSON_MODEL, llm.LESSON_EFFORT, "lesson", req.picture, started=started)
    first_line = json.dumps({"outline": outline, "plan": plan[:PLAN_LIMIT]}, ensure_ascii=False)
    return await _stream(lesson_prompt(req.topic, req.level, has_picture, plan), llm.LESSON_MODEL, llm.LESSON_EFFORT,
                         "lesson", req.picture, first_line=first_line, started=started)


@app.post("/api/answer")
async def answer(req: AnswerRequest):
    return await _stream(answer_prompt(req), llm.ANSWER_MODEL, llm.ANSWER_EFFORT, "answer", req.picture)


def _topics(value, most: int) -> list[dict]:
    """Keep only well-formed {"topic", "note"} items, trimmed."""
    out = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and isinstance(item.get("topic"), str) and item["topic"].strip():
            out.append({"topic": item["topic"].strip()[:80], "note": str(item.get("note") or "").strip()[:80]})
    return out[:most]


@app.post("/api/related")
async def related(req: RelatedRequest):
    """Topics to learn before and after the lesson. Never an error for the page: on any problem it gets empty lists."""
    try:
        text = await llm.complete(related_prompt(req.topic, req.level, req.plan), llm.RELATED_MODEL, llm.RELATED_EFFORT, max_tokens=2000)
        found = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except (llm.LLMError, ValueError) as err:
        log.warning("related topics: none (%s)", err)
        return {"before": [], "next": []}
    return {"before": _topics(found.get("before"), 4), "next": _topics(found.get("next"), 3)}


@app.get("/api/voice")
async def voice_info():
    return voice.info()


@app.get("/api/audio/{name}")
async def audio(name: str):
    try:
        pieces = await voice.open(name.split(".")[0])
    except AudioError as err:
        raise HTTPException(status_code=err.status, detail=str(err))
    # A key's audio never changes, so the browser may keep it forever.
    return StreamingResponse(pieces, media_type=voice.mime,
                             headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/api/health")
async def health():
    return {"ok": True}


# The page and its files. Mounted last so the /api routes above take priority.
app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
