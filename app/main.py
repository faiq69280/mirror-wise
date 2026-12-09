"""Live board tutor: FastAPI backend.

Routes
  POST /api/lesson   {"topic": "..."}                     -> streams the lesson (one JSON object per line)
  POST /api/answer   {question + where the lesson is}     -> streams the answer, same format
  GET  /api/voice                                        -> is there a server voice, plus audio for the page's own phrases
  GET  /api/audio/{key}.mp3                              -> one line's audio, streamed while it's being made
  GET  /             the page (static/index.html) and its script

With TTS_PROVIDER set (see app/tts), every spoken line in the lesson and answer
streams gets an "audio" link. Without it, nothing changes: the page uses the
browser's own voice.

Run:  uvicorn app.main:app --reload
"""
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import llm, tts
from .narrate import narrate
from .prompts import answer_prompt, lesson_prompt
from .schemas import AnswerRequest, LessonRequest
from .storage import AudioStore
from .voice import AudioError, VoiceService

logging.basicConfig(level=logging.INFO)
STATIC = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="Live board tutor")
voice = VoiceService(tts.load(), AudioStore(os.getenv("AUDIO_DIR", "audio")))


@app.on_event("startup")
async def _warm_voice() -> None:
    voice.warm()


# ---------- routes ----------

async def _stream(prompt: str, model: str, effort: str, kind: str, picture=None) -> StreamingResponse:
    try:
        pieces = await llm.open_stream(prompt, model, effort, picture=picture)
    except llm.LLMError as err:
        raise HTTPException(status_code=err.status, detail=str(err))
    return StreamingResponse(
        narrate(pieces, voice, kind),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},  # don't let proxies hold the stream back
    )


@app.post("/api/lesson")
async def lesson(req: LessonRequest):
    return await _stream(lesson_prompt(req.topic, req.level, req.picture is not None), llm.LESSON_MODEL, llm.LESSON_EFFORT, "lesson", req.picture)


@app.post("/api/answer")
async def answer(req: AnswerRequest):
    return await _stream(answer_prompt(req), llm.ANSWER_MODEL, llm.ANSWER_EFFORT, "answer", req.picture)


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
