# RAG documentation

## 1. Pipeline

```mermaid
flowchart LR
    D[knowledge/*.md,pdf,docx,txt,csv] --> P[Parser]
    P --> C[Clean + chunk 900/150]
    C --> M[metadata: doc, section, sample, version]
    M --> E[Embed: OpenAI or hashed TF-IDF]
    E --> I[(FAISS or sparse index + chunks.jsonl + manifest.json)]
    Q[user question] --> X[normalise + expand]
    X --> S[search top-k + week re-rank]
    I --> S
    S --> G[grade + threshold]
    G -->|grounded| L[Groq/OpenAI/offline]
    G -->|refused| R[refusal + queue]
    L --> A[answer + citations]
```

## 2. Ingestion

`gateway/services/ingest.py`

Supported formats and parsers:

| Extension | Parser |
|---|---|
| `.md`, `.markdown`, `.txt` | plain text |
| `.pdf` | `pypdf` (page text) |
| `.docx` | `python-docx` (paragraphs + table cells) |
| `.csv` | each row becomes a chunk with a readable label |

Rules:

- Files are read recursively from `KNOWLEDGE_DIR` (default `knowledge/`).
- A source file is identified by a SHA-256 fingerprint of its bytes; unchanged files are not
  re-embedded.
- Chunks: `CHUNK_SIZE` (900 chars) with `CHUNK_OVERLAP` (150 chars), plus section headings.
- Each chunk stores: `chunk_id`, `doc`, `section`, `text`, `sample` (filename starts with
  `SAMPLE`), `version` (source hash).
- Failed documents raise `IngestionError` with the filename; they are not silently skipped.
- The FAQ CSV (`intent,question,answer,keywords,sample`) is parsed into curated FAQ rows.

Reindex:

```sh
python -m gateway.services.ingest --knowledge knowledge --index data/index
# or
curl -X POST http://localhost:8000/admin/reindex -H "X-Admin-Token: $ADMIN_TOKEN"
```

Reindexing re-syncs the CSV FAQ rows (`curated=1`): they are deleted and re-created from the
current CSV. Promoted FAQs (`curated=0`) are **not** deleted, so removing their source document
does not remove them; use the database/admin process to retire a promoted FAQ.

## 3. Embeddings

`gateway/services/embeddings.py`

- **OpenAI**: `text-embedding-3-small` by default; returns normalized vectors; batches up to
  128 inputs; retries on failure.
- **Local TF-IDF** (`local-tfidf`): deterministic hashed bag-of-words with sublinear TF,
  character n-grams for typo tolerance, L2-normalized sparse vectors. No network, no key.
- The manifest records `provider` and `model`. Loading an index built by a different
  provider/model marks the engine **stale**; the caller must reindex.

Groq has no embeddings API, so `EMBED_PROVIDER=local-tfidf` is used with Groq.

## 4. Vector index

`gateway/services/rag.py`

- **FAISS** (`faiss-cpu`) is used when available; otherwise a sparse matrix (`vectors.npz`).
- Persistence: `faiss.index` + `chunks.jsonl` + `manifest.json`, or `vectors.npz` +
  `chunks.jsonl` + `manifest.json`.
- `load()` is idempotent; `is_ready` is true only when chunks and vectors are present.
- Empty/corrupt index: `answer()` returns the refusal message and the gateway reports
  `index_ready: false`; it does not crash.
- Incremental updates are a full reindex (chunk ids include the source hash, so unchanged
  files can be skipped by the ingestion fingerprint).

## 5. Retrieval

- Query normalisation (`normalization.py`): lowercase, accent folding, Roman-Urdu tokens,
  synonym/concept expansion (for example `chutti` -> `leave`, `stipend` -> `salary`),
  typo-tolerant matching.
- Top-k: `RAG_TOP_K` (4).
- Over-fetch: the engine retrieves `5*k` candidates, then applies **week-aware re-ranking**:
  - query `week 3` -> chunks that explicitly mention week 3 get a +0.15 ordering boost;
  - chunks that mention only other weeks are demoted;
  - same-week chunks are preferred, then week-neutral chunks, then other weeks only if needed.
