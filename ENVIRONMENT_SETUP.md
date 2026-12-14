# Environment setup

All configuration is read server-side from the process environment. `gateway/services/settings.py`
loads `.env` (without overriding variables already present in the environment). Nothing in this
file is sent to the browser.

> Never commit `.env`. It is git-ignored. `.env.example` contains placeholders only.

## 1. Provider selection

| Variable | Values | Default |
|---|---|---|
| `LLM_PROVIDER` | `auto`, `openai`, `groq`, `offline` | `auto` |
| `EMBED_PROVIDER` | `auto`, `openai`, `local-tfidf` | `auto` |

Resolution rules:

- `LLM_PROVIDER=auto`: OpenAI if `OPENAI_API_KEY` is set; otherwise Groq if `GROQ_API_KEY`
  is set; otherwise `offline`.
- `EMBED_PROVIDER=auto`: OpenAI if `OPENAI_API_KEY` is set; otherwise `local-tfidf`.
- Groq has no embeddings endpoint, so the supported combination is
  `LLM_PROVIDER=groq` + `EMBED_PROVIDER=local-tfidf`.
- `offline` uses deterministic extractive answers from retrieved chunks (no network).

## 2. Groq (configured and live-tested)

```ini
LLM_PROVIDER=groq
EMBED_PROVIDER=local-tfidf
GROQ_API_KEY=gsk_...
GROQ_CHAT_MODEL=openai/gpt-oss-20b
GROQ_BASE_URL=https://api.groq.com/openai/v1
GROQ_TIMEOUT_SECONDS=30
GROQ_MAX_RETRIES=3
```

Get a key at <https://console.groq.com/keys>. Free-tier limits observed on this account:
8,000 tokens/min and 200,000 tokens/day. The client sends `response_format=json_object` and
asks for a grounded answer with citations; invalid JSON is repaired once.

## 3. OpenAI (optional, not live-tested)

```ini
LLM_PROVIDER=openai
EMBED_PROVIDER=openai
OPENAI_API_KEY=sk-...
OPENAI_CHAT_MODEL=gpt-4o-mini
OPENAI_EMBED_MODEL=text-embedding-3-small
OPENAI_TIMEOUT_SECONDS=20
OPENAI_MAX_RETRIES=3
```

Switching to OpenAI embeddings changes the vector fingerprint; rebuild the index.

## 4. Secrets and tokens

```ini
ADMIN_TOKEN=<random 24-byte hex>
INTERNAL_TOKEN=<random 24-byte hex>
```

- `ADMIN_TOKEN` protects `/admin/*` via `X-Admin-Token`.
- `INTERNAL_TOKEN` protects `/internal/*` via `X-Internal-Token`.
- They must be different. If either is empty, its routes return
  `503 {"error":"admin_auth_not_configured"}` / `internal_auth_not_configured`.
- Rotate tokens by changing `.env` and restarting the gateway.

## 5. Service wiring

```ini
RASA_BASE_URL=http://rasa:5005          # Compose; localhost for local dev
GATEWAY_URL=http://gateway:8000         # action server -> gateway
RASA_TIMEOUT_SECONDS=8
RASA_ENABLED=true
INTENT_ROUTER=rasa                      # rasa | dialogflow
```

`INTENT_ROUTER=dialogflow` uses the optional adapter; it still needs the Dialogflow variables
below and a pre-minted OAuth2 access token (service-account JWT minting is not implemented).

## 6. Routing and retrieval

```ini
FAQ_INTENT_CONFIDENCE_THRESHOLD=0.8
FAQ_MATCH_THRESHOLD=0.8
RAG_TOP_K=4
CHUNK_SIZE=900
CHUNK_OVERLAP=150
# RAG_SIMILARITY_THRESHOLD=      # leave unset to use provider defaults
```

Provider defaults in `config/rag_config.json`: `local-tfidf` 0.2, `openai` 0.35. Setting
`RAG_SIMILARITY_THRESHOLD` overrides both.

## 7. Safety and HTTP

```ini
RATE_LIMIT_PER_MINUTE=30
RATE_LIMIT_BURST=10
MAX_MESSAGE_CHARS=1000
MAX_UPLOAD_BYTES=5242880
UPLOAD_EXTENSIONS=.md,.markdown,.txt,.pdf,.docx,.csv
LOG_PII=false
CORS_ALLOWED_ORIGINS=https://your-frontend.example
TRUST_PROXY=false
```

- `CORS_ALLOWED_ORIGINS` is a comma-separated exact-origin list. `*` is allowed only for
  local demos.
- `TRUST_PROXY=true` only when a reverse proxy you control sets `X-Forwarded-For`; otherwise
  clients can spoof their rate-limit identity.
- `LOG_PII=false` redacts obvious emails/phone numbers in logs; this is not compliance-grade.

## 8. Storage and UI

```ini
APP_ENV=development
PORT=8000
KNOWLEDGE_DIR=knowledge          # Docker: /knowledge
DATA_DIR=data                    # Docker: /data
INDEX_DIR=data/index             # Docker: /data/index
DB_PATH=data/chat.sqlite3        # Docker: /data/app.db
WIDGET_DIR=widget                # Docker: /widget
DEMO_MODE=true
ESCALATION_CONTACT=...
```

For local runs, leave the paths unset; the defaults are relative to the repository root.
Compose sets the container paths (`/knowledge`, `/data`, `/widget`).

`DEMO_MODE=true` labels replies as SAMPLE in the widget. Keep it `true` for this fictional
build; set `false` only if you replace the corpus with content you are entitled to publish.

## 9. Rasa container variables

Set in `docker-compose.yml`:

```ini
RASA_TRACKER_DB=/app/tracker/tracker.db
RASA_EVENT_DB=/app/tracker/events.db
ACTION_ENDPOINT_URL=http://rasa-actions:5055/webhook
```

The actions container needs `GATEWAY_URL` and `INTERNAL_TOKEN`.

## 10. Dialogflow (optional)

```ini
INTENT_ROUTER=dialogflow
DIALOGFLOW_PROJECT_ID=
DIALOGFLOW_ACCESS_TOKEN=
DIALOGFLOW_LANGUAGE_CODE=en
```

## 11. Security checklist for `.env`

- [ ] `GROQ_API_KEY` is in `.env`, never in `.env.example`, JavaScript or docs.
- [ ] `ADMIN_TOKEN` and `INTERNAL_TOKEN` are different random values.
- [ ] `.env` is git-ignored and not included in the Docker image (the Dockerfile only copies
      `gateway/`, `widget/`, `knowledge/`, `config/`).
- [ ] `CORS_ALLOWED_ORIGINS` lists exact origins.
- [ ] `TRUST_PROXY` is enabled only behind a trusted proxy.
- [ ] `DEMO_MODE=false` before using real content.