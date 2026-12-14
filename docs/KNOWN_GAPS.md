# Known gaps and residual risks

This file lists what is still **not** verified or implemented. Fixed items are recorded in
`FINAL_PROJECT_REPORT.md`.

## Content / business notes

- **Content is fictional by owner decision.** No official Internee.pk documents were supplied;
  the owner approved the `SAMPLE_*` corpus for this build (2026-11-21). Every document is
  labelled SAMPLE in the UI, citations and prompt. It is **not** official policy and must not
  be presented as such.
- **No real escalation contact.** `ESCALATION_CONTACT` is placeholder wording; set the real
  email/portal/phone in `.env` before a public demo.
- **No real personal-record integration.** The assistant explicitly refuses to confirm an
  individual's certificate or payment status; it only returns published rules.

## Provider

- **Groq** is the configured and live-tested provider (`openai/gpt-oss-20b`, OpenAI-compatible).
  Free tier: 8,000 tokens/min and 200,000 tokens/day. Bulk evaluation must be throttled
  (`eval/run_rag_eval.py --delay 11`); long 429 stalls degrade instead of blocking a chat.
- **OpenAI** code exists (chat + embeddings) but was **not live-tested**: no OpenAI key was
  supplied. The OpenAI similarity threshold (0.35) is therefore unvalidated.
- **Local TF-IDF** is the embedding provider used with Groq because Groq has no embeddings.
  The index fingerprint includes the provider/model; switch providers and reindex.

## Dialogue

- Rasa **two-stage fallback** is deliberately **not** forwarded by the gateway outside active
  forms. Unknown questions go to gateway RAG/refusal so they reach the unanswered queue. This
  is a routing choice, not a Rasa bug; it means Rasa's "can you rephrase?" text is replaced by
  the gateway refusal message.
- Form slot filling uses `from_text` with `not_intent` guards. A short free-text answer can
  still be captured and then rejected by validation (for example `feature build` while the
  deliverable is requested). The user sees a validation message and the form re-prompts.
- Topic switching, cancellation, resumption and invalid input were verified end to end
  (`scripts/rasa_conversation_test.py`), but only on the sample flows and one model training
  run. Cross-validation of dialogue policies beyond `rasa test core` is not performed.
- NLU held-out accuracy 0.835 / macro F1 0.819; no intent is below 0.8 in the latest report,
  but some classes have support 3 and are not statistically strong.
- Quick-reply payloads are static text; they are not Rasa buttons in every context. The
  dashboard and widget use them as plain messages.

## Retrieval / grounding

- Retrieval is lexical (hashed TF-IDF) in the tested configuration. Week-aware re-ranking
  prefers same-week sections, but a weak lexical match can still be missed (two false refusals
  in the 50-question set: "The portal is not loading..." and a Roman-Urdu typo).
- Grounding is prompt-based plus a lenient lexical overlap guard and explicit refusal-marker
  detection. It is not entailment verification. A fluent unsupported answer that reuses one
  context word could pass. Never treat a citation as claim-level proof.
- The 50-question keyword evaluation is a lower bound: manual review found correct answers
  scored wrong because they wrote `80%` instead of `80 percent`, etc.
- The index fingerprint includes the provider/model; switch providers and reindex.
- Rebuilding the index re-syncs CSV FAQ rows (`curated=1`). Promoted FAQs (`curated=0`) are
  **not** removed, so a promoted FAQ can remain after its source document is deleted. FAQ
  deletion is available in the dashboard and `DELETE /admin/faqs/<id>?confirm=true`.

## Security / operations

- Anonymous `session_id` is not authentication. Anyone who knows a session id can continue it.
- Admin auth is a single shared token (`X-Admin-Token`); there are no user accounts, RBAC,
  password hashing or audit trail.
- Internal routes use `X-Internal-Token`; the action server must be on a private network.
- Rate limiting is in-process and per gateway instance; it is not distributed.
- SQLite is single-instance. Multi-instance deployment needs Postgres (or similar) and a
  shared tracker store.
- Uploads are extension/size/path validated and overwrite-protected, but **not malware-scanned**.
  Only an administrator with the token can upload.
- CORS defaults to localhost. `TRUST_PROXY=false`; only enable it behind a proxy you control.
- No CSRF protection is needed for the token-header admin API, but the dashboard stores the
  token in `sessionStorage`; use a proper auth flow before public exposure.
- TLS, domain, WAF, DDoS protection and secrets management are deployment responsibilities.

## Not run

- Public cloud deployment, domain, TLS, managed Postgres, monitoring/alerting.
- Real browser accessibility audit and screenshots.
- Clean-clone Docker on another machine (this machine built and ran the stack; image layers
  and volumes were local).
- Long-duration soak test, multi-instance load test, Rasa horizontal scaling.
- Dialogflow adapter live test and service-account JWT grant.
- Rasa Pro / SSO.
- GitHub Actions CI (config exists; no remote repository was created).

## Data

- `data/` and `logs/` may contain test conversations/usage from this build. They are
  git-ignored but should be cleared before packaging a deliverable.
- Do not commit `.env` or any real Groq key.