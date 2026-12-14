"""Retrieval-augmented answering over the intern knowledge base.

Index layout (``INDEX_DIR``):
    manifest.json  - provider/model/dim/counts + fingerprint, used for staleness checks
    chunks.jsonl   - one chunk record per line (id, doc, section, text, sample)
    faiss.index    - IndexFlatIP over L2-normalised vectors  (cosine similarity)
    vectors.npy    - fallback matrix used if faiss is unavailable
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .embeddings import Embedder, EmbeddingError
from .llm import (
    Chunk,
    Citation,
    LLMClient,
    LLMError,
    LLMResult,
    OfflineExtractiveProvider,
)
from .normalization import expand_query
from .settings import Settings

_WEEK_PATTERN = re.compile(r"\b(?:week|wk)\s*#?\s*([1-9]\d*)\b", re.IGNORECASE)
_TOKEN_PATTERN = re.compile(r"[a-z0-9]+")
_ANSWER_STOPWORDS = {
    "the",
    "a",
    "an",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "to",
    "of",
    "for",
    "and",
    "or",
    "in",
    "on",
    "at",
    "by",
    "with",
    "as",
    "this",
    "that",
    "these",
    "those",
    "it",
    "you",
    "your",
    "i",
    "my",
    "we",
    "our",
    "they",
    "their",
    "he",
    "she",
    "his",
    "her",
    "do",
    "does",
    "did",
    "can",
    "could",
    "should",
    "would",
    "will",
    "may",
    "might",
    "must",
    "not",
    "no",
    "yes",
    "if",
    "then",
    "than",
    "so",
    "such",
    "from",
    "into",
    "about",
    "please",
    "thanks",
    "thank",
    "hi",
    "hello",
    "hey",
    "salam",
    "kya",
    "hai",
    "ka",
    "ki",
    "ke",
    "ko",
    "se",
    "mein",
    "main",
    "mujhe",
    "mera",
    "meri",
    "kab",
    "kahan",
    "kaise",
    "kitna",
    "kitni",
    "chahiye",
    "batao",
    "bata",
    "karo",
    "karein",
    "lein",
    "lena",
}
_REFUSAL_MARKERS = (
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
    "not available in",
)


def _content_tokens(text: str) -> set[str]:
    return {
        token
        for token in _TOKEN_PATTERN.findall(text.lower())
        if token not in _ANSWER_STOPWORDS and len(token) > 1
    }


def _weeks_in(text: str) -> set[int]:
    return {int(match) for match in _WEEK_PATTERN.findall(text or "")}


@dataclass
class RagOutcome:
    reply: str
    citations: list[dict[str, str]]
    hits: list[Chunk]
    best_score: float
    refused: bool
    grounded: bool
    provider: str
    model: str
    latency_ms: int
    degraded: bool = False
    error: str | None = None
    extra: dict[str, object] = field(default_factory=dict)


class RagEngine:
    def __init__(self, settings: Settings, embedder: Embedder, llm: LLMClient) -> None:
        self.settings = settings
        self.embedder = embedder
        self.llm = llm
        self.index_dir = settings.index_dir
        self._chunks: list[Chunk] = []
        self._matrix: np.ndarray | None = None
        self._sparse = None  # scipy CSR for the lexical provider
        self._faiss_index = None
        self.last_search_ms = 0
        self.manifest: dict[str, object] = {}
        self.load()

    # -- persistence -----------------------------------------------------
    @property
    def manifest_path(self) -> Path:
        return self.index_dir / "manifest.json"

    @property
    def chunks_path(self) -> Path:
        return self.index_dir / "chunks.jsonl"

    @property
    def faiss_path(self) -> Path:
        return self.index_dir / "faiss.index"

    @property
    def vectors_path(self) -> Path:
        return self.index_dir / "vectors.npy"

    @property
    def sparse_path(self) -> Path:
        return self.index_dir / "vectors.npz"

    @property
    def is_ready(self) -> bool:
        return bool(self._chunks) and (
            self._faiss_index is not None or self._matrix is not None or self._sparse is not None
        )

    @property
    def chunk_count(self) -> int:
        return len(self._chunks)

    def load(self) -> bool:
        """Load whatever is on disk. Never raises: a missing index means 'not ready'."""
        if not self.chunks_path.exists() or not self.manifest_path.exists():
            return False
        try:
            with self.manifest_path.open("r", encoding="utf-8") as handle:
                self.manifest = json.load(handle)
            chunks: list[Chunk] = []
            with self.chunks_path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    chunks.append(
                        Chunk(
                            chunk_id=record["chunk_id"],
                            doc=record["doc"],
                            section=record["section"],
                            text=record["text"],
                            sample=bool(record.get("sample", False)),
                        )
                    )
            if self.faiss_path.exists():
                import faiss

                self._faiss_index = faiss.read_index(str(self.faiss_path))
                self._matrix = None
                self._sparse = None
            elif self.sparse_path.exists():
                import scipy.sparse as sp

                self._sparse = sp.load_npz(self.sparse_path).tocsr()
                self._faiss_index = None
                self._matrix = None
            elif self.vectors_path.exists():
                self._matrix = np.load(self.vectors_path)
                self._faiss_index = None
                self._sparse = None
            else:
                return False
            self._chunks = chunks
            self.embedder.load_state(self.index_dir)
            return True
        except Exception:  # noqa: BLE001 - corrupt index must not take the service down
            self._chunks = []
            self._faiss_index = None
            self._matrix = None
            self._sparse = None
            return False

    def index_is_stale(self) -> bool:
        """True when the index was built with a different embedding provider/model."""
        if not self.manifest:
            return True
        return self.manifest.get("fingerprint") != self.embedder.fingerprint()

    # -- retrieval -------------------------------------------------------
    def search(self, query: str, top_k: int | None = None) -> list[Chunk]:
        if not self.is_ready:
            return []
        k = min(top_k or self.settings.rag_top_k, len(self._chunks))
        started = time.perf_counter()
        # Retrieval-only query expansion (Roman-Urdu / synonyms / typo tolerance).
        vector = self.embedder.embed_query(expand_query(query))
        # Over-fetch so week-aware re-ranking can look beyond the first page.
        candidate_k = min(max(k * 5, k), len(self._chunks))
        if self._sparse is not None:
            scores = np.asarray((self._sparse @ vector.T).todense()).ravel()
            order = np.argsort(-scores)[:candidate_k]
            pairs = [(int(i), float(scores[i])) for i in order]
        elif self._faiss_index is not None:
            scores, indices = self._faiss_index.search(
                np.ascontiguousarray(vector, dtype="float32"), candidate_k
            )
            pairs = list(zip(indices[0].tolist(), scores[0].tolist(), strict=False))
        else:
            assert self._matrix is not None
            sims = (self._matrix @ vector[0].astype("float32")).tolist()
            order = sorted(range(len(sims)), key=lambda i: sims[i], reverse=True)[:candidate_k]
            pairs = [(i, sims[i]) for i in order]

        candidates: list[tuple[float, Chunk]] = []
        for index, score in pairs:
            if index < 0:
                continue
            base = self._chunks[index]
            candidates.append(
                (
                    float(score),
                    Chunk(
                        chunk_id=base.chunk_id,
                        doc=base.doc,
                        section=base.section,
                        text=base.text,
                        score=float(score),
                        sample=base.sample,
                    ),
                )
            )

        query_weeks = _weeks_in(query)
        if query_weeks:
            same_week: list[tuple[float, Chunk]] = []
            other_week: list[tuple[float, Chunk]] = []
            no_week: list[tuple[float, Chunk]] = []
            for score, chunk in candidates:
                chunk_weeks = _weeks_in(chunk.text)
                if chunk_weeks & query_weeks:
                    same_week.append((score + 0.15, chunk))
                elif chunk_weeks:
                    other_week.append((score - 0.10, chunk))
                else:
                    no_week.append((score, chunk))
            # Prefer same-week material. Only fall back to other weeks when nothing
            # else is available, so a week-3 question never cites week 4 by default.
            ordered = sorted(same_week, key=lambda item: item[0], reverse=True)
            if len(ordered) < k:
                ordered += sorted(no_week, key=lambda item: item[0], reverse=True)
            if len(ordered) < k:
                ordered += sorted(other_week, key=lambda item: item[0], reverse=True)
            hits = [chunk for _, chunk in ordered[:k]]
        else:
            candidates.sort(key=lambda item: item[0], reverse=True)
            hits = [chunk for _, chunk in candidates[:k]]

        self.last_search_ms = int((time.perf_counter() - started) * 1000)
        return hits

    def _citations_from(self, hits: Sequence[Chunk]) -> list[dict[str, str]]:
        seen: set[tuple[str, str]] = set()
        citations: list[dict[str, str]] = []
        for hit in hits:
            key = (hit.doc, hit.section)
            if key in seen:
                continue
            seen.add(key)
            citations.append({"doc": hit.doc, "section": hit.section})
        return citations

    # -- answering -------------------------------------------------------
    def answer(
        self,
        question: str,
        history: Sequence[str] = (),
        top_k: int | None = None,
        fast: bool = False,
    ) -> RagOutcome:
        started = time.perf_counter()
        if not self.is_ready:
            return RagOutcome(
                reply=self.settings.refusal_message,
                citations=[],
                hits=[],
                best_score=0.0,
                refused=True,
                grounded=False,
                provider=self.embedder.provider,
                model=self.embedder.model,
                latency_ms=0,
                error="index_not_ready",
            )
        try:
            hits = self.search(question, top_k=top_k)
        except EmbeddingError as exc:
            return RagOutcome(
                reply=self.settings.refusal_message,
                citations=[],
                hits=[],
                best_score=0.0,
                refused=True,
                grounded=False,
                provider=self.embedder.provider,
                model=self.embedder.model,
                latency_ms=int((time.perf_counter() - started) * 1000),
                error=f"embedding_failed: {exc}",
            )
        best_score = max((hit.score for hit in hits), default=0.0)
        query_weeks = _weeks_in(question)
        if query_weeks:
            # An explicit same-week section is strong evidence even when the lexical
            # score is low, so it contributes a bounded boost to the accept decision.
            week_scores = [hit.score + 0.20 for hit in hits if _weeks_in(hit.text) & query_weeks]
            best_score = max([best_score, *week_scores], default=0.0)
        threshold = self.settings.rag_similarity_threshold
        if not hits or best_score < threshold:
            return RagOutcome(
                reply=self.settings.refusal_message,
                citations=[],
                hits=hits,
                best_score=best_score,
                refused=True,
                grounded=False,
                provider=self.embedder.provider,
                model=self.embedder.model,
                latency_ms=int((time.perf_counter() - started) * 1000),
                extra={"threshold": threshold},
            )
        try:
            if fast:
                # Form summaries must return before the gateway's short Rasa webhook
                # timeout; the extractive provider is deterministic and local.
                result: LLMResult = OfflineExtractiveProvider(
                    self.settings.degraded_reason or "fast form summary"
                ).generate("", question, hits)
            else:
                result = self.llm.generate(question, hits, history)
        except LLMError as exc:
            # Graceful degradation: hand back the best FAQ-style answer for the top hit.
            top = hits[0]
            return RagOutcome(
                reply=(
                    "Our answer service is temporarily unavailable, so here is the closest "
                    f"knowledge-base extract instead:\n\n{self._excerpt(top)}"
                ),
                citations=self._citations_from([top]),
                hits=hits,
                best_score=best_score,
                refused=False,
                grounded=True,
                provider=self.embedder.provider,
                model=self.embedder.model,
                latency_ms=int((time.perf_counter() - started) * 1000),
                degraded=True,
                error=f"llm_failed: {exc}",
            )
        structured = result.structured
        answer_text = structured.answer.strip()
        refusal_shown = any(marker in answer_text.lower() for marker in _REFUSAL_MARKERS)
        supported = self._answer_supported(answer_text, hits)
        grounded = bool(structured.grounded and supported and not refusal_shown)
        if refusal_shown:
            answer_text = self.settings.refusal_message
        if not answer_text:
            return RagOutcome(
                reply=self.settings.refusal_message,
                citations=[],
                hits=hits,
                best_score=best_score,
                refused=True,
                grounded=False,
                provider=result.provider,
                model=result.model,
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        # Only keep citations the model actually grounded in retrieved chunks.
        allowed = {(hit.doc, hit.section) for hit in hits}
        citations = [
            {"doc": c.doc, "section": c.section}
            for c in structured.citations
            if (c.doc, c.section) in allowed
        ]
        if not citations and grounded:
            citations = self._citations_from(
                [hit for hit in hits if hit.chunk_id in structured.used_chunk_ids][:2]
            )
        if not grounded:
            citations = []
        return RagOutcome(
            reply=answer_text,
            citations=citations,
            hits=hits,
            best_score=best_score,
            refused=not grounded,
            grounded=grounded,
            provider=result.provider,
            model=result.model,
            latency_ms=int((time.perf_counter() - started) * 1000),
            extra={
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "llm_latency_ms": result.latency_ms,
                "repaired": result.repaired,
                "threshold": threshold,
            },
        )

    @staticmethod
    def _answer_supported(answer: str, hits: Sequence[Chunk]) -> bool:
        """Cheap lexical entailment guard against a fluent but unsupported answer.

        It is deliberately lenient (one shared content word is enough) because a
        paraphrase may use synonyms; its job is to catch answers that share no
        vocabulary with the retrieved evidence at all.
        """
        answer_tokens = _content_tokens(answer)
        if not answer_tokens:
            return True
        context_tokens: set[str] = set()
        for hit in hits:
            context_tokens |= _content_tokens(hit.text)
        return bool(answer_tokens & context_tokens)

    @staticmethod
    def _excerpt(chunk: Chunk, limit: int = 500) -> str:
        text = chunk.text.strip()
        return text[:limit] + ("..." if len(text) > limit else "")

    def citations_as_models(self, hits: Sequence[Chunk]) -> list[Citation]:
        return [Citation(doc=hit.doc, section=hit.section) for hit in hits]
