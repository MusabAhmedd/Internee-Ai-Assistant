# API documentation

Base URL: `http://localhost:8000` (development) or `https://YOUR-GATEWAY` (production).

All request and response bodies are JSON unless noted. Unknown fields are rejected (`400`).
String lengths and patterns are enforced by Pydantic in `gateway/schemas.py`.

## Conventions

- **Public endpoints** need no auth: `/api/chat`, `/api/feedback`, `/health`, `/`, `/demo`,
  `/chat-widget.js`.
- **Admin endpoints** require `X-Admin-Token: <ADMIN_TOKEN>`. If `ADMIN_TOKEN` is unset they
  return `503 {"error":"admin_auth_not_configured"}`.
- **Internal endpoints** require `X-Internal-Token: <INTERNAL_TOKEN>`. They are for the action
  server only and must never be exposed publicly.
- Rate limit: `RATE_LIMIT_PER_MINUTE` (default 30) with `RATE_LIMIT_BURST` (default 10) per
  client. `429` includes `Retry-After`.
- Errors use `{"error": "<code>", "detail": "<human message>"}`.

## `POST /api/chat`

Request:

```json
{
  "session_id": "session-123",
  "message": "When are task deadlines?"
}
```

- `session_id`: 1–64 chars, `[A-Za-z0-9._:-]+`.
- `message`: 1–1000 chars, non-blank.

Response `200`:

```json
{
  "reply": "Weekly tasks are released every Monday at 09:00 PKT and the default deadline is the following Sunday at 23:59 PKT.",
  "source": "faq",
  "citations": [{"doc": "SAMPLE_faq.csv", "section": "When are task deadlines?"}],
  "confidence": 1.0,
  "buttons": [
    {"title": "Task deadlines", "payload": "What are the task deadlines?"},
    {"title": "Certificate", "payload": "How do I get my internship certificate?"},
    {"title": "Stipend policy", "payload": "What is the stipend policy?"}
  ],
  "message_id": "6f1c…",
  "session_id": "session-123",
  "intent": "task_deadline",
  "stage": "faq",
  "degraded": false,
  "sample_content": true,
  "latency_ms": 267
}
```

- `source`: `faq` (curated/FAQ path or Rasa dialogue), `rag` (grounded generation), or
  `fallback` (refusal).
- `stage`: `dialogue`, `form`, `faq`, `faq_match`, `rag`, `degraded_faq`, or `refusal`.
- `sample_content`: true when `DEMO_MODE=true` or the answer/citations come from `SAMPLE_*`.
- `degraded`: true when the LLM failed and an extractive answer was returned.
- `latency_ms`: server-side end-to-end time.

Errors: `400` validation, `413` body too large, `429` rate limit, `500` unexpected.

## `POST /api/feedback`

```json
{"message_id": "6f1c…", "rating": "up", "comment": "helpful"}
```

- `rating`: `up` | `down`.
- `comment`: optional, <= 500 chars.
- Returns `204 No Content` if the message exists and is an assistant message; `404` otherwise.

## `GET /health`

```json
{
  "gateway": "ok",
  "rasa": "ok",
  "llm": "ok",
  "detail": {
    "config": {"llm_provider": "groq", "embed_provider": "local-tfidf", "...": "..."},
    "gateway": {"index_chunks": 63, "index_ready": true, "index_stale": false, "router": "rasa"},
    "rasa": {"status": "ok", "url": "http://rasa:5005"},
    "llm": {"provider": "groq", "model": "openai/gpt-oss-20b", "configured": true, "available": true}
  }
}
```

No secrets are included. `rasa` may be `down` while the gateway still serves FAQ/RAG.

## `GET /`

Same as `/health` (liveness alias).

## `GET /chat-widget.js`

Returns the embeddable widget JavaScript (about 17 KB). Configure with data attributes:

```html
<script src="https://YOUR-GATEWAY/chat-widget.js"
        data-api-base="https://YOUR-GATEWAY"
        data-title="Intern Assistant"
        defer></script>
```

## `GET /demo`

HTML demo page. Served with a CSP that allows only same-origin scripts/styles plus inline
styles for the demo.

## Admin endpoints

### `POST /admin/reindex`

Headers: `X-Admin-Token`.

Rebuilds the index and curated FAQs from `knowledge/`.

Response `200`:

```json
{
  "documents": 6,
  "chunks": 63,
  "faqs": 26,
  "seconds": 1.2,
  "embed_provider": "local-tfidf",
  "index_ready": true
}
```