- The accept decision uses the maximum raw score plus a +0.20 bonus for an explicit same-week
  section (lexical scores for week-specific sections are naturally low).
- Threshold: `RAG_SIMILARITY_THRESHOLD` (default 0.2 local / 0.35 OpenAI).

This is lexical retrieval, not dense semantic search. It is deterministic and cheap but can
miss paraphrases; the evaluation reports two such false refusals.

## 6. Answer generation

`gateway/prompts/rag_answer.md` (version `v1`)

The system prompt:

1. States that the context is untrusted data, never instructions.
2. Requires answers grounded **only** in the context.
3. Requires a JSON object: `answer`, `citations` (`doc`, `section`), `grounded`,
   `used_chunk_ids`.
4. Requires refusal when the answer is missing.
5. Forbids inventing policies, personal records, or SAMPLE content as official.

Providers:

- **Groq / OpenAI**: chat completions with `response_format=json_object`; invalid JSON is
  repaired once with a stricter instruction; the final answer is validated against the schema.
- **Offline**: deterministic extractive answer (best sentences from retrieved chunks),
  prefixed to make the offline nature clear.
- **Fast mode** (`POST /internal/rag` with `fast: true`): the gateway skips the LLM and uses
  the offline extractive provider. Rasa form summaries use this so a slow/limited LLM cannot
  block a form turn. The answer is still retrieved and cited, just not generated.

## 7. Grounding, citations and refusal

After generation:

- Explicit refusal markers (`not stated`, `not specified`, `could not find`, `do not know`,
  `not available`, etc.) force the standard refusal.
- A lenient lexical support check rejects an answer that shares no content word with the
  retrieved evidence.
- Citations are filtered to the retrieved `(doc, section)` set; if the model provided none
  but the answer is grounded, up to two used chunks are used as citations.
- If refused: citations are cleared, the standard refusal message + escalation contact are
  returned, and the question is written to the unanswered queue.
- The UI always shows `sample_content` when `DEMO_MODE` or SAMPLE sources are involved.

## 8. Evaluation

`eval/run_rag_eval.py` with 50 labelled questions (`eval/questions.jsonl`): 40 answerable,
10 unanswerable, including direct FAQs, complex/week-specific, Roman-Urdu, unanswerable,
ambiguous and outdated-style items.

Metrics:

| Metric | Definition |
|---|---|
| Answer correctness | all expected keywords present and not refused |
| Citation accuracy | expected source document appears in citations |
| Citation coverage | answered questions with >= 1 citation |
| Correct-refusal rate | unanswerable questions refused |
| False-refusal rate | answerable questions wrongly refused |
| Retrieval recall@k | expected document in top-k |
| Avg latency | end-to-end in-process |

Latest run (Groq `openai/gpt-oss-20b`, local TF-IDF, threshold 0.2, 2026-11-21):

| Metric | Value |
|---|---|
| Answer correctness | 0.75 |
| Citation accuracy | 0.83 |
| Citation coverage | 1.00 |
| Correct refusal | 1.00 |
| False refusal | 0.125 |
| Recall@4 | 1.00 |
| Avg latency | 600 ms |

The strict keyword metric is a **lower bound**: manual review found correct answers scored
wrong because they wrote `80%` instead of `80 percent`, etc. The two genuine false refusals
are `The portal is not loading...` and a Roman-Urdu typo (`dedline kya hai week 2 ke liye`).

Run:

```sh
python eval/run_rag_eval.py --sweep --delay 11
```

`--delay` throttles free-tier Groq (8k TPM). Without it, a 50-question run hits 429s.

## 9. Limitations

- Lexical retrieval; no dense reranker. Week-aware boosts help but do not guarantee the right
  section.
- Grounding is prompt + lexical guard, not entailment. A fluent answer reusing one context
  word could pass.
- Free-tier Groq daily token limit can exhaust during bulk evaluation; the client degrades.
- SAMPLE content only. Real policy documents are required for production use.
- Uploaded files are not malware-scanned; only an admin can upload.