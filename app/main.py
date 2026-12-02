"""Live board tutor: FastAPI backend.

Routes
  POST /api/lesson   {"topic": "..."}                     -> streams the lesson (one JSON object per line)
  POST /api/answer   {question + where the lesson is}     -> streams the answer, same format
  GET  /             the page (static/index.html) and its script

Run:  uvicorn app.main:app --reload
"""
import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import llm
from .prompts import answer_prompt, lesson_prompt
from .schemas import AnswerRequest, LessonRequest

logging.basicConfig(level=logging.INFO)
STATIC = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="Live board tutor")


# ---------- routes ----------

async def _stream(prompt: str, model: str, effort: str) -> StreamingResponse:
    try:
        pieces = await llm.open_stream(prompt, model, effort)
    except llm.LLMError as err:
        raise HTTPException(status_code=err.status, detail=str(err))
    return StreamingResponse(
        pieces,
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},  # don't let proxies hold the stream back
    )


@app.post("/api/lesson")
async def lesson(req: LessonRequest):
    return await _stream(lesson_prompt(req.topic), llm.LESSON_MODEL, llm.LESSON_EFFORT)


@app.post("/api/answer")
async def answer(req: AnswerRequest):
    return await _stream(answer_prompt(req), llm.ANSWER_MODEL, llm.ANSWER_EFFORT)


@app.get("/api/health")
async def health():
    return {"ok": True}


# The page and its files. Mounted last so the /api routes above take priority.
app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
