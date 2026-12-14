# Database documentation

## 1. Stores

| Store | Engine | Path (local / Docker) | Purpose |
|---|---|---|---|
| Application data | SQLite | `data/chat.sqlite3` / `/data/app.db` | sessions, messages, feedback, unanswered queue, FAQs, rate limits |
| Vector index | FAISS or NumPy/SciPy | `data/index` / `/data/index` | chunks + vectors + manifest |
| Rasa tracker | SQLAlchemy/SQLite | `rasa/tracker/tracker.db` / `/app/tracker/tracker.db` | conversation state, slots, events |

The gateway and Rasa stores are independent. The gateway never reads Rasa's tracker; it uses
Rasa's HTTP API for dialogue.

## 2. SQLite schema

### `sessions`

| Column | Type | Notes |
|---|---|---|
| `session_id` | TEXT PK | client-supplied id |
| `created_at` | TEXT | ISO-8601 UTC |
| `last_seen` | TEXT | updated on every message |
| `user_agent` | TEXT | truncated to 200 chars |

### `messages`

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | UUID |
| `session_id` | TEXT | not a foreign key (sessions are touched lazily) |
| `role` | TEXT | `user` \| `assistant` (CHECK) |
| `text` | TEXT | message or answer |
| `source` | TEXT | `faq`, `rag`, `fallback` |
| `intent` | TEXT | Rasa intent |
| `intent_confidence` | REAL | |
| `confidence` | REAL | response confidence / best score |
| `citations` | TEXT | JSON array of `{doc, section}` |
| `provider` | TEXT | LLM provider |
| `latency_ms` | INTEGER | |
| `injection_suspected` | INTEGER | 0/1 |
| `created_at` | TEXT | |

Indexes: `(session_id, created_at)`, `(created_at)`.

### `feedback`

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | autoincrement |
| `message_id` | TEXT UNIQUE | one rating per message |
| `rating` | TEXT | `up` \| `down` (CHECK) |
| `comment` | TEXT | optional, <= 500 chars |
| `created_at` | TEXT | |

### `unanswered`

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | |
| `message_id` | TEXT | nullable |
| `session_id` | TEXT | |
| `question` | TEXT | |
| `intent` | TEXT | |
| `confidence` | REAL | |
| `best_score` | REAL | retrieval score |
| `status` | TEXT | `open` \| `promoted` \| `dismissed` |
| `created_at` | TEXT | |
| `resolved_at` | TEXT | |

### `faqs`

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | |
| `intent` | TEXT UNIQUE | one FAQ per intent |
| `question` | TEXT | |
| `answer` | TEXT | |
| `citations` | TEXT | JSON array |
| `keywords` | TEXT | semicolon-separated |
| `curated` | INTEGER | 1 = ingested from the knowledge-base CSV; 0 = promoted from the unanswered queue or another source |
| `created_at` | TEXT | |

### Rate limiting

Stored in `rate_limits` (key, window_start, count, updated_at) with a unique key index.
Counters are in-process and not shared across gateway replicas.

## 3. Connection management

- One connection per thread (`threading.local`), created lazily.
- `sqlite3.connect(..., timeout=15, isolation_level=None)` (autocommit).
- `PRAGMA journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=15000`.
- Schema creation is guarded by a lock and uses `CREATE TABLE IF NOT EXISTS`.
- `close()` closes the current thread's connection; the app closes it at shutdown.

## 4. Transactions and integrity

- Each `execute` is autocommitted. Multi-statement operations (for example reindex FAQ
  replacement) are not wrapped in an explicit transaction; a crash mid-reindex can leave a
  partially updated FAQ table. Re-running reindex repairs it.
- `INSERT OR REPLACE` is used for idempotent message/faq writes.
- `UNIQUE` constraints: `messages.id`, `feedback.message_id`, `faqs.intent`,
  `rate_limits.key`, `sessions.session_id`.
- Foreign keys are enabled but not declared between messages and sessions; deleting a session
  does not cascade (no deletion path is implemented).

## 5. Session isolation

- Every read/write is scoped by `session_id` in the `WHERE` clause.
- `recent_user_messages(session_id)` only returns that session's history.
- The admin endpoints are global by design and require the admin token.
- **Anonymous sessions are not authenticated.** Anyone who knows/guesses a `session_id` can
  post to it. Use unguessable ids and add real authentication before storing personal data.

## 6. Persistence and restarts

- SQLite file and `-wal`/`-shm` files live on the `project3_vectorstore` volume in Compose.
- Restarting the gateway or the container preserves data (verified by container health and
  index reload; a full restart test is documented in `TESTING_REPORT.md`).
- Rasa's tracker is in `project3_tracker`; restarting Rasa preserves slots/conversations.

## 7. Retention and privacy

- No automatic deletion policy is implemented. Messages can contain intern names/ids.
- Recommended production policy: delete messages older than N days, anonymize `user_agent`,
  and restrict admin access. Add a scheduled job or a DB trigger.
- Logs redact obvious emails/phone numbers, but the database is not anonymized.
- Do not store special-category personal data. The assistant refuses personal-record lookups.

## 8. Backup and restore

Stop the gateway (or use SQLite's online backup API) and copy:

```sh
# Compose
docker compose stop gateway
docker run --rm -v project3_vectorstore:/data -v "$PWD/backup:/backup" alpine \
  sh -c "tar czf /backup/app-data.tgz -C /data ."
docker compose start gateway
```

Restore the reverse. The index is derived from `knowledge/` and can be rebuilt with
`POST /admin/reindex`; only SQLite and knowledge need a true backup.

## 9. Migrations

- Schema is created idempotently on startup; there is no migration framework.
- When adding columns, add them to `SCHEMA` with `ALTER TABLE ... ADD COLUMN` guarded by a
  pragma check, or provide a numbered migration script. The current build has no migration.

## 10. Testing

- `tests/conftest.py` uses a temporary SQLite file per test.
- `test_api.py` verifies feedback, stats and the unanswered queue.
- `test_review_regressions.py` verifies connection reuse and basic persistence.
- Manual: restart the gateway container and confirm `/admin/stats` counters persist.