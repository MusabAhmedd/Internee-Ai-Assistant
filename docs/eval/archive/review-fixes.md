# Review fixes — local verification

- Changed `rasa/endpoints.yml` tracker type from unsupported `SQLiteTrackerStore` to Rasa 3.6's `SQL` with sqlite dialect. Inspected `_create_from_endpoint_config` in the installed Rasa source. After restarting locally, sent a synthetic chat and verified 8 events for `tracker-review-test` in the configured SQLite tracker. Restart persistence and container volume behavior NOT RUN.
- Removed the independent hardcoded submission checklist from the Rasa summary action. A direct REST test returned text from offline retrieval and cited SAMPLE documents; the form still skipped its questions. This is not a form acceptance pass.
- Removed the conflicting `RAG_SIMILARITY_THRESHOLD=0.35` from `.env.example`; regression test verifies local provider resolves to 0.2. OpenAI threshold remains unevaluated.
- `.venv-gw/bin/python -m pytest tests -q`: 81 tests passed, output in `pytest-review-fixes.txt`. `ruff check .` and `ruff format --check .` passed.
- Conversation-routing ownership, duplicate calls, multi-turn forms and security remain open; see `docs/KNOWN_GAPS.md`. No new OpenAI, cross-validation, Docker or browser tests were run.

## Conversation-routing iteration

- Root cause of the original immediate form summary was a null NLG callback in `rasa/endpoints.yml`: Rasa threw `AttributeError` while generating the first form prompt. Removed the callback, added conditional slot mappings, retrained the model and re-ran local gateway → Rasa → actions → internal RAG checks.
- `review_live_flows.log` records task and certificate happy paths, invalid week retry, greeting, goodbye and human interruption. One task answer mixed week 3 and week 4 retrieved passages, so it is not a clean grounding pass. The stipend topic switch was consumed as a task answer: FAIL. Initial certificate phrasing also produced a fallback instead of starting the form.
- Ordinary Rasa FAQ actions now signal gateway knowledge routing rather than calling internal RAG, avoiding the known redundant generation. Rasa form responses are forwarded while a loop was active at the start of a turn, with citations passed in custom payloads. Low-confidence fallback outside a form is still gateway retrieval, not Rasa's two-stage fallback.
- Rasa logs show interpolation errors for structured quick-reply payloads; one ZIP button payload was tested through `/api/chat` successfully, but full browser button testing is NOT RUN.
- Local rapid-turn probes used synthetic `X-Forwarded-For` values to avoid the existing IP-based limiter. That header is client-controlled in current code: this demonstrates the documented security issue, not legitimate load behavior.
- Latest `python -m pytest tests -q` output is `pytest-review-routing.txt` (83 passed); Ruff check and format check passed. These are gateway tests with fakes, not proof that all live flows work.
