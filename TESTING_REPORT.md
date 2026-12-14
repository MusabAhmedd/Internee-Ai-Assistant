# Testing report

Date: 2026-11-21. Machine: Windows 11, Python 3.12.4, Docker Desktop with Compose v2.40.3.

All numbers below are from commands actually run in this session. No result is inferred.

## 1. Automated test suite

```sh
python -m pytest tests -q
```

**Result: 104 passed.**

| File | Tests | Coverage |
|---|---|---|
| `test_api.py` | 33 | chat sources, FAQ/RAG/dialogue routing, forms, feedback, admin review (feedback/FAQs/config/health), upload, CORS, headers, oversized body |
| `test_rag.py` | 18 | threshold, top-k, empty index, rebuild, citations, extractive, JSON repair, week ordering, grounding, fast mode |
| `test_security.py` | 15 | auth, rate limits, injection, PII redaction, secret-free health, filename safety |
| `test_project_assets.py` | 14 | Rasa config/domain/rules, `.env.example` secret scan, README, Dockerfile |
| `test_ingest.py` | 10 | md/txt/csv/pdf/docx, chunking, FAQ parsing, failures |
| `test_llm_provider.py` | 10 | OpenAI/Groq JSON parsing, repair, circuit breaker, settings resolution |
| `test_review_regressions.py` | 3 | routing regression, threshold defaults, connection reuse |
| `test_e2e_happy_path.py` | 1 | full happy path with fake router |

```sh
python -m ruff check .
```

**Result: All checks passed.**

## 2. Live provider smoke test

```sh
python scripts/live_smoke.py --provider
python scripts/live_smoke.py
```

**Result: PASS.**

- Provider: `groq`, model `openai/gpt-oss-20b`, configured `true`, available `true`.
- Direct completion returned a grounded JSON answer with a citation.
- Gateway smoke:
  - FAQ question -> `source=faq`, deadline answer.
  - Week 5 question -> `source=rag`, week-5 citation.
  - Unsupported question -> `source=fallback`, refusal + unanswered queue.
  - Feedback -> `204`.

## 3. RAG evaluation (50 questions)

```sh
python eval/run_rag_eval.py --sweep --delay 11
```

Configuration: Groq `openai/gpt-oss-20b`, local TF-IDF, threshold 0.2, top-k 4, 63 chunks.
The `--delay 11` is required for the free-tier 8,000 tokens/min limit.

| Metric | Value |
|---|---|
| Questions | 50 (40 answerable, 10 unanswerable) |
| Answer correctness (strict keyword) | **0.75** |
| Citation accuracy (expected doc cited) | **0.83** |
| Citation coverage | **1.00** |
| Correct-refusal rate | **1.00** |
| False-refusal rate | **0.125** |
| Retrieval recall@4 | **1.00** |
| Average latency | **600 ms** |

Manual review of the 10 keyword failures:

- Correct answers scored wrong by the keyword proxy: 5 (e.g. `80%` vs `80 percent`,
  `10%` vs `10 percent`, `6 weeks` phrased differently).
- Genuine false refusals: 2 (`The portal is not loading...`, `dedline kya hai week 2 ke liye`).
- The remaining failures are incomplete extractions (missing a secondary keyword) rather than
  wrong policy.

Artifacts: `docs/eval/rag_eval_report.md`, `docs/eval/rag_eval_results.json`,
`docs/eval/rag_threshold_sweep.json`.

## 4. Rasa evaluation

### NLU (held-out)

```sh
docker run --rm -v "$PWD/rasa:/app" --entrypoint rasa internee-rasa:test \
  test nlu --model /app/models/intern-assistant.tar.gz \
  --nlu /app/tests/nlu_test_data.yml --out /app/eval/nlu
```

- Accuracy: **0.845**
- Macro F1: **0.840**
- Support: 97 held-out utterances
- No intent below 0.8 in the latest report; several have support 3.

Artifact: `rasa/eval/nlu/intent_report.json`.

### Core (held-out stories)

```sh
docker run --rm -v "$PWD/rasa:/app" --entrypoint rasa internee-rasa:test \
  test core --model /app/models/intern-assistant.tar.gz \
  --stories /app/tests/test_stories.yml --out /app/eval/core
```

- Correct: **18 / 18**
- F1 / precision / accuracy: **1.000**

Artifact: `rasa/eval/core/`.

### End-to-end conversation

```sh
python scripts/rasa_conversation_test.py
```

