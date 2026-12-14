# Final project report — Internee.pk AI Intern Assistant

Date: 2026-11-21

## 1. What was delivered

A working Rasa + Flask assistant with:

- Flask gateway: public chat/feedback, admin dashboard/APIs, internal RAG API, health.
- Rasa 3.6.21: 36 intents, entities, two forms, topic-switch-safe slot mappings, cancel,
  escalation, fallback, SQL tracker.
- RAG: PDF/DOCX/TXT/MD/CSV ingestion, 900/150 chunking, hashed TF-IDF or OpenAI embeddings,
  FAISS/sparse persistence, week-aware retrieval, grounded Groq/OpenAI generation, citations,
  lexical support check, refusal and unanswered queue.
- Groq as the configured provider (`openai/gpt-oss-20b`), live-tested.
- Admin document upload with extension/size/path/overwrite validation and reindex.
- Admin review surfaces: negative-feedback review, FAQ list/delete, non-secret config and
  component health.
- Security hardening: secret scrub, exact CORS, proxy-trust flag, headers/CSP, private Rasa
  ports, upload limits, constant-time token checks.
- 104 automated tests, RAG evaluation, Rasa NLU/core evaluation, end-to-end conversation test,
  Docker Compose build/run and load tests.
- Twelve documentation deliverables (this file included).

## 2. Audit findings and fixes

| Finding | Fix |
|---|---|
| Real-looking Groq key in `.env.example` | Removed; placeholders only; regression test added |
| Topic switching consumed a stipend question as `task_name` | `not_intent` guards on every slot mapping; form resumes after FAQ answer; verified E2E |
| Task form asked for the task name before the week | Reordered required slots: week -> task name -> deliverable |
| Certificate period answer (`6 weeks`) was classified as `internship_duration` | Removed that intent from `completion_week`'s `not_intent` guard; form now completes |
| No cancel path | Added `cancel` intent, rules for both forms, `utter_form_cancelled` |
| Invalid form answers were weak | Week normalization (`week three`, `3rd`), task-name question/week rejection, deliverable aliases |
| Week 3 question could retrieve week 4 | Week-aware over-fetch and re-ranking; same-week boost; verified |
| Groq 429 could block for minutes | Parse `Retry-After`, cap at 5 s, circuit breaker, no Rasa retry, 4 s Rasa timeout |
| Groq reasoning tokens truncated JSON | `max_tokens` raised to 1200 |
| Actions image missing `requests` | Rewritten to `urllib.request` (stdlib) |
| Rasa/action ports exposed, wildcard CORS, Rasa `--cors "*"` | Loopback bindings, removed wildcard CORS, exact-origin list |
| `X-Forwarded-For` trusted unconditionally | `TRUST_PROXY=false` by default |
| No admin upload | `POST /admin/upload` + dashboard UI |
| Unnecessary tracker GET per message | Removed; webhook response is sufficient |
| Static 413 message and 64 KB cap blocking uploads | Larger cap + JSON guard + dynamic message |
| Minimal security headers | Added nosniff, frame-options, permissions-policy, HSTS, CSP |
| NLU missed "I want to submit my task" | Added training examples; form now starts reliably |
| Stale eval sweep logic | Sweep only varies refusal threshold; note added; report regenerated |
| Form's final answer timed out the Rasa webhook when Groq was slow/quota-limited | `fast=true` internal RAG for form summaries; 429/401/403 fail fast; actions use stdlib HTTP |
| FAQ rule preempted a form slot ("zip", "6 weeks") | Slot-fill precedence rules + `active_loop: null` on the duration FAQ |
| `from_entity` mappings polluted other slots (task_name got "week") | Conditions added to every `from_entity` mapping |

## 3. Evidence

