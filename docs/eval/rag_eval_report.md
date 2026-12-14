# RAG evaluation report

- Generated: `2026-11-21T12:50:47+00:00`
- Questions: **50** (40 answerable, 10 unanswerable)
- LLM provider: `groq` / model `openai/gpt-oss-20b`
- Embedding provider: `local-tfidf` / model `hashed-tfidf-1048576`
- Prompt version: `v1`
- Similarity threshold: `0.2` · top_k `4` · chunks `63`

## Headline metrics

| Metric | Value | Definition |
|---|---|---|
| Answer correctness | 0.75 | answerable questions where every expected keyword appears and the answer was not refused |
| Citation accuracy | 0.8286 | answered questions whose citations include the expected source document |
| Citation coverage | 1.0 | answered questions that carry at least one citation |
| Correct-refusal rate | 1.0 | unanswerable questions that were refused |
| False-refusal rate | 0.125 | answerable questions wrongly refused |
| Retrieval recall@k | 1.0 | expected document present in top-k chunks |
| Avg latency | 600.1 ms | end-to-end answer time, in-process |

## Threshold sweep (refusal decision only)

| threshold | correctness | citation acc. | correct refusal | false refusal |
|---|---|---|---|---|
| 0.05 | 0.75 | 0.8286 | 1.0 | 0.0 |
| 0.10 | 0.75 | 0.8286 | 1.0 | 0.05 |
| 0.15 | 0.75 | 0.8286 | 1.0 | 0.05 |
| 0.20 | 0.75 | 0.8286 | 1.0 | 0.125 |
| 0.25 | 0.65 | 0.8387 | 1.0 | 0.225 |
| 0.30 | 0.525 | 0.84 | 1.0 | 0.375 |
| 0.35 | 0.475 | 0.8095 | 1.0 | 0.475 |
| 0.40 | 0.425 | 0.7895 | 1.0 | 0.525 |

> The sweep varies only the refusal threshold against **cached answers**; it does not
> re-run the LLM. Answer-correctness at other thresholds is therefore not measured.


## Failures (10 of 50)

| id | question | expected | got | refusal | best score |
|---|---|---|---|---|---|
| q02 | What is the penalty for a late submission? | SAMPLE_faq.csv | SAMPLE_intern_handbook.md | False | 0.301 |
| q05 | How much attendance do I need for a certificate? | SAMPLE_faq.csv | SAMPLE_faq.csv | False | 0.324 |
| q13 | What are the eligibility conditions for the completion certi | SAMPLE_faq.csv | SAMPLE_intern_handbook.md | False | 0.435 |
| q14 | My certificate has not arrived after 20 working days, what s | SAMPLE_faq.csv | SAMPLE_faq.csv | False | 0.490 |
| q18 | The portal is not loading, what do I do? | SAMPLE_faq.csv | refused | True | 0.097 |
| q39 | chutti kaise lein | SAMPLE_faq.csv | refused | True | 0.168 |
| q41 | dedline kya hai week 2 ke liye | SAMPLE_faq.csv | refused | True | 0.081 |
| q44 | Does approved leave change my deadline? | SAMPLE_faq.csv | SAMPLE_intern_handbook.md | False | 0.265 |
| q47 | What is the response time for a support ticket? | SAMPLE_support_paths.pdf | refused | True | 0.164 |
| q48 | What is included in the day 1 checklist? | SAMPLE_orientation_checklist.docx | refused | True | 0.185 |

## Honest limitations of this evaluation

1. Keyword matching is a proxy for correctness. A paraphrase that omits the exact
   expected words is scored wrong even if a human would accept it (and vice versa).
2. The knowledge base is **SAMPLE** content written for this project, so these
   numbers do not describe Internee.pk's real policies or real documents.
3. If the provider note above says `offline`, no OpenAI generation took place; the
   correctness/citation numbers then measure retrieval, grounding and refusal logic.
4. 50 questions is a smoke-scale set, not a statistically strong benchmark.
5. Keyword correctness is a lower bound: a manual review of the failures found
   correct answers marked wrong because they wrote "80%" instead of "80 percent",
   "10%" instead of "10 percent", and similar paraphrase differences.

Machine-readable results: `docs/eval/rag_eval_results.json` (50 items) and `docs/eval/rag_threshold_sweep.json`.
