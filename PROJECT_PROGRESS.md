# PROJECT PROGRESS — Internee.pk AI Intern Assistant

Last updated: 2026-11-21 (implementation and verification pass complete)

## 1. Status

| Phase | Status |
|---|---|
| 1. Audit | Complete |
| 2. Architecture | Complete; single response path documented |
| 3. Flask backend | Complete; upload, admin, internal, health, errors, headers |
| 4. Rasa | Trained; 36 intents; forms, topic switching, cancel, escalation verified |
| 5. RAG | Complete; week-aware retrieval, grounding guard, refusal, Groq live |
| 6. Knowledge base | Fictional SAMPLE corpus approved by owner (2026-11-21) |
| 7. Frontend widget | Works in the demo and Docker; browser a11y not automated |
| 8. Admin dashboard | Complete; stats, queue, promote, reindex, upload, feedback review, FAQ list/delete, health/config |
| 9. Database | SQLite schema, WAL, per-thread connections, persistence |
| 10. Security | Hardened; residual risks documented |
| 11. Docker | Built and run; clean-start (down -v) retrained/rebuild verified; E2E PASS |
| 12. Testing | 104 pytest tests, ruff clean, RAG/Rasa/E2E/load run |
| 13. Documentation | 12 deliverables + this file |

## 2. Actual results

- `python -m pytest tests -q`: **104 passed**
- `python -m ruff check .`: **All checks passed**
- `python scripts/live_smoke.py`: **PASS** (Groq `openai/gpt-oss-20b`)
- `python eval/run_rag_eval.py --sweep --delay 11`: 50 Q, correctness 0.75 (strict keyword),
  citation accuracy 0.83, correct refusal 1.00, false refusal 0.125, recall@4 1.00, 600 ms avg
- `rasa test nlu`: accuracy 0.845, macro F1 0.840
- `rasa test core`: 18/18, F1 1.000
- `python scripts/rasa_conversation_test.py`: **PASS** (task form, topic switch, certificate,
  cancel, escalation; fast form summaries)
- Docker: gateway/rasa/actions healthy; `/health`, `/api/chat`, `/demo`, `/chat-widget.js`,
  admin 401 verified
- Load: 1 user p50 1.6 s; 3 users p50 3.9 s; 10 users p50 9.1 s, 0 failures; single Rasa
  process is the bottleneck

## 3. Files changed

- Config/deploy: `.env.example`, `.env` (local), `docker-compose.yml`,
  `docker/rasa-entrypoint.sh`, `docker/actions.Dockerfile`
- Gateway: `gateway/app.py`, `routes/chat.py`, `routes/admin.py`, `routes/internal.py`,
  `dashboard.html`, `schemas.py`, `services/settings.py`, `services/store.py`, `llm.py`,
  `rag.py`, `rasa_client.py`, `chat_service.py`, `normalization.py`
- Rasa: `domain.yml`, `actions/actions.py`, `data/nlu.yml`, `data/rules.yml`,
  `tests/nlu_test_data.yml`
- RAG config/eval: `config/rag_config.json`, `eval/run_rag_eval.py`
- Tests/scripts: `tests/conftest.py`, `test_api.py`, `test_rag.py`, `test_llm_provider.py`,
  `test_review_regressions.py`, `test_project_assets.py`, `tests/load/locustfile.py`,
  `scripts/live_smoke.py`, `scripts/rasa_conversation_test.py`
- Docs: `README.md`, `docs/KNOWN_GAPS.md`, `docs/ASSUMPTIONS.md`, and the 12 deliverables.

## 4. Bugs fixed

1. Groq key leaked in `.env.example`.
2. Topic switching consumed FAQ questions as form slots.
3. Task form order (task name before week).
4. Certificate period classified as duration, breaking the form.
5. No cancel intent/rules.
6. Weak week/deliverable/task-name validation.
7. Week-insensitive retrieval.
8. Groq 429/TPD hangs and JSON truncation.
9. Actions image missing `requests`.
10. Rasa/action ports exposed, wildcard CORS, `--cors "*"`.
11. Unconditional `X-Forwarded-For` trust.
12. No admin upload; 64 KB cap; static 413.
13. Missing security headers.
14. NLU missing "I want to submit my task".
15. Unnecessary tracker GET per message.
16. Stale threshold-sweep logic.
17. `from_entity` slot mappings polluted other slots (task_name captured "week").
18. FAQ rules preempted the active form for short answers ("zip", "6 weeks").
19. Form summaries timed out the Rasa webhook on a slow/limited LLM; added fast extractive
    internal RAG and fail-fast 429/401/403 handling.
20. Admin lacked negative-feedback review, FAQ list/delete, config and health endpoints.
21. Escalation copy used an inline "(SAMPLE contact - set ...)" suffix; now a single fictional
    SAMPLE contact is configured in `.env`.

## 5. Blockers / information needed from the project owner

1. **Official Internee.pk policy documents** — *resolved by owner decision (2026-11-21): use
   the fictional `SAMPLE_*` corpus for this build. No further content is required for the demo.*
2. **Real escalation contact** — email/portal URL/phone to use in refusal/escalation messages.
3. **Confirmation of allowed frontend origin(s)** for CORS.
4. **Hosting decision** — domain, TLS, platform, and whether a paid Groq tier is approved.
5. **Whether real user data may be stored** and for how long (retention policy).

## 6. Next actions

- Keep the fictional SAMPLE content labelled as SAMPLE; do not present it as official policy.
- Set the real escalation contact and CORS origin.
- Add real authentication and a retention job before any public/personal-data use.
- Scale Rasa horizontally if concurrency matters.
- Run `pip-audit`/container scan and a browser accessibility pass before release.

## 7. Notes

- The Groq free tier is limited to 8,000 tokens/min and 200,000 tokens/day. A full 50-question
  evaluation with `--delay 11` was completed once; later runs hit the daily quota. Re-run after
  the quota window resets.
- Do not commit `.env`; it contains the real Groq key.