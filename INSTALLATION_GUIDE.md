# Installation guide

## 1. Prerequisites

| Tool | Version | Used for |
|---|---|---|
| Docker Desktop + Compose | 2.40+ tested | Reference deployment (gateway, Rasa, actions) |
| Python | 3.12 tested for the gateway | Local gateway/tests |
| Python | 3.10 required for Rasa 3.6 | Rasa training/tests outside Docker |
| Groq account | free tier | LLM generation (`GROQ_API_KEY`) |
| Git | any | Clone (no remote repository was created here) |

Rasa 3.6.21 declares Python `>=3.8,<3.11`; do not install it into a 3.12 environment. Use
the provided Docker image for Rasa.

## 2. Get the code and configure

```sh
cd path/to/project
cp .env.example .env
```

Edit `.env` (never commit it):

```ini
GROQ_API_KEY=gsk_your_key_here
ADMIN_TOKEN=<openssl rand -hex 24>
INTERNAL_TOKEN=<openssl rand -hex 24>
CORS_ALLOWED_ORIGINS=https://your-frontend.example
TRUST_PROXY=true          # only behind your own reverse proxy
```

Generate tokens:

```sh
openssl rand -hex 24
```

`ADMIN_TOKEN` and `INTERNAL_TOKEN` must be different. If either is empty, admin/internal
routes return `503` and refuse to serve.

## 3. Docker (recommended)

```sh
docker compose up --build
```

First boot:

1. Build `gateway` (Python 3.13, non-root).
2. Pull `rasa/rasa:3.6.21-full` (about 4.8 GB) and `rasa/rasa-sdk:3.6.2`.
3. Rasa trains a model into the `project3_rasa_models` volume (about 4 minutes).
4. The gateway ingests `knowledge/` into the `project3_vectorstore` volume.
5. Rasa becomes healthy; the gateway switches from FAQ-only to Rasa routing automatically.

Check:

```sh
docker compose ps
curl http://localhost:8000/health
```

Expected: `gateway: ok`, `rasa: ok`, `llm: ok`. Rasa may show `down` for the first few
minutes; that is expected while training.

Stop:

```sh
docker compose down          # keep volumes
docker compose down -v       # delete index, SQLite, tracker and model volumes
```

## 4. Local gateway only (no Docker)

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m gateway.services.ingest --knowledge knowledge --index data/index
python -m gateway.app
```

Open `http://127.0.0.1:8000/demo`.

Notes:

- The gateway uses `data/chat.sqlite3` and `data/index` by default.
- `RASA_BASE_URL=http://localhost:5005` in `.env`; if Rasa is not running, the gateway
  serves FAQ/RAG only.
- Windows PowerShell: set `$env:PYTHONIOENCODING="utf-8"` to avoid console encoding errors
  when printing generated text.

## 5. Rasa outside Docker (optional)

Requires Python 3.10:

```sh
python3.10 -m venv .venv-rasa
source .venv-rasa/bin/activate
pip install rasa==3.6.21
cd rasa
export RASA_TRACKER_DB=$PWD/tracker/tracker.db
export RASA_EVENT_DB=$PWD/tracker/events.db
export ACTION_ENDPOINT_URL=http://localhost:5055/webhook
rasa train --fixed-model-name intern-assistant
rasa run actions &
rasa run --enable-api --port 5005
```

The provided `rasa-entrypoint.sh` does this automatically in Docker.

## 6. Verify the installation

```sh
python -m pytest tests -q                 # 104 tests
python -m ruff check .                    # lint
python scripts/live_smoke.py              # real Groq call
python scripts/rasa_conversation_test.py  # requires the Compose stack
```

`scripts/live_smoke.py` expects a configured provider. It prints the provider health and a
grounded answer. `scripts/rasa_conversation_test.py` exercises the task form, topic switch,
certificate form, cancel and escalation.

## 7. Knowledge-base update (optional)

The bundled `knowledge/` is the owner-approved fictional SAMPLE corpus. No update is required
for the demo. If you later obtain material you are entitled to publish:

1. Put `.md`, `.pdf`, `.docx`, `.txt` or `.csv` files in `knowledge/`.
2. Remove or archive the `SAMPLE_*` files.
3. Reindex:

```sh
curl -X POST http://localhost:8000/admin/reindex \
  -H "X-Admin-Token: $ADMIN_TOKEN"
```

or use the dashboard's **Re-index** button, or upload with `POST /admin/upload`.

Changing `EMBED_PROVIDER` (for example `local-tfidf` -> `openai`) requires a reindex. The
manifest records the provider/model and refuses to serve a mismatched index.

## 8. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `/health` shows `rasa: down` | Rasa is still training/loading; wait for `docker compose logs rasa` to show "Rasa server is up and running". |
| Chat replies are SAMPLE and no Groq calls | `GROQ_API_KEY` missing/empty; provider is `offline`. Check `.env` and `/health`. |
| `429` on chat | Free-tier Groq TPM limit. Wait or upgrade; the gateway retries briefly then degrades. |
| Admin returns 503 | `ADMIN_TOKEN` not set. |
| Upload returns 413 | File exceeds `MAX_UPLOAD_BYTES` (5 MiB default). |
| Rasa/action port conflicts | They are bound to `127.0.0.1:5005`/`5055`; stop other services or change the mapping. |
| Model does not update after editing `rasa/` | The model volume persists. Retrain: `docker compose exec rasa rasa train --out /app/models --fixed-model-name intern-assistant --force`, then `docker compose restart rasa`. |
| `ModuleNotFoundError: requests` in actions | Fixed: actions use the standard library only. Rebuild `docker/actions.Dockerfile`. |