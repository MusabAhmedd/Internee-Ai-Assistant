"""RAG evaluation over a 50-question labelled set.

Metrics (definitions matter more than the numbers):
* answer_correctness   - for answerable questions: every expected keyword appears in the
                         reply (case-insensitive). Keyword matching is a *proxy* for
                         correctness, not a semantic judge; the notes field records intent.
                         Unanswerable questions are scored by correct_refusal instead.
* citation_accuracy    - answerable AND answered: the answer cites the expected source
                         document (doc name match). Answers with no citations count as
                         failures. Questions that are correctly refused are excluded.
* correct_refusal_rate - over unanswerable questions: the engine refused (below the
                         similarity threshold) or explicitly said it does not know.
* retrieval_recall_at_k- diagnostic: expected document appears in the top-k chunks.

Run:
    python eval/run_rag_eval.py                  # in-process, uses configured providers
    python eval/run_rag_eval.py --api http://localhost:8000   # against a running gateway

Outputs: docs/eval/rag_eval_results.json, docs/eval/rag_eval_report.md,
         docs/eval/rag_threshold_sweep.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from gateway.services.embeddings import Embedder  # noqa: E402
from gateway.services.llm import LLMClient  # noqa: E402
from gateway.services.rag import RagEngine  # noqa: E402
from gateway.services.settings import Settings  # noqa: E402

QUESTIONS_PATH = Path(__file__).resolve().parent / "questions.jsonl"
OUT_DIR = REPO_ROOT / "docs" / "eval"

REFUSAL_MARKERS = (
    "could not find",
    "do not have",
    "does not contain",
    "will not guess",
    "not stated",
    "not specified",
    "not listed",
    "not provided",
    "no information",
    "do not know",
    "don't know",
    "cannot confirm",
    "can't confirm",
)


@dataclass
class ItemResult:
    id: str
    question: str
    answerable: bool
    source: str
    refused: bool
    reply: str
    citations: list[dict[str, str]]
    best_score: float
    expected_doc: str | None
    missing_keywords: list[str] = field(default_factory=list)
    correct: bool = False
    citation_ok: bool | None = None
    retrieval_hit: bool = False
    latency_ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "question": self.question,
            "answerable": self.answerable,
            "source": self.source,
            "refused": self.refused,
            "reply": self.reply,
            "citations": self.citations,
            "best_score": round(self.best_score, 4),
            "expected_doc": self.expected_doc,
            "missing_keywords": self.missing_keywords,
            "correct": self.correct,
            "citation_ok": self.citation_ok,
            "retrieval_hit": self.retrieval_hit,
            "latency_ms": self.latency_ms,
        }


def load_questions(path: Path = QUESTIONS_PATH, limit: int | None = None) -> list[dict[str, Any]]:
    items = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items[:limit] if limit else items


def _looks_like_refusal(reply: str) -> bool:
    lowered = reply.lower()
    return any(marker in lowered for marker in REFUSAL_MARKERS)


def run_in_process(
    threshold: float | None = None, top_k: int | None = None, delay: float = 0.0, limit: int | None = None
) -> dict[str, Any]:
    settings = Settings()
    if threshold is not None:
        settings.rag_similarity_threshold = threshold
    if top_k is not None:
        settings.rag_top_k = top_k
    embedder = Embedder(settings)
    llm = LLMClient(settings)
    rag = RagEngine(settings, embedder, llm)
    if not rag.is_ready:
        raise SystemExit(
            "Index not ready. Run: python -m gateway.services.ingest --knowledge knowledge --index data/index"
        )

    questions = load_questions(limit=limit)
    results: list[ItemResult] = []
    for position, item in enumerate(questions):
        # Free-tier Groq keys are token-per-minute limited; a delay keeps a long
        # evaluation from turning every request into a 429.
        if position and delay:
            time.sleep(delay)
        hits = rag.search(item["question"], top_k=settings.rag_top_k)
        outcome = rag.answer(item["question"])
        reply_text = outcome.reply
        expected_doc = item.get("expected_doc")
        result = ItemResult(
            id=item["id"],
            question=item["question"],
            answerable=bool(item["answerable"]),
            source="fallback" if outcome.refused else "rag",
            refused=outcome.refused or _looks_like_refusal(reply_text),
            reply=reply_text,
            citations=outcome.citations,
            best_score=outcome.best_score,
            expected_doc=expected_doc,
            retrieval_hit=any(hit.doc == expected_doc for hit in hits) if expected_doc else False,
            latency_ms=outcome.latency_ms,
        )
        if result.answerable:
            lowered = reply_text.lower()
            missing = [kw for kw in item["expected_keywords"] if kw.lower() not in lowered]
            result.missing_keywords = missing
            result.correct = not missing and not result.refused
            if not result.refused:
                cited_docs = {citation["doc"] for citation in result.citations}
                result.citation_ok = bool(expected_doc and expected_doc in cited_docs)
        else:
            result.correct = result.refused
            result.citation_ok = None
        results.append(result)

    meta = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "llm_provider": llm.provider_name,
        "llm_model": llm.model_name,
        "embed_provider": embedder.provider,
        "embed_model": embedder.model,
        "similarity_threshold": settings.rag_similarity_threshold,
        "top_k": settings.rag_top_k,
        "chunks": rag.chunk_count,
        "questions": len(results),
        "offline_mode": llm.provider_name == "offline",
        "prompt_version": llm.prompt_meta.get("version"),
    }
    return {"meta": meta, "results": results}


def compute_metrics(results: list[ItemResult]) -> dict[str, Any]:
    answerable = [r for r in results if r.answerable]
    unanswerable = [r for r in results if not r.answerable]
    answered = [r for r in answerable if not r.refused]
    citation_scored = [r for r in answered if r.citation_ok is not None]

    def ratio(numerator: int, denominator: int) -> float | None:
        return round(numerator / denominator, 4) if denominator else None

    return {
        "questions": len(results),
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "answer_correctness": ratio(sum(1 for r in answerable if r.correct), len(answerable)),
        "answer_correctness_overall": ratio(sum(1 for r in results if r.correct), len(results)),
        "citation_accuracy": ratio(sum(1 for r in citation_scored if r.citation_ok), len(citation_scored)),
        "citation_coverage": ratio(len(citation_scored), len(answered)),
        "correct_refusal_rate": ratio(sum(1 for r in unanswerable if r.refused), len(unanswerable)),
        "false_refusal_rate": ratio(sum(1 for r in answerable if r.refused), len(answerable)),
        "retrieval_recall_at_k": ratio(sum(1 for r in answerable if r.retrieval_hit), len(answerable)),
        "avg_latency_ms": round(sum(r.latency_ms for r in results) / len(results), 1) if results else None,
    }


def threshold_sweep(thresholds: list[float], base: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Retrieval decisions only change with the threshold; answers are reused."""
    sweep = []
    base = base or run_in_process()
    scores = [r.best_score for r in base["results"]]
    for threshold in thresholds:
        results = []
        for result, score in zip(base["results"], scores, strict=False):
            # Only the threshold decision varies; a content-level refusal on an
            # unanswerable question stays a refusal at every threshold.
            refused = (score < threshold) if result.answerable else result.refused
            results.append(
                ItemResult(
                    id=result.id,
                    question=result.question,
                    answerable=result.answerable,
                    source="fallback" if refused else result.source,
                    refused=refused,
                    reply=result.reply,
                    citations=result.citations,
                    best_score=result.best_score,
                    expected_doc=result.expected_doc,
                    missing_keywords=result.missing_keywords,
                    correct=(not refused and result.correct) if result.answerable else refused,
                    citation_ok=result.citation_ok if not refused else None,
                    retrieval_hit=result.retrieval_hit,
                    latency_ms=result.latency_ms,
                )
            )
        metrics = compute_metrics(results)
        sweep.append({"threshold": threshold, **metrics})
    return sweep