| Check | Result |
|---|---|
| `pytest tests -q` | **104 passed** |
| `ruff check .` | **All checks passed** |
| `scripts/live_smoke.py` | **PASS** (Groq live, FAQ/RAG/fallback) |
| `eval/run_rag_eval.py --sweep --delay 11` | 50 Q: correctness 0.75, citation acc 0.83, correct refusal 1.00, false refusal 0.125, recall@4 1.00, avg 600 ms |
| `rasa test nlu` | accuracy 0.845, macro F1 0.840 |
| `rasa test core` | 18/18, F1 1.000 |
| `scripts/rasa_conversation_test.py` | **PASS** (form, topic switch, certificate, cancel, escalation) |
| Admin review APIs | **200** live for `/admin/feedback`, `/admin/faqs`, `/admin/config`, `/admin/health`; FAQ delete requires `?confirm=true` |
| Clean-start Docker | `down -v` + `up --build` retrained Rasa, rebuilt 63 chunks/24 FAQs, E2E PASS, sessions persisted across a gateway restart |
| Form summaries | Fast extractive mode (`fast=true`) so a slow/limited LLM cannot block a Rasa webhook |
| Docker Compose | gateway/rasa/actions healthy; Rasa trained in-container; `/health`, `/api/chat`, `/demo`, `/chat-widget.js`, admin 401 verified |
| Load test (10 users, 20 s) | 7 chats, 0 failures, p50 9.1 s, p95 13.0 s; single Rasa process is the bottleneck |

Artifacts: `docs/eval/rag_eval_report.md`, `docs/eval/rag_eval_results.json`,
`docs/eval/rag_threshold_sweep.json`, `rasa/eval/nlu/`, `rasa/eval/core/`,
`TESTING_REPORT.md`, `PROJECT_PROGRESS.md`.

## 4. Configuration

`.env.example` documents every variable. The supported key-only Groq setup is:

```ini
LLM_PROVIDER=groq
EMBED_PROVIDER=local-tfidf
GROQ_API_KEY=<your key>
GROQ_CHAT_MODEL=openai/gpt-oss-20b
ADMIN_TOKEN=<random>
INTERNAL_TOKEN=<random>
CORS_ALLOWED_ORIGINS=https://your-frontend.example
TRUST_PROXY=true
```

The Groq key must be entered in `.env` only. `.env` is git-ignored and not copied into the
Docker image.

## 5. Deployment

Reference deployment:

```sh
cp .env.example .env
docker compose up -d --build
curl http://localhost:8000/health
```

Put a TLS reverse proxy in front of the gateway, keep Rasa/action ports private, and reindex
after any knowledge change. Full steps: `DEPLOYMENT_GUIDE.md`.

## 6. Remaining limitations / blockers

1. **Content is fictional by owner decision.** No official Internee.pk documents were supplied;
   the owner approved the `SAMPLE_*` corpus for this build (2026-11-21). It is labelled SAMPLE
   and must not be presented as official policy.
2. **No real escalation contact.** `ESCALATION_CONTACT` is placeholder wording.
3. **OpenAI path untested.** No OpenAI key was supplied. Groq is the tested provider.
4. **Single-process Rasa is slow under concurrency.** 10-user p50 ~5.7 s. Production needs
   multiple Rasa replicas + shared tracker/Postgres.
5. **SQLite and in-process rate limits are single-instance.**
6. **No real authN/authZ, retention policy, malware scanning, or dependency CVE scan.**
7. **NLU support is small for some classes** (3 held-out utterances); metrics are indicative.
8. **Public cloud deployment/TLS/domain not performed** (no hosting authorization).
9. **Browser accessibility/screenshots not automated.**
10. **Free-tier Groq limits** (8k TPM / 200k TPD) constrain bulk evaluation; throttle with
    `--delay 11`.

## 7. Honest assessment

**Score: 7.5 / 10** for the current scope.

- **Development-ready:** yes. The code runs locally and in Docker, tests pass, and the main
  flows are reproducible.
- **Demonstration-ready:** yes, with the caveat that all content is SAMPLE and the Groq
  free-tier quota can interrupt long demos.
- **Deployment-ready:** partially. The reference Compose deployment works, but production
  requires real secrets, authorized content, TLS, authentication, shared state, and scaling.
- **Production-ready:** **no.** The remaining blockers (official policies, real auth,
  retention, multi-instance scaling, security review) are not satisfied.

The assistant is a solid, tested demonstration build. It uses fictional SAMPLE content by the
owner's decision and must not be represented as speaking for Internee.pk. The operational gaps
above (real auth, retention, scaling, security review) still apply before production use.