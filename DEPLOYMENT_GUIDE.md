# Deployment guide

## 1. Reference topology

| Service | Image | Port | Public? |
|---|---|---|---|
| `gateway` | `gateway/Dockerfile` (Python 3.13, non-root) | 8000 | Yes, behind a TLS proxy |
| `rasa` | `docker/rasa.Dockerfile` (rasa 3.6.21) | 5005 | No (Compose network; host loopback) |
| `rasa-actions` | `docker/actions.Dockerfile` (rasa-sdk 3.6.2) | 5055 | No |
| Volumes | `vectorstore` (/data), `rasa_models`, `tracker` | — | — |

Only the gateway should be reachable from the internet. Rasa and the action server must stay on
a private network.

## 2. Prerequisites

- Docker Engine / Desktop with Compose v2.
- At least 4 GB RAM available to Docker (Rasa training/inference is the largest consumer).
- A Groq API key (or OpenAI key if you choose that provider).
- A domain and TLS certificate for production, or a tunnel for a demo.

## 3. Configure

```sh
cp .env.example .env
```

Required:

```ini
GROQ_API_KEY=gsk_...
ADMIN_TOKEN=<random>
INTERNAL_TOKEN=<random>
CORS_ALLOWED_ORIGINS=https://assistant.example.com
TRUST_PROXY=true
```

Optional but recommended:

```ini
LLM_PROVIDER=groq
EMBED_PROVIDER=local-tfidf
GROQ_CHAT_MODEL=openai/gpt-oss-20b
RATE_LIMIT_PER_MINUTE=30
DEMO_MODE=false
ESCALATION_CONTACT=Internee.pk intern support, support@example.com
```

Generate tokens:

```sh
openssl rand -hex 24
```

`ADMIN_TOKEN` and `INTERNAL_TOKEN` must differ. The gateway refuses admin/internal routes when
they are empty.

## 4. Build and run

```sh
docker compose up -d --build
docker compose ps
```

First boot trains Rasa (~4 min) and ingests `knowledge/` into the vector volume. The gateway
reports `rasa: down` until Rasa is healthy, then automatically uses it.

Health:

```sh
curl -s http://localhost:8000/health
```

Expected: `{"gateway":"ok","rasa":"ok","llm":"ok",...}`.

Logs:

```sh
docker compose logs -f gateway
docker compose logs -f rasa
docker compose logs -f rasa-actions
```

Stop:

```sh
docker compose down          # keep data
docker compose down -v       # delete volumes (index, SQLite, tracker, model)
```

## 5. Reverse proxy and TLS

Example Caddy (`Caddyfile`):

```caddy
assistant.example.com {
    reverse_proxy 127.0.0.1:8000
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
    }
}
```

Example nginx:

```nginx
server {
    listen 443 ssl http2;
    server_name assistant.example.com;
    ssl_certificate     /etc/letsencrypt/live/assistant.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/assistant.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Set `TRUST_PROXY=true` only when the proxy sets `X-Forwarded-For` and is the only path to the
gateway. Otherwise clients can spoof their rate-limit key.

Publish only the proxy (80/443). Keep `8000` bound to loopback or a private network.

## 6. Embed the widget

```html
<script src="https://assistant.example.com/chat-widget.js"
        data-api-base="https://assistant.example.com"
        data-title="Intern Assistant" defer></script>
```

Set `CORS_ALLOWED_ORIGINS` to the exact page origin(s). Never put tokens in the page.

## 7. Persistence and backups

Volumes:

- `project3_vectorstore` -> `/data`: SQLite (`app.db`), index.
- `project3_rasa_models`: trained model.
- `project3_tracker`: Rasa tracker/events.

Back up SQLite and knowledge (the index is rebuildable):

```sh
docker compose stop gateway
docker run --rm -v project3_vectorstore:/data -v "$PWD/backup:/backup" alpine \
  sh -c "tar czf /backup/app-data.tgz -C /data ."
docker compose start gateway
```

Rebuild the index after changing embedding providers or after a bulk knowledge update:

```sh
curl -X POST https://assistant.example.com/admin/reindex \
  -H "X-Admin-Token: $ADMIN_TOKEN"
```

## 8. Scaling

- **Gateway:** stateless except SQLite/index; run one instance per volume. For multiple
  instances, move SQLite to Postgres and the index to shared storage, and use a distributed
  rate limiter (Redis).
- **Rasa:** CPU-bound and single-process in the reference deployment. Run 2–3 replicas behind
  a load balancer and give them a shared tracker (Postgres) or sticky sessions. Without shared
  state, a form can break when a later turn lands on another replica.
- **Action server:** stateless; scale independently.
- **Groq:** free-tier TPM/TPD limits apply. Cache FAQ answers and add a budget/rate limiter.

## 9. Environment/secrets management

- Local: `.env` (git-ignored).
- Docker Compose: `env_file: .env`.
- Production: inject secrets from your platform (Docker secrets, Kubernetes Secrets, AWS
  Secrets Manager, etc.). Do not bake them into images.
- Rotate `GROQ_API_KEY`, `ADMIN_TOKEN`, `INTERNAL_TOKEN` on a schedule and after any exposure.

## 10. Monitoring

- Health check: `GET /health` (use for readiness/liveness).
- Logs: gateway JSON-ish logs; Rasa logs in `docker compose logs`.
- Metrics to watch: request rate, p95 latency, Rasa 5xx/timeouts, Groq 429s, index freshness,
  SQLite size, unanswered-queue growth.
- Alert on: `rasa: down`, `llm: down` for > 5 min, repeated 429s, admin 401 spikes.

## 11. Release/rollback

1. Build and tag the gateway image with a version.
2. Run the stack, verify `/health` and the E2E script.
3. Switch traffic; keep the previous image tag for rollback.
4. Database migrations: none in this build; if you add them, back up before deploying.

## 12. Security checklist

- [ ] Groq/OpenAI keys only in the secret store.
- [ ] Distinct admin/internal tokens, rotated.
- [ ] Exact CORS origins.
- [ ] `TRUST_PROXY=true` only behind your proxy.
- [ ] TLS + HSTS.
- [ ] Rasa/action ports not published.
- [ ] `knowledge/` contains the owner-approved fictional SAMPLE corpus, labelled SAMPLE.
- [ ] Uploads restricted to admins; AV scanning if required.
- [ ] Retention/anonymization job for SQLite.
- [ ] `pip-audit` and container scan in CI.

## 13. Troubleshooting

| Symptom | Check |
|---|---|
| `rasa: down` | `docker compose logs rasa`; wait for "Rasa server is up and running"; model volume may be empty -> training. |
| `llm: down` | `GROQ_API_KEY`; provider health in `/health`; 429 quota. |
| Admin 503 | `ADMIN_TOKEN` unset. |
| 401 on admin | Wrong/missing `X-Admin-Token`. |
| Upload 413 | `MAX_UPLOAD_BYTES`. |
| Stale index after embedding change | Reindex via admin. |
| Chat is FAQ-only | Rasa down or `RASA_ENABLED=false`. |
| Slow chats under load | Single Rasa process; scale horizontally. |
| Port already allocated | Change host mappings for 8000/5005/5055. |