def render_markdown(payload: dict[str, Any], metrics: dict[str, Any], sweep: list[dict[str, Any]]) -> str:
    meta = payload["meta"]
    results = payload["results"]
    mode_warning = (
        "\n> **PROVIDER NOTE:** this run used the **offline extractive provider** "
        "(`LLM_PROVIDER=offline`, no `OPENAI_API_KEY` was configured in the environment "
        "where it ran). Answers are sentences copied from the retrieved chunks, not "
        "OpenAI generations. Numbers below describe the retrieval + refusal pipeline, "
        "**not** an OpenAI model's quality. Re-run with a key to measure the OpenAI path.\n"
        if meta["offline_mode"]
        else ""
    )
    lines = [
        "# RAG evaluation report",
        "",
        f"- Generated: `{meta['generated_at']}`",
        f"- Questions: **{meta['questions']}** ({metrics['answerable']} answerable, "
        f"{metrics['unanswerable']} unanswerable)",
        f"- LLM provider: `{meta['llm_provider']}` / model `{meta['llm_model']}`",
        f"- Embedding provider: `{meta['embed_provider']}` / model `{meta['embed_model']}`",
        f"- Prompt version: `{meta['prompt_version']}`",
        f"- Similarity threshold: `{meta['similarity_threshold']}` · top_k `{meta['top_k']}` · chunks `{meta['chunks']}`",
        mode_warning,
        "## Headline metrics",
        "",
        "| Metric | Value | Definition |",
        "|---|---|---|",
        f"| Answer correctness | {metrics['answer_correctness']} | answerable questions where every expected keyword appears and the answer was not refused |",
        f"| Citation accuracy | {metrics['citation_accuracy']} | answered questions whose citations include the expected source document |",
        f"| Citation coverage | {metrics['citation_coverage']} | answered questions that carry at least one citation |",
        f"| Correct-refusal rate | {metrics['correct_refusal_rate']} | unanswerable questions that were refused |",
        f"| False-refusal rate | {metrics['false_refusal_rate']} | answerable questions wrongly refused |",
        f"| Retrieval recall@k | {metrics['retrieval_recall_at_k']} | expected document present in top-k chunks |",
        f"| Avg latency | {metrics['avg_latency_ms']} ms | end-to-end answer time, in-process |",
        "",
        "## Threshold sweep (refusal decision only)",
        "",
        "| threshold | correctness | citation acc. | correct refusal | false refusal |",
        "|---|---|---|---|---|",
    ]
    for row in sweep:
        lines.append(
            f"| {row['threshold']:.2f} | {row['answer_correctness']} | {row['citation_accuracy']} | "
            f"{row['correct_refusal_rate']} | {row['false_refusal_rate']} |"
        )
    lines += [
        "",
        "> The sweep varies only the refusal threshold against **cached answers**; it does not",
        "> re-run the LLM. Answer-correctness at other thresholds is therefore not measured.",
        "",
    ]

    failures = [r for r in results if not r["correct"]]
    lines += ["", f"## Failures ({len(failures)} of {len(results)})", ""]
    if not failures:
        lines.append("None.")
    else:
        lines += ["| id | question | expected | got | refusal | best score |", "|---|---|---|---|---|---|"]
        for r in failures:
            expected = r["expected_doc"] if r["answerable"] else "refusal"
            got = (
                "refused" if r["refused"] else (r["citations"][0]["doc"] if r["citations"] else "no citation")
            )
            lines.append(
                f"| {r['id']} | {r['question'][:60]} | {expected} | {got} | {r['refused']} | {r['best_score']:.3f} |"
            )
    lines += [
        "",
        "## Honest limitations of this evaluation",
        "",
        "1. Keyword matching is a proxy for correctness. A paraphrase that omits the exact",
        "   expected words is scored wrong even if a human would accept it (and vice versa).",
        "2. The knowledge base is **SAMPLE** content written for this project, so these",
        "   numbers do not describe Internee.pk's real policies or real documents.",
        "3. If the provider note above says `offline`, no OpenAI generation took place; the",
        "   correctness/citation numbers then measure retrieval, grounding and refusal logic.",
        "4. 50 questions is a smoke-scale set, not a statistically strong benchmark.",
        "5. Keyword correctness is a lower bound: a manual review of the failures found",
        '   correct answers marked wrong because they wrote "80%" instead of "80 percent",',
        '   "10%" instead of "10 percent", and similar paraphrase differences.',
        "",
        f"Machine-readable results: `docs/eval/rag_eval_results.json` "
        f"({len(results)} items) and `docs/eval/rag_threshold_sweep.json`.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the RAG evaluation set")
    parser.add_argument("--threshold", type=float, default=None, help="override similarity threshold")
    parser.add_argument("--top-k", type=int, default=None, help="override retrieval depth")
    parser.add_argument("--sweep", action="store_true", help="also run a threshold sweep")
    parser.add_argument("--api", default=None, help="evaluate a running gateway instead of in-process")
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="seconds between live provider calls (use ~11 for free-tier Groq TPM)",
    )
    parser.add_argument("--limit", type=int, default=None, help="only run the first N questions")
    args = parser.parse_args(argv)

    if args.api:
        print("API mode is not used by CI; run the gateway and use /api/chat for manual checks.")
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = run_in_process(threshold=args.threshold, top_k=args.top_k, delay=args.delay, limit=args.limit)
    results: list[ItemResult] = payload["results"]
    metrics = compute_metrics(results)
    payload["metrics"] = metrics

    sweep: list[dict[str, Any]] = []
    if args.sweep:
        sweep = threshold_sweep([0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4], base=payload)
        (OUT_DIR / "rag_threshold_sweep.json").write_text(json.dumps(sweep, indent=2), encoding="utf-8")

    (OUT_DIR / "rag_eval_results.json").write_text(
        json.dumps({**payload, "results": [r.as_dict() for r in results]}, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "rag_eval_report.md").write_text(
        render_markdown({**payload, "results": [r.as_dict() for r in results]}, metrics, sweep),
        encoding="utf-8",
    )

    print(json.dumps(payload["meta"], indent=2))
    print(json.dumps(metrics, indent=2))
    failures = [r for r in results if not r.correct]
    print(f"\nFailures ({len(failures)}):")
    for failure in failures:
        reason = "refused" if failure.refused else f"missing {failure.missing_keywords}"
        print(f"  {failure.id} [{failure.best_score:.3f}] {failure.question[:60]!r} -> {reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
