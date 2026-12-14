# Complete architecture

## 1. Component map

| Component | Location | Responsibility |
|---|---|---|
| Web widget | `widget/chat-widget.js` | One-script embed; posts to `/api/chat`, renders replies/citations/buttons, feedback. No secrets. |
| Demo page | `widget/demo.html`, served at `/demo` | Local test harness; configurable `data-api-base`. |
| Flask gateway | `gateway/app.py`, `gateway/routes/` | Public API, routing, FAQ, RAG orchestration, feedback, admin, internal service API. |
| Chat service | `gateway/services/chat_service.py` | Single routing decision per message (dialogue vs FAQ vs RAG). |
| Rasa client | `gateway/services/rasa_client.py` | Calls `/model/parse` and `/webhooks/rest/webhook`; no policy logic. |
| Rasa server | `rasa/`, `docker/rasa.Dockerfile` | NLU (DIET + sparse features), rules, stories, forms, fallback. |
| Action server | `rasa/actions/actions.py` | Form validation, RAG lookup via gateway internal API, escalation. |
| RAG engine | `gateway/services/rag.py` | Retrieve, grade, generate, ground, cite or refuse. |
| Embeddings | `gateway/services/embeddings.py` | OpenAI embeddings or deterministic hashed TF-IDF. |
| LLM client | `gateway/services/llm.py` | OpenAI, Groq (OpenAI-compatible) or offline extractive. |
| Ingestion | `gateway/services/ingest.py` | Parse PDF/DOCX/TXT/MD/CSV, chunk, fingerprint, write FAISS/sparse. |
| Store | `gateway/services/store.py` | SQLite messages, feedback, unanswered queue, FAQs, rate limits. |
| Admin UI | `gateway/dashboard.html` | Token-gated dashboard: stats, queue, promote, reindex, upload. |
| Evaluation | `eval/run_rag_eval.py`, `rasa/tests/` | RAG metrics, held-out NLU/core, conversation test. |

## 2. Request flow

```mermaid
sequenceDiagram
    participant U as User
    participant W as Widget
    participant G as Gateway
    participant R as Rasa
    participant A as Action server
    participant V as Index
    participant L as Groq

    U->>W: message
    W->>G: POST /api/chat {session_id, message}
    G->>G: sanitize + rate limit + save user message
    G->>R: POST /model/parse
    R-->>G: intent, confidence, entities
    G->>R: POST /webhooks/rest/webhook
    R->>A: action (form validation / rag lookup)
    A->>G: POST /internal/rag {session_id, message}
    G->>V: retrieve top-k
    V-->>G: chunks
    G->>L: grounded JSON generation
    L-->>G: answer + citations + grounded flag
    G-->>A: reply + citations
    A-->>R: events / dispatcher message
    R-->>G: bot messages + buttons
    G-->>W: ChatResponse
    W-->>U: rendered answer, citations, buttons
```

## 3. Routing decision (one authoritative path)

`ChatService._decide` evaluates, in order:

1. **Dialogue turn** — Rasa returned bot text and the intent is a control/form intent
   (`greet`, `goodbye`, `thank_you`, `bot_challenge`, `contact_human`,
   `task_submission_guide`, `certificate_query`, or a slot-fill intent such as
   `inform_task`/`inform_deliverable`/`inform_certificate`), or the text looks like a form
   prompt. The gateway returns Rasa's text verbatim and adds no second answer.
2. **Curated FAQ by intent** — confidence >= `FAQ_INTENT_CONFIDENCE_THRESHOLD` (0.8) and an
   FAQ row exists for the intent.
3. **Deterministic FAQ match** — question/keyword lexical overlap >= `FAQ_MATCH_THRESHOLD`.
4. **RAG** — retrieve top-k, refuse if no candidate meets the threshold or the answer is not
   grounded, otherwise generate a cited answer.
5. **Fallback/refusal** — standard refusal message, escalation contact, and an entry in the
   unanswered queue.

The action server contains **no policy text**. It calls `POST /internal/rag` (or
`/internal/answer`) so there is exactly one grounded source of truth.

## 4. Dialogue ownership

- Rasa owns: intents, entities, conversation state, forms, validation, cancel, fallback,
  small talk, escalation handoff.
- Gateway owns: FAQ answers, retrieval, generation, citations, refusal, unanswered queue,
  admin.
- If Rasa is down, the gateway continues in FAQ/RAG mode; if the index is missing, it ingests
  on first boot; if the LLM is unavailable, it degrades to an extractive answer or FAQ.

## 5. Data stores

- **SQLite** (`DB_PATH`, default `data/chat.sqlite3`): sessions, messages, feedback,
  unanswered questions, FAQs, rate-limit counters. WAL mode.
- **FAISS or sparse index** (`INDEX_DIR`, default `data/index`): `faiss.index` or
  `vectors.npz`, `chunks.jsonl`, `manifest.json` with a provider/model fingerprint.
- **Rasa tracker store** (`RASA_TRACKER_DB`): SQL tracker (`tracker/tracker.db`) with a
  fallback in-memory store.
- **Knowledge** (`KNOWLEDGE_DIR`, default `knowledge/`): source documents; read-only in
  Compose except for admin upload.

## 6. Deployment topology

```mermaid
flowchart TB
    Internet --> Proxy[TLS reverse proxy]
    Proxy --> GW[gateway:8000]
    GW --- RS[(Rasa:5005 private)]
    GW --- AS[(actions:5055 private)]
    GW --- DB[(SQLite /data)]
    GW --- IDX[(index /data/index)]
    GW --- KB[/knowledge/]
    GW --> Groq[(api.groq.com)]
```

- Only the gateway is published (`8000`).
- Rasa and action ports are bound to `127.0.0.1` on the host and reachable internally by
  Compose DNS.
- `/health` is the readiness probe. Rasa trains on first boot; the gateway serves FAQ-only
  until Rasa is healthy, then automatically uses it.

## 7. Failure modes

| Failure | Behaviour |
|---|---|
| Rasa unreachable | `router.available=False`; FAQ/RAG path answers; `/health` reports `rasa: down`. |
| Action server down | Rasa form action fails; gateway still answers FAQ/RAG. |
| Groq/OpenAI 429/5xx | Short bounded retry; then offline extractive answer with the `degraded` flag. |
| Index missing/corrupt | Rebuild on first boot; if still broken, FAQ-only. |
| SQLite locked | WAL + short busy timeout; a failed write is logged, not fatal. |
| Admin token unset | Admin routes return 503 (`admin_auth_not_configured`) and refuse to serve. |

## 8. Scaling notes

- The gateway is stateless except for SQLite and the index volume; run one instance per
  volume, or move SQLite to Postgres and the index to shared storage.
- Rasa is CPU-bound during inference. The single-process reference deployment serializes
  requests; run multiple Rasa replicas behind a load balancer for production throughput.
- Rate limits are per process. Use a shared limiter (Redis) if you run multiple gateways.