**Result: PASS** against the Compose stack:

- Task form starts and asks for the week.
- Stipend question is answered without losing the form.
- Form resumes: `week 3` -> task name -> deliverable -> `zip` -> week-3 guidance.
- Certificate form: type -> period -> published rules + no-personal-records notice.
- `cancel` deactivates the form and the conversation continues.
- Human escalation is explicit.

Form summaries use `fast=true` (deterministic extractive RAG) so a slow or quota-limited Groq
cannot block the Rasa webhook; this was added after observing the final form turn hit the
gateway's 4 s Rasa timeout.

## 5. Docker verification

Commands and actual outcomes:

```sh
docker compose config                  # valid
docker build -f gateway/Dockerfile ... # built
docker build -f docker/rasa.Dockerfile ...
docker build -f docker/actions.Dockerfile ...
docker compose up -d --build
```

Observed:

- `internee-gateway`: `Up (healthy)`.
- `internee-rasa`: `Up (healthy)` after training + model load (~2–3 min).
- `internee-rasa-actions`: `Up (healthy)` after removing the `requests` dependency.
- `GET /health` -> `gateway: ok`, `rasa: ok`, `llm: ok`, index 63 chunks.
- `POST /api/chat` -> FAQ deadline answer, `source=faq`.
- `GET /demo` -> 200 with CSP; `GET /chat-widget.js` -> 200.
- `GET /admin/stats` without token -> **401**.
- `POST /api/chat` from inside the container and from the host both work.
- Admin review surfaces verified live: `/admin/feedback?rating=down`, `/admin/faqs`,
  `/admin/config`, `/admin/health` all return **200**; the FAQ delete route requires
  `?confirm=true` (unit tested).
- **Clean-start:** `docker compose down -v && docker compose up -d --build` deleted the
  model/index/SQLite volumes, retrained Rasa from scratch, rebuilt the index (63 chunks,
  24 FAQs), passed the E2E script, and preserved sessions across a gateway restart.

Rasa training inside the stack completed (80 epochs, model saved to the `rasa_models` volume).
The first `rasa-actions` container failed because `rasa/rasa-sdk:3.6.2` lacks `requests`; the
actions were rewritten to use `urllib.request` and the container became healthy.

## 6. Load test

```sh
python -m locust -f tests/load/locustfile.py --headless -u N -r N -t 20s \
  --host http://localhost:8000
```

Workload: FAQ question `When are task deadlines?` (no LLM cost) + `/health`.

| Users | Chat requests | Failures | p50 | p95 | Max | Throughput |
|---|---|---|---|---|---|---|
| 1 | 6 / 20 s | 0 | 1.6 s | 2.1 s | 2.1 s | ~0.3 req/s |
| 3 | 11 / 20 s | 0 | 3.9 s | 6.4 s | 6.4 s | ~0.55 req/s |
| 10 | 7 / 20 s | 0 | 9.1 s | 13.0 s | 13.3 s | ~0.35 req/s |

Interpretation:

- The single-process Rasa server is the bottleneck. Each chat performs `/model/parse` and
  `/webhooks/rest/webhook`; Rasa serializes CPU-bound inference, so latency grows with
  concurrency.
- The gateway does not retry Rasa calls and uses an 8 s timeout, so a saturated Rasa fails
  over to FAQ/RAG instead of hanging indefinitely. The timeout was raised from 4 s to 8 s
  after observing cold-start webhook calls exceed 4 s on a loaded host.
- No HTTP failures were recorded, but the throughput is not production-grade. Scale Rasa
  horizontally (multiple replicas + shared tracker/Postgres) or reduce per-request work.

## 7. What was not tested

- External penetration test, DAST, fuzzing.
- Dependency CVE scan (`pip-audit`, Trivy).
- Browser accessibility audit and screenshots.
- OpenAI live calls (no key).
- Long-duration soak test and multi-instance deployment.
- Clean-clone Docker on a different machine.
- Public cloud deployment, TLS, domain, managed Postgres.

## 8. How to reproduce

```sh
# unit
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
python -m ruff check .

# live provider (needs GROQ_API_KEY)
python scripts/live_smoke.py

# RAG evaluation (throttle for free-tier Groq)
python eval/run_rag_eval.py --sweep --delay 11

# stack
docker compose up -d --build
python scripts/rasa_conversation_test.py
python -m locust -f tests/load/locustfile.py --headless -u 10 -r 2 -t 20s --host http://localhost:8000
```