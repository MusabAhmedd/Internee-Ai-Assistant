# Security audit

Scope: the code and configuration in this repository as of 2026-11-21. This is a
developer self-review plus targeted tests, **not** an external penetration test.

## 1. Findings fixed during this pass

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | High | A real-looking `GROQ_API_KEY` was committed in `.env.example` alongside `.env`. | Removed from `.env.example` (placeholders only); `.env` remains git-ignored; test `test_project_assets.py` now fails if `gsk_`/`sk-` appears in the example. |
| 2 | High | Rasa and action-server ports were published on all host interfaces; Rasa ran with `--cors "*"`. | Compose binds both to `127.0.0.1`; `--cors "*"` removed. Only the gateway is published. |
| 3 | High | `X-Forwarded-For` was trusted unconditionally, so clients could spoof rate-limit identity. | New `TRUST_PROXY` (default `false`); forwarded IPs are used only when explicitly enabled. |
| 4 | Medium | Wildcard CORS (`*`) was the default. | `CORS_ALLOWED_ORIGINS` defaults to localhost; exact-origin echo; `Vary: Origin`. |
| 5 | Medium | No admin document upload; operators had to edit the filesystem. | `POST /admin/upload` with extension allow-list, size cap, sanitized basename, path-traversal rejection and overwrite confirmation. |
| 6 | Medium | Global 64 KB body limit blocked any future upload; error messages were static. | Body limit raised to `MAX_UPLOAD_BYTES`; JSON bodies still capped at 64 KB; 413 handler reports the configured limit. |
| 7 | Medium | Security headers were minimal. | Added `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy`, HSTS when TLS, and a CSP for HTML pages. |
| 8 | Medium | Rasa client made an unnecessary tracker GET on every message (extra attack surface and latency). | Removed; routing uses the webhook response. |
| 9 | Low | Groq retries could sleep for minutes on a 429, blocking an interactive request. | Retry hint capped at 5 s; circuit breaker opens after 3 failures. |
| 10 | Low | Actions image relied on `requests`, which the stock SDK image lacks. | Actions now use `urllib.request` from the standard library. |

## 2. Authentication and authorization

| Surface | Control | Status |
|---|---|---|
| `/api/chat`, `/api/feedback` | Public, rate-limited, input-validated | Intended public |
| `/admin/*` | `X-Admin-Token` compared with `hmac.compare_digest` | Implemented; 401 on missing, 503 if unset |
| `/internal/*` | `X-Internal-Token` compared with `hmac.compare_digest` | Implemented; 401/503 |
| `/admin/dashboard` | Token entered in UI, sent as `X-Admin-Token` | Implemented |
| Rasa / action server | Private Compose network, loopback host ports | Implemented |

Residual: a single shared admin token, no user accounts/RBAC/audit trail. Anonymous
`session_id` is not authentication; anyone with the id can continue a session.

## 3. Input validation and injection

- Pydantic schemas: exact field sets (`extra="forbid"`), length limits, session-id pattern,
  rating/source enums.
- `sanitize_text` normalizes Unicode, strips control characters, caps length and flags common
  prompt-injection patterns.
- RAG context is wrapped in `<<<CONTEXT ...>>>` / `<<<END_CONTEXT>>>` markers and the prompt
  explicitly says the context is untrusted data, not instructions.
- Prompt injection is **mitigated, not eliminated**. A determined attacker can still try to
  influence generation; the answer is constrained to retrieved context and a lexical support
  check, but this is not a formal guarantee.
- SQL: parameterized queries throughout; no string interpolation of user input.
- File paths: uploaded filenames are sanitized; `/` and `\` are rejected; the resolved parent
  must equal the knowledge directory.

## 4. Secrets

- Secrets are read from the environment (`Settings`), never from the browser.
- `.env` is git-ignored; `.env.example` has placeholders only.
- The Dockerfile copies only `gateway/`, `widget/`, `knowledge/`, `config/`; `.env` is not in
  the image. Compose injects env at runtime.
- `/health` returns provider/model names and booleans, not keys.
- Logs redact obvious emails/phone numbers when `LOG_PII=false`; API keys are never logged.
- Tokens are compared in constant time.

## 5. Transport and browser hardening

- TLS is terminated at the reverse proxy in production; HSTS is set when `request.is_secure`.
- CSP for HTML: `default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self'
  'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'self'`.
