# Internee.pk AI Intern Assistant

A Rasa + Flask assistant for internship questions: Rasa owns dialogue and forms, a Flask
gateway owns curated FAQs and grounded RAG, and Groq (OpenAI-compatible) generates answers
when configured.

> **Content status:** the project owner has approved fictional **SAMPLE** content for this
> demonstration build (decision recorded 2026-11-21). Every document in `knowledge/` is
> fictional `SAMPLE_*` material and is labelled `SAMPLE` in the UI, citations and prompt.
> It is **not** a statement of Internee.pk policy and must not be presented as official.

## What works today (verified)

| Area | Status | Evidence |
|---|---|---|
| Flask API, FAQ, RAG, feedback, admin | Verified | 104 automated tests pass; Docker `/health` and `/api/chat` verified |
| Groq generation | Verified live | `scripts/live_smoke.py` -> `groq / openai/gpt-oss-20b`; JSON grounded answers |
| Local TF-IDF retrieval + FAISS/sparse persistence | Verified | 63 chunks indexed and reloaded; week-aware ordering |
| Rasa NLU | Trained and evaluated | `rasa test nlu` accuracy 0.845, macro F1 0.840 on held-out data |
| Rasa dialogue | Trained and evaluated | `rasa test core` 18/18 actions; forms verified end to end |
| Task form + topic switch | Verified end to end | `scripts/rasa_conversation_test.py` PASS (week -> stipend -> resume -> zip) |
| Certificate form | Verified end to end | completion certificate -> week/period -> published rules + no-records notice |
| Cancel / escalation / invalid input | Verified end to end | E2E script PASS |
| Docker Compose | Built and run | Gateway + Rasa + actions healthy; Rasa trained inside the stack |
| Admin dashboard + review | Implemented and unit tested | stats, unanswered, feedback review, FAQ list/delete, upload/reindex, health/config |

## Not verified / blocked

- **Content:** fictional SAMPLE corpus approved by the owner for this build; it is labelled
  SAMPLE and is not official Internee.pk policy.
- **OpenAI embeddings/generation:** not live-tested (Groq is the configured provider; Groq
  has no embeddings, so `EMBED_PROVIDER=local-tfidf` is the supported combination).
- **Rasa platform Pro / SSO:** out of scope and untested.
- **Distributed rate limiting, real authentication, PII retention policy:** not implemented.
- **Public deployment/TLS/domain:** not performed; no hosting account was authorized.
- **Browser accessibility audit/screenshots:** not automated here.

## Architecture

```mermaid
flowchart LR
    W[Chat widget] --> G[Flask gateway]
    G --> R[Rasa NLU + dialogue]
    R --> A[Action server]
    A -->|POST /internal/rag| G
    G --> F[(SQLite: messages, feedback, queue, FAQs)]
    G --> V[(FAISS / sparse index)]
    G --> Q[Groq chat completions]
    G --> K[knowledge/*.md, pdf, docx, csv]
```

Single authoritative response path:

1. **Rasa dialogue turns** (greetings, forms, cancel, human escalation) -> gateway returns
   Rasa's reply verbatim; the gateway does not add a second answer.
2. **High-confidence curated FAQ intent** (>= 0.8) -> gateway FAQ answer.
3. **Deterministic FAQ question match** -> gateway FAQ answer.
4. **Everything else** -> retrieve top-k chunks, generate a grounded answer with citations,
   or refuse and queue the question. The action server never contains policy text; it calls
   the gateway's internal RAG endpoint.

## Quick start (Docker)

```sh
cp .env.example .env
# Put your Groq key in .env (GROQ_API_KEY). Generate two different tokens:
#   openssl rand -hex 24
docker compose up --build
```

- Demo: <http://localhost:8000/demo>
- Dashboard: <http://localhost:8000/admin/dashboard>
- Health: <http://localhost:8000/health>
- Rasa API is bound to `127.0.0.1:5005` only.

Rasa trains on first boot (about 4 minutes on the tested machine). The gateway starts in
FAQ-only mode until Rasa is healthy, then uses it automatically.

Embed on another page:

```html
<script src="https://YOUR-GATEWAY/chat-widget.js"
        data-api-base="https://YOUR-GATEWAY"
        data-title="Intern Assistant" defer></script>
```

## Local development

```sh
python -m pip install -r requirements-dev.txt
python -m gateway.services.ingest --knowledge knowledge --index data/index
python -m gateway.app          # http://127.0.0.1:8000
python -m pytest tests -q
python -m ruff check .
python scripts/live_smoke.py   # real Groq call
python eval/run_rag_eval.py --sweep --delay 11   # free-tier Groq needs throttling
```

Rasa 3.6 requires Python 3.10; use Docker (`docker/rasa.Dockerfile`) or a 3.10 virtualenv.
With the stack running:

```sh
python scripts/rasa_conversation_test.py
```

## Configuration

See `.env.example` for every variable. Key points:

- `LLM_PROVIDER=auto|openai|groq|offline`; `EMBED_PROVIDER=auto|openai|local-tfidf`.
- Groq is the default when `GROQ_API_KEY` is set and no OpenAI key is present.
- `ADMIN_TOKEN` and `INTERNAL_TOKEN` must be different secrets; admin/internal routes refuse
  to start unauthenticated when they are empty.
