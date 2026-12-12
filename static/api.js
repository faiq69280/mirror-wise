// Talks to the FastAPI backend. The page never sees the API key or the prompts:
// it only sends a topic, or a question plus where the lesson is.
//
//   tutorApi.lesson(topic, { signal, onText, level, picture })   level: "beginner" | "intermediate";
//     picture: { media_type, data (base64) } or null
//   tutorApi.answer(context, { signal, onText })
//   tutorApi.related({ topic, level, plan })   -> { before: [{topic, note}], next: [...] } (empty lists on any problem)
//
// Both stream: onText({ text }) is called with the WHOLE reply so far each time
// more arrives, and the promise resolves with { text } at the end.

async function streamText(url, body, opts = {}) {
  let res;
  try {
    res = await fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
      signal: opts.signal,
    });
  } catch (err) {
    throw { code: err.name === "AbortError" ? "aborted" : "network", message: String(err) };
  }
  if (!res.ok) {
    let message = "Server error " + res.status;
    try { message = (await res.json()).detail || message; } catch (e) {}
    throw { code: res.status === 429 ? "rate_limited" : "error", status: res.status, message };
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let text = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    text += decoder.decode(value, { stream: true });
    if (opts.onText) opts.onText({ text });
  }
  return { text };
}

window.tutorApi = {
  lesson: (topic, opts) => streamText("/api/lesson", { topic, level: opts && opts.level, picture: (opts && opts.picture) || null }, opts),
  answer: (context, opts) => streamText("/api/answer", context, opts),
  related: async (body) => {
    try {
      const res = await fetch("/api/related", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      return res.ok ? await res.json() : { before: [], next: [] };
    } catch (e) { return { before: [], next: [] }; }
  },
};
