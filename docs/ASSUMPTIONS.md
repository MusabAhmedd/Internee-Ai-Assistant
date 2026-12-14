# Assumptions

These are the assumptions behind the current build. Change them explicitly if they are wrong.

1. **Provider:** Groq is the intended LLM provider. The configured model is
   `openai/gpt-oss-20b` via `https://api.groq.com/openai/v1`. Groq has no embeddings, so
   `EMBED_PROVIDER=local-tfidf` is the supported default. OpenAI remains optional and untested.
2. **Content:** no official Internee.pk documents were supplied. The project owner approved
   the fictional `knowledge/SAMPLE_*` corpus for this build (2026-11-21). It is labelled
   SAMPLE and is not official policy.
3. **Deployment shape:** one Flask gateway, one Rasa server, one action server, SQLite and a
   local FAISS/sparse index. Docker Compose is the reference deployment. A reverse proxy with
   TLS is expected in production.
4. **Trust boundary:** only the gateway is public. Rasa and the action server are private and
   reachable only on the Compose network; their host ports are bound to loopback.
5. **Authentication:** admin access is a shared bearer token in `X-Admin-Token`; internal
   service calls use a different token in `X-Internal-Token`. Anonymous chat sessions are
   identified by a client-supplied `session_id` and are **not** authenticated.
6. **Knowledge updates:** an administrator either replaces files in the mounted `knowledge/`
   directory and calls `POST /admin/reindex`, or uploads through `POST /admin/upload`.
7. **Retrieval:** local hashed TF-IDF, cosine similarity, top-k = 4, threshold 0.2; week-aware
   re-ranking boosts explicit same-week sections. OpenAI embeddings would require a reindex.
8. **Latency/cost:** free-tier Groq limits (8k TPM / 200k TPD) apply. Bulk evaluation is
   throttled; a chat request degrades after a short retry budget rather than hanging.
9. **Retention:** messages, feedback and unanswered questions are stored in SQLite for the
   admin dashboard. No automatic deletion policy is implemented; deployers must add one.
10. **PII:** logs redact obvious emails/phone numbers, but this is not a compliance-grade
    redaction or retention policy.

If any assumption is wrong, update `.env`, `knowledge/`, or the relevant module before
relying on the result.