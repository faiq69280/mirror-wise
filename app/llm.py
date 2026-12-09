"""Streaming text from Claude.

open_stream() starts a streaming request and waits for the first piece of text,
so that problems such as a bad API key or a rate limit can still be reported
with a proper HTTP status before the response to the browser starts.
"""
import logging
import os
from typing import AsyncIterator

import anthropic
from anthropic import AsyncAnthropic

from .prompts import SYSTEM_PROMPT

log = logging.getLogger("tutor.llm")

# Reads ANTHROPIC_API_KEY from the environment.
client = AsyncAnthropic()

# Lessons: quality matters, a short wait before the first words is fine.
LESSON_MODEL = os.getenv("LESSON_MODEL", "claude-sonnet-5-5")
LESSON_EFFORT = os.getenv("LESSON_EFFORT", "medium")
# Answers: the student is waiting, so favour speed.
ANSWER_MODEL = os.getenv("ANSWER_MODEL", "claude-sonnet-5-5")
ANSWER_EFFORT = os.getenv("ANSWER_EFFORT", "low")

#For now using same thinking 
THINKING = os.getenv("THINKING", "off")

class LLMError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _thinking_param(model: str, mode: str):
    """The API setting for thinking "off", which differs by model. None = default (adaptive)."""
    if mode != "off":
        return None
    if "opus" in model:
        return None  # Opus 5.5 always thinks; it can't be turned off
    if "sonnet" in model:
        return {"type": "between_tools"}  # Sonnet 5.5: no up-front thinking
    return {"type": "disabled"}  # Haiku 5.5 (effort high or below)

def _content(prompt: str, picture) -> str | list:
    """The user message. With a picture: the picture first (Claude reads images best before
    the text), marked for prompt caching so the questions that follow, which send the same
    picture first, read it from Claude's cache at a fraction of the price."""
    if picture is None:
        return prompt
    return [
        {"type": "image",
         "source": {"type": "base64", "media_type": picture.media_type, "data": picture.data},
         "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": prompt},
    ]


async def _text_pieces(prompt: str, model: str, effort: str, max_tokens: int, picture=None) -> AsyncIterator[str]:
    async with client.messages.stream(
        model=model,
        max_tokens=max_tokens,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": _content(prompt, picture)}],
        output_config={"effort": effort}
        #,thinking = {"type": "disabled"}
    ) as stream:
        # text_stream yields only the answer's text, not thinking or other events.
        async for text in stream.text_stream:
            yield text
        if picture is not None:
            _log_usage(await stream.get_final_message())


def _log_usage(message) -> None:
    """With a picture: show whether it was stored in or read from Claude's prompt cache."""
    u = getattr(message, "usage", None)
    if u is not None:
        log.info("picture request: input=%s cache_write=%s cache_read=%s output=%s",
                 getattr(u, "input_tokens", "?"), getattr(u, "cache_creation_input_tokens", "?"),
                 getattr(u, "cache_read_input_tokens", "?"), getattr(u, "output_tokens", "?"))


async def open_stream(prompt: str, model: str, effort: str, max_tokens: int = 16000, picture=None) -> AsyncIterator[str]:
    """Return an async iterator of text pieces. Raises LLMError before any text if the call fails."""
    pieces = _text_pieces(prompt, model, effort, max_tokens, picture)
    try:
        first = await pieces.__anext__()
    except StopAsyncIteration:
        first = ""
    except anthropic.RateLimitError as err:
        log.warning("Rate limited: %s", err)
        raise LLMError(429, "Too many requests right now. Try again in a minute.")
    except anthropic.APIStatusError as err:
        log.error("Claude API error %s: %s", err.status_code, err)
        raise LLMError(502, "The AI service returned an error.")
    except anthropic.APIConnectionError as err:
        log.error("Could not reach Claude: %s", err)
        raise LLMError(502, "Could not reach the AI service.")

    async def rest() -> AsyncIterator[str]:
        try:
            if first:
                yield first
            async for text in pieces:
                yield text
        except anthropic.APIError as err:
            # Too late for an HTTP error: the response has started. End the stream;
            # the page skips anything incomplete.
            log.error("Stream broke off: %s", err)
        finally:
            # Runs when the stream ends or the browser disconnects (student raised
            # a hand, new topic): closes the request to Claude so generation stops.
            await pieces.aclose()

    return rest()
