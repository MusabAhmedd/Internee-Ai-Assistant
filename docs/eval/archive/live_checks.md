# Local live checks (2026-11-21)

These checks used locally launched processes, not Docker, with the offline provider and SAMPLE fixtures. Commands used `curl` against localhost:8000 unless otherwise stated; they are not independent guarantees of deployed behavior.

- GET `/health`: gateway ok, rasa ok, llm down.
- POST `/api/chat` with `When is my task deadline?`: intent task_deadline, confidence 0.982, source faq.
- POST `/api/chat` with `certificate kab milega`: intent certificate_request, confidence 0.981, source faq.
- RAG sample question: source rag, confidence 0.5287, two SAMPLE document citations; unrelated question: source fallback.
- Feedback POST returned HTTP 204. GET `/admin/stats` showed feedback and unanswered counts.
- POST `/admin/unanswered/1/promote`, then ask the exact promoted question: source faq. The synthetic promoted answer was subsequently removed from the local database.
- POST `/internal/rag` with an internal token: source rag, two citations.
- Multi-turn task guide: first response immediately emitted a summary with week and deliverable `?`; subsequent turns did not continue the form. **FAIL**.
- Rasa NLU and core reports: see `rasa_nlu/` and `rasa_stories/`; limited story test is not a live form test.
- Locust command and full output: `locust.log` and `locust_stats.csv`; 34 HTTP 429 / 54 requests. **FAIL**.