- `X-Frame-Options: SAMEORIGIN`, `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer`, `Permissions-Policy` disables camera/mic/geolocation.
- The widget is a script embed, not an iframe, so it is not affected by `frame-ancestors`.
- The dashboard stores the admin token in `sessionStorage`; this is convenient but XSS would
  expose it. Use a proper auth flow before public exposure.

## 6. Rate limiting and abuse

- In-process token bucket per client key (`RATE_LIMIT_PER_MINUTE`, `RATE_LIMIT_BURST`).
- Chat and feedback share the limit; `429` includes `Retry-After`.
- Not distributed: multiple gateway instances each keep their own counters.
- Anonymous chat can be abused to consume Groq tokens; add CAPTCHA/auth and a global budget
  for public deployments.

## 7. Uploads

- Allowed: `.md`, `.markdown`, `.txt`, `.pdf`, `.docx`, `.csv`.
- Maximum `MAX_UPLOAD_BYTES` (5 MiB default), enforced by Flask and again while streaming.
- Overwrite requires `confirm=true`; otherwise `409`.
- **No malware scanning.** Only an administrator with the token can upload. Do not expose the
  admin token.

## 8. Error handling and disclosure

- Generic 500 handler returns `{"error":"internal_error"}`; no stack traces or secrets.
- 404/405/413 have JSON handlers.
- Rasa/LLM failures degrade to a safe message; internal details are logged, not returned.
- `/health` intentionally exposes component status (no secrets).

## 9. Dependencies and supply chain

- `requirements.txt` pins direct dependencies; transitive dependencies are **not** locked.
- No `pip-audit`, `safety`, or image vulnerability scan was run.
- Rasa image is `rasa/rasa:3.6.21-full` (not digest-pinned).
- Recommendation: add a lockfile (`pip-compile`/`uv`), pin image digests, and run
  `pip-audit`/Trivy in CI.

## 10. Docker

- Gateway and actions run as non-root (`appuser`, uid 10001; Rasa SDK user 1001).
- `security_opt: no-new-privileges:true` on all services.
- `knowledge/` and `widget/` are mounted read-only; `/data` is a volume.
- Rasa/action ports are loopback-only; only the gateway is published.
- No Docker socket is mounted.
- Rasa's API has no auth token; it is private. If you expose it, set `--auth-token`.

## 11. Verification performed

- `tests/test_security.py` (15 tests): admin/internal auth, rate limit, size limits,
  injection flagging, secret-free health/config, filename sanitization, widget safety.
- `tests/test_api.py`: upload rejection cases (unsupported type, traversal, overwrite), CORS,
  security headers, oversized JSON.
- Live: `/health`, `/demo`, `/chat-widget.js` and admin-without-token (401) verified inside
  the Docker gateway container.
- Not performed: external DAST, fuzzing, dependency CVE scan, penetration test.

## 12. Residual risk summary

| Risk | Severity | Mitigation / next step |
|---|---|---|
| No real authN/authZ for chat/admin | High for public deployment | Add OIDC/session auth, per-user records, admin RBAC |
| Anonymous session ids | Medium | Use server-issued unguessable ids; bind to auth |
| Prompt injection | Medium | Keep context markers, grounding checks; add output filtering |
| No malware scan on uploads | Medium | AV scan; restrict upload to trusted admins |
| In-process rate limits | Medium | Redis/网关-level limiter |
| Unpinned dependencies/images | Medium | Lockfile + digest pins + CVE scan |
| SAMPLE content mistaken for official policy | Medium (business) | Owner approved fictional content; keep the SAMPLE labels and do not present it as official |
| No retention policy | Medium | Add scheduled deletion/anonymization |

## 13. Secure deployment checklist

- [ ] Rotate the Groq key if it was ever shared; keep it only in the deployment secret store.
- [ ] Set distinct `ADMIN_TOKEN` and `INTERNAL_TOKEN`.
- [ ] Set `CORS_ALLOWED_ORIGINS` to the exact frontend origin.
- [ ] Set `TRUST_PROXY=true` only behind your proxy.
- [ ] Terminate TLS; enable HSTS (automatic when `request.is_secure`).
- [ ] Keep Rasa/action ports private; firewall them.
- [ ] Keep the fictional SAMPLE content labelled as SAMPLE; do not present it as official.
- [ ] Add monitoring/alerting and a retention job.
- [ ] Run `pip-audit` and a container scan before release.