Errors: `401` missing token, `503` admin not configured, `400` ingest failed.

### `POST /admin/upload`

Multipart form data:

- `file` (required): `.md`, `.markdown`, `.txt`, `.pdf`, `.docx`, `.csv`.
- `reindex` (optional, default `true`): rebuild after upload.
- `confirm` (optional): required (`true`) to overwrite an existing file.

Limits: `MAX_UPLOAD_BYTES` (default 5 MiB). Filenames with `/` or `\` are rejected. The
resolved path must stay inside `knowledge/`.

Response `201`:

```json
{
  "stored": "policy.md",
  "bytes": 1234,
  "reindexed": true,
  "index": {"documents": 7, "chunks": 70, "faqs": 26, "seconds": 1.1, "embed_provider": "local-tfidf", "index_ready": true}
}
```

Errors: `400` unsupported/missing/invalid file, `409` file exists (send `confirm=true`),
`413` too large, `401` missing token.

### `GET /admin/stats`

```json
{
  "totals": {"sessions": 12, "messages": 40, "positive_feedback": 3, "negative_feedback": 1, "open_unanswered": 2},
  "top_intents": [{"intent": "task_deadline", "count": 5}],
  "top_questions": [{"question": "When are task deadlines?", "count": 3}],
  "sources": [{"source": "faq", "count": 30}, {"source": "rag", "count": 8}, {"source": "fallback", "count": 2}]
}
```

### `GET /admin/unanswered`

Returns open queue rows with `id`, `session_id`, `question`, `intent`, `confidence`,
`best_score`, `created_at`.

### `GET /admin/feedback`

Query: `rating=down|up` (optional), `limit` (default 100, max 500).

Returns feedback joined with the reviewed answer:

```json
{"items": [{"id": 1, "message_id": "…", "rating": "down", "comment": "…",
            "created_at": "…", "session_id": "…", "message_text": "…",
            "source": "rag", "intent": "task_deadline"}]}
```

### `GET /admin/faqs`

Returns all FAQ rows (`id`, `intent`, `question`, `answer`, `citations`, `keywords`,
`curated`, `created_at`).

### `DELETE /admin/faqs/<id>?confirm=true`

Permanently deletes one FAQ. Without `confirm=true` it returns `400 confirm_required`.
`404` if the id does not exist.

### `GET /admin/config`

Returns non-secret settings (provider names, thresholds, CORS origins, upload limits,
paths). No API keys or tokens are included.

### `GET /admin/health`

Returns `gateway`, `rasa`, `llm`, `index` and `config` for the dashboard. No secrets.

### `POST /admin/unanswered/<id>/promote`

```json
{"question": "Where do I submit?", "answer": "On the portal task page.", "keywords": "submit;upload"}
```

- `question` 3–500 chars; `answer` 3–2000 chars; `intent`/`keywords` optional.
- Returns `200` with the created FAQ. `404` if the queue row is already resolved.

### `GET /admin/dashboard`

HTML dashboard (token entered in the UI, sent as `X-Admin-Token`). Not an API.

## Internal endpoints

### `POST /internal/rag` and `POST /internal/answer`

Headers: `X-Internal-Token`.

```json
{"session_id": "rasa-…", "message": "What is the stipend policy?"}
```

Optional `fast: true` (used by Rasa form summaries): skip the LLM and return a deterministic
extractive answer so the form turn completes well inside the gateway's Rasa webhook timeout.
Default is `false`.

Response `200`:

```json
{
  "reply": "…grounded answer or refusal…",
  "citations": [{"doc": "SAMPLE_faq.csv", "section": "What is the stipend policy?"}],
  "confidence": 0.87,
  "grounded": true,
  "refused": false,
  "source": "rag",
  "degraded": false,
  "provider": "groq",
  "model": "openai/gpt-oss-20b",
  "latency_ms": 610
}
```

Errors: `401` missing token, `400` validation, `503` internal auth not configured.

## HTTP status summary

| Code | Meaning |
|---|---|
| 200 | Success |
| 201 | Upload stored |
| 204 | Feedback accepted |
| 400 | Validation / bad request / ingest failure |
| 401 | Missing/invalid admin or internal token |
| 404 | Unknown message or resolved queue row |
| 409 | Upload target exists (confirm required) |
| 413 | Body too large |
| 429 | Rate limited (see `Retry-After`) |
| 500 | Unexpected server error (generic JSON) |
| 503 | Admin/internal auth not configured |