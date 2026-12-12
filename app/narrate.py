"""Between Claude and the browser: cut Claude's text into whole script lines, start each
spoken line's audio, and add an "audio" link to the line before passing it on.

The browser receives the same line-by-line format as before; each spoken line just
gains {"audio": {"key": ..., "url": ...}}. Lines are forwarded as soon as they are
complete; nothing waits for audio.
"""
import json
import logging
import os
import re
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


_OUTLINE = re.compile(r'"outline"\s*:\s*(\[[^\]]*\])')
_PLAN = re.compile(r'"plan"\s*:\s*("(?:[^"\\]|\\.)*")')
_SAY = re.compile(r'"say"\s*:\s*("(?:[^"\\]|\\.)*")')
_STEP = re.compile(r'"step"\s*:\s*(\d+)')
# Arithmetic where a number belongs, like "x":857/10 (outside strings: right after : , or [).
_SUM = re.compile(r'(?<=[:,\[])(\s*)(-?\d+(?:\.\d+)?)\s*([*/+\-])\s*(\d+(?:\.\d+)?)(?=\s*[,\]}])')


def _loads(text: str) -> dict | None:
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _work_out(m: re.Match) -> str:
    a, op, b = float(m.group(2)), m.group(3), float(m.group(4))
    if op == "/" and b == 0:
        return m.group(0)
    value = {"*": a * b, "/": a / b if b else 0, "+": a + b, "-": a - b}[op]
    return m.group(1) + str(round(value, 2))


def _repair(line: str, salvage: bool = True) -> dict | None:
    """Rescue a line Claude got slightly wrong, so it isn't lost. Tried in order:
    1. the outline line (line 1): keep the outline and the plan, drop the rest;
    2. arithmetic where a number belongs ("x":857/10 becomes 85.7);
    3. junk after the last complete object: cut it off;
    4. a line cut short: add the missing closing brackets;
    5. last resort (salvage): keep the spoken words without the drawing.
    Returns None if nothing usable can be recovered."""
    if '"outline"' in line:
        m = _OUTLINE.search(line)
        try:
            outline = json.loads(m.group(1)) if m else None
        except json.JSONDecodeError:
            outline = None
        if isinstance(outline, list) and all(isinstance(t, str) for t in outline):
            obj = {"outline": outline}
            p = _PLAN.search(line)
            if p:
                try:
                    obj["plan"] = json.loads(p.group(1))
                except json.JSONDecodeError:
                    pass
            return obj
    fixed = _SUM.sub(_work_out, line)
    obj = _loads(fixed)
    if obj is not None:
        return obj
    end = len(fixed)
    for _ in range(8):  # the last few closing braces, longest first
        end = fixed.rfind("}", 0, end)
        if end <= 0:
            break
        obj = _loads(fixed[: end + 1])
        if obj is not None:
            return obj
    for tail in ("}", "]}", "}]}", "]}]}", "\"}", "\"]}", "\"}]}"):
        obj = _loads(fixed + tail)
        if obj is not None:
            return obj
    if salvage:
        say = _SAY.search(line)
        if say:
            try:
                words = json.loads(say.group(1))
            except json.JSONDecodeError:
                words = None
            if isinstance(words, str) and words.strip():
                obj = {"say": words, "draw": []}
                step = _STEP.search(line)
                if step:
                    obj["step"] = int(step.group(1))
                if re.search(r'"bridge"\s*:\s*true', line):
                    obj["bridge"] = True
                return obj
    return None


def _process(line: str, voice: VoiceService, salvage: bool = True) -> str | None:
    if not line.startswith("{"):
        return None  # stray text such as a code fence; the page ignored these before too
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        obj = _repair(line, salvage)
        if obj is None:
            if salvage:
                log.warning("dropped a line that isn't valid JSON: %.120s", line)
            return None
        log.warning("repaired a line that wasn't valid JSON: %.120s", line)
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
        held = None  # a broken line that may continue on the next line (a newline inside its text)
        async for piece in pieces:
            raw.append(piece)
            for line in split.feed(piece):
                out, held = _take(line, held, voice)
                if out:
                    count += 1
                    if count <= 2:
                        log.info("%s line %d ready after %dms", kind, count, (time.monotonic() - start) * 1000)
                    yield out
        for line in split.flush():
            out, held = _take(line, held, voice)
            if out:
                yield out
        if held is not None:
            out = _process(held, voice)
            if out:
                yield out
    finally:
        # Stops Claude when the browser goes away (hand raised, new topic).
        await pieces.aclose()
        _save_raw(kind, "".join(raw))


def _take(line: str, held: str | None, voice: VoiceService) -> tuple[str | None, str | None]:
    """One line in, at most one line out. A broken line that doesn't end in "}" is held,
    because a newline inside its text may have split it; the next line is joined onto it.
    Returns (line to send or None, line still held or None)."""
    if held is not None:
        joined = _process(held + "\\n" + line, voice, salvage=False)
        if joined:
            log.warning("joined a line that a newline had split")
            return joined, None
        first = _process(held, voice)  # couldn't join: rescue what we can of the held line
        rest, still = _take(line, None, voice)
        if first and rest:
            return first + rest, still
        return first or rest, still
    try:
        json.loads(line)
    except json.JSONDecodeError:
        if line.startswith("{") and not line.endswith("}"):
            return None, line
    return _process(line, voice), None


def _save_raw(kind: str, text: str) -> None:
    """Keep Claude's exact output of the last lesson and answer, for debugging the board."""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / f"last_{kind}.ndjson").write_text(text, encoding="utf-8")
    except OSError as err:
        log.warning("could not save the raw %s: %s", kind, err)
