
![Screenshot](app/static/mirror-wise.PNG)

# Mirrorwise: FastAPI version
The live board tutor with a Python FastAPI backend. Claude writes each lesson and every pen
stroke; the browser speaks it, draws it, and handles raise-hand questions and resuming.

## Run it

You need Python 3.10+ and a Claude API key (https://platform.claude.com, API keys page).

```bash
cd live-board-tutor-fastapi
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export ANTHROPIC_API_KEY=your-key-here     # Windows PowerShell: $env:ANTHROPIC_API_KEY="your-key-here"
uvicorn app.main:app --reload
```

Open http://localhost:8000 in Chrome and pick a topic.

## Project layout

```
app/
  main.py      FastAPI app: the two API routes, plus serving the page
  schemas.py   Request shapes (FastAPI validates every request against these)
  prompts.py   The lesson prompt and the answer prompt
  llm.py       Streams text from Claude; model and effort settings
static/
  index.html   The tutor: board, pen engine, voice, player, raise hand and resume
  api.js       Calls the two API routes and reads their streams
```

## The two routes

| Route | Browser sends | Server streams back |
|---|---|---|
| `POST /api/lesson` | `{"topic": "..."}` | The lesson: an outline line, then one `{"step","say","draw"}` line per chunk |
| `POST /api/answer` | The question plus where the lesson is: outline, what's been said, the cut-off phrase, what's on the board | The answer in the same line format, ending with a `{"bridge": true, "say": "..."}` line |

Both stream plain text as Claude writes it, so the tutor starts talking within seconds.
If the browser disconnects (new topic, or a hand raised during an answer), the request to
Claude is cancelled, so you don't pay for text nobody sees.

## Settings (environment variables)

| Variable | Default | What it does |
|---|---|---|
| `ANTHROPIC_API_KEY` | required | Your Claude API key |
| `LESSON_MODEL` | `claude-sonnet-5-5` | Model that writes lessons. `claude-opus-5-5` gives richer lessons, slower |
| `LESSON_EFFORT` | `medium` | How much Claude thinks before writing a lesson: `low`, `medium`, `high` |
| `ANSWER_MODEL` | `claude-sonnet-5-5` | Model that answers questions |
| `ANSWER_EFFORT` | `low` | Kept low so answers start quickly |

## How a request flows

1. The page posts a topic to `/api/lesson`.
2. FastAPI checks it against `LessonRequest` (non-empty, at most 160 characters).
3. `prompts.lesson_prompt()` builds the prompt; `llm.open_stream()` starts a streaming call to Claude.
4. `open_stream` waits for the first piece of text, so a bad key or rate limit still returns a proper HTTP error.
5. `StreamingResponse` passes each piece of text to the browser as it arrives.
6. `api.js` reads the stream; the page turns each finished line into a chunk to speak and draw.

## Before you put this on the internet

- **Add login or rate limiting.** Anyone who can reach `/api/lesson` can spend your API credit.
  For example, require a signed-in user and allow N lessons per hour each.
- **Serve it over HTTPS** behind a host that supports streaming responses
  (Render, Railway, Fly.io and most VPS setups do; some proxies need buffering turned off).
- **Run with several workers** in production: `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2`.

## Next steps

1. **Real voice:** add `POST /api/speak` in `main.py` that calls your TTS provider and returns audio
   plus word timings; add a matching backend to the voice layer in `index.html`.
2. **Your course materials:** load them on the server and add them to `lesson_prompt()` and `answer_prompt()`.
3. **Saved lectures:** store generated lessons (and their audio) in a database and add
   `GET /api/lectures/{id}`; play those back instead of generating each time.