- `RAG_SIMILARITY_THRESHOLD` defaults to 0.2 for local TF-IDF and 0.35 for OpenAI embeddings.
- `CORS_ALLOWED_ORIGINS` defaults to localhost only; `TRUST_PROXY=false` by default.
- `MAX_UPLOAD_BYTES` (5 MiB) and the extension allow-list guard `POST /admin/upload`.

## API

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/chat` | public | `session_id`, `message` -> reply, source, citations, buttons, message_id |
| POST | `/api/feedback` | public | `message_id`, `rating` (`up`/`down`), optional `comment` -> 204 |
| GET | `/health` | public | gateway/Rasa/LLM/index status (no secrets) |
| GET | `/` | public | health JSON |
| GET | `/chat-widget.js` | public | embeddable widget |
| GET | `/demo` | public | demo page |
| POST | `/admin/reindex` | `X-Admin-Token` | rebuild index + FAQs |
| POST | `/admin/upload` | `X-Admin-Token` | multipart `file`, optional `reindex`, `confirm` |
| GET | `/admin/stats` | `X-Admin-Token` | counters, top intents/questions, source breakdown |
| GET | `/admin/unanswered` | `X-Admin-Token` | open unanswered queue |
| GET | `/admin/feedback` | `X-Admin-Token` | feedback review (supports `?rating=down`) |
| GET | `/admin/faqs` | `X-Admin-Token` | list curated FAQs |
| DELETE | `/admin/faqs/<id>?confirm=true` | `X-Admin-Token` | delete a FAQ |
| GET | `/admin/config` | `X-Admin-Token` | non-secret configuration |
| GET | `/admin/health` | `X-Admin-Token` | component health for the dashboard |
| POST | `/admin/unanswered/<id>/promote` | `X-Admin-Token` | promote to curated FAQ |
| POST | `/internal/rag` | `X-Internal-Token` | gateway-only RAG for the action server |
| POST | `/internal/answer` | `X-Internal-Token` | gateway-only RAG alias |
| GET | `/admin/dashboard` | UI token | dashboard |

Full schemas: [`API_DOCUMENTATION.md`](API_DOCUMENTATION.md).

## Testing and evaluation (actual results)

- `pytest tests -q`: **104 passed** (unit, API, RAG, ingest, security, assets, regressions).
- `ruff check .`: **All checks passed**.
- Groq live smoke: **PASS** (`scripts/live_smoke.py`).
- RAG evaluation (50 questions, Groq `openai/gpt-oss-20b`, local TF-IDF):
  answer correctness **0.75** (strict keyword proxy), citation accuracy **0.83**,
  correct-refusal **1.00**, false-refusal **0.125**, recall@4 **1.00**,
  average latency **600 ms**. A manual review found several "failures" are correct answers
  whose wording differs from the expected keyword (e.g. `80%` vs `80 percent`).
- Rasa NLU held-out: accuracy **0.845**, macro F1 **0.840** (97 test utterances).
- Rasa core held-out: **18/18** action predictions, F1 1.000.
- Rasa end-to-end conversation: **PASS** (`scripts/rasa_conversation_test.py`).
- Docker: gateway image built; Compose stack healthy; Rasa model trained in-container.
- Load test: short 10-user run showed the single Rasa process is the bottleneck
  (p50 ~9.1 s for a full Rasa round-trip). See `TESTING_REPORT.md`; scale Rasa horizontally
  for production.

Artifacts: `docs/eval/rag_eval_report.md`, `docs/eval/rag_eval_results.json`,
`rasa/eval/nlu/intent_report.json`, `rasa/eval/core/`.

## Documentation

1. [COMPLETE_ARCHITECTURE.md](COMPLETE_ARCHITECTURE.md)
2. [API_DOCUMENTATION.md](API_DOCUMENTATION.md)
3. [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md)
4. [ENVIRONMENT_SETUP.md](ENVIRONMENT_SETUP.md)
5. [RAG_DOCUMENTATION.md](RAG_DOCUMENTATION.md)
6. [RASA_WORKFLOWS.md](RASA_WORKFLOWS.md)
7. [DATABASE_DOCUMENTATION.md](DATABASE_DOCUMENTATION.md)
8. [SECURITY_AUDIT.md](SECURITY_AUDIT.md)
9. [TESTING_REPORT.md](TESTING_REPORT.md)
10. [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md)
11. [FINAL_PROJECT_REPORT.md](FINAL_PROJECT_REPORT.md)
12. [PROJECT_PROGRESS.md](PROJECT_PROGRESS.md)

## Known limitations

- Content is fictional SAMPLE material by owner decision; it must not be presented as official.
- Free-tier Groq is limited to 8,000 tokens/min and 200,000 tokens/day. Bulk evaluation must
  be throttled (`--delay 11`) and interactive retries degrade after ~15 s rather than hanging.
- Single-process Rasa is the throughput bottleneck; rate limits are process-local.
- SQLite is suitable for a single gateway instance; use Postgres for multi-instance.
- Anonymous `session_id` values are not authentication. Add real auth before storing personal
  data or exposing admin functions publicly.