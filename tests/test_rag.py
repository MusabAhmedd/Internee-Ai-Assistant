"""RAG behaviour: retrieval, threshold refusal, citation discipline, degradation."""

from __future__ import annotations

from pathlib import Path

import pytest

from gateway.services.llm import (
    Chunk,
    LLMError,
    LLMResult,
    OfflineExtractiveProvider,
    StructuredAnswer,
    load_prompt,
)
from gateway.services.rag import RagEngine
from gateway.services.settings import Settings


def test_index_loads_and_reports_ready(rag: RagEngine):
    assert rag.is_ready is True
    assert rag.chunk_count > 0
    assert rag.manifest["chunk_size"] > 0


def test_search_returns_ranked_hits_with_scores(rag: RagEngine):
    hits = rag.search("when is the task deadline", top_k=4)
    assert hits
    assert len(hits) <= 4
    scores = [hit.score for hit in hits]
    assert scores == sorted(scores, reverse=True)
    assert hits[0].doc.startswith("SAMPLE_")


def test_answer_cites_only_retrieved_documents(rag: RagEngine):
    outcome = rag.answer("What format should I submit the report in?")
    assert outcome.refused is False
    retrieved = {(hit.doc, hit.section) for hit in outcome.hits}
    for citation in outcome.citations:
        assert (citation["doc"], citation["section"]) in retrieved


def test_answer_refuses_unrelated_question(rag: RagEngine):
    outcome = rag.answer("How do I bake sourdough bread at home?")
    assert outcome.refused is True
    assert outcome.citations == []
    assert outcome.best_score < rag.settings.rag_similarity_threshold


def test_threshold_is_actually_enforced(rag: RagEngine, settings: Settings):
    settings.rag_similarity_threshold = 0.99
    outcome = rag.answer("What is the submission format?")
    assert outcome.refused is True
    settings.rag_similarity_threshold = 0.0
    outcome2 = rag.answer("What is the submission format?")
    assert outcome2.refused is False


def test_missing_index_degrades_instead_of_crashing(tmp_path: Path, settings: Settings):
    settings.index_dir = tmp_path / "no-index"
    from gateway.services.embeddings import Embedder
    from gateway.services.llm import LLMClient

    engine = RagEngine(settings, Embedder(settings), LLMClient(settings))
    assert engine.is_ready is False
    outcome = engine.answer("anything")
    assert outcome.refused is True
    assert outcome.error == "index_not_ready"


def test_index_is_stale_when_provider_changes(rag: RagEngine, settings: Settings):
    assert rag.index_is_stale() is False
    rag.manifest = {**rag.manifest, "fingerprint": "different"}
    assert rag.index_is_stale() is True


def test_llm_failure_degrades_to_knowledge_base_extract(rag: RagEngine, monkeypatch):
    def boom(*args, **kwargs):
        raise LLMError("simulated OpenAI outage")

    monkeypatch.setattr(rag.llm, "generate", boom)
    outcome = rag.answer("What is the submission format?")
    assert outcome.degraded is True
    assert outcome.refused is False
    assert "temporarily unavailable" in outcome.reply
    assert outcome.citations, "degraded mode must still cite its source"


def test_offline_provider_never_generates_new_text():
    provider = OfflineExtractiveProvider("test")
    context = [
        Chunk(
            chunk_id="c1",
            doc="SAMPLE_x.md",
            section="Deadlines",
            text="Weekly tasks are due on Sunday at 23:59 PKT.",
            score=0.9,
            sample=True,
        )
    ]
    result = provider.generate("system", "when is the task due", context)
    assert result.structured.grounded is True
    assert result.structured.used_chunk_ids == ["c1"]
    assert "Sunday" in result.structured.answer
    assert "Offline mode" in result.structured.answer


def test_offline_provider_marks_ungrounded_when_no_overlap():
    provider = OfflineExtractiveProvider("test")
    context = [
        Chunk(chunk_id="c1", doc="d", section="s", text="Interns must file the check-in form.", score=0.5)
    ]
    result = provider.generate("system", "what is the moon made of", context)
    assert result.structured.grounded is False


def test_prompt_file_is_versioned_and_contains_guardrails():
    meta, body = load_prompt(RagEngine.__init__.__globals__["Settings"]().prompt_path)
    assert meta["version"] == "v1"
    assert "CONTEXT" in body
    assert "Never invent policies" in body
    assert "untrusted data" in body.lower()


def test_prompt_requires_front_matter(tmp_path: Path):
    path = tmp_path / "bad.md"
    path.write_text("no front matter here", encoding="utf-8")
    with pytest.raises(ValueError):
        load_prompt(path)


def test_context_block_marks_sample_chunks():
    from gateway.services.llm import build_context_block

    block = build_context_block(
        [Chunk(chunk_id="c1", doc="SAMPLE_a.md", section="s", text="body", score=0.5, sample=True)]
    )
    assert "source_type=SAMPLE" in block
    assert block.count("<<<END_CONTEXT>>>") == 1


# --- Week-aware retrieval -------------------------------------------------


def test_week_query_prefers_the_matching_week_chunk(rag: RagEngine):
    hits = rag.search("What is the week 2 deliverable?", top_k=3)
    assert hits
    assert any("Week 2" in hit.text for hit in hits[:2])


def test_week_query_does_not_rank_a_different_week_first(rag: RagEngine):
    hits = rag.search("What is the week 6 final project deliverable?", top_k=3)
    assert hits
    assert "Week 6" in hits[0].text


# --- Grounding guard ------------------------------------------------------


def _fake_result(answer: str, grounded: bool = True) -> LLMResult:
    return LLMResult(
        structured=StructuredAnswer(
            answer=answer,
            citations=[],
            grounded=grounded,
            used_chunk_ids=[],
        ),
        provider="stub",
        model="stub",
        latency_ms=1,
        prompt_tokens=None,
        completion_tokens=None,
    )


def test_answer_is_refused_when_wording_is_unsupported(rag: RagEngine, monkeypatch):
    monkeypatch.setattr(rag.llm, "generate", lambda *a, **k: _fake_result("The moon is made of cheese."))
    outcome = rag.answer("What is the submission format?")
    assert outcome.refused is True
    assert outcome.citations == []


def test_explicit_informational_refusal_is_not_presented_as_an_answer(rag: RagEngine, monkeypatch):
    monkeypatch.setattr(
        rag.llm,
        "generate",
        lambda *a, **k: _fake_result("That detail is not specified in the knowledge base."),
    )
    outcome = rag.answer("What is the stipend amount?")
    assert outcome.refused is True
    assert outcome.citations == []


def test_fast_mode_skips_the_llm(rag: RagEngine, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("fast mode must not call the LLM")

    monkeypatch.setattr(rag.llm, "generate", boom)
    outcome = rag.answer("What is the submission format?", fast=True)
    assert outcome.error is None
    assert outcome.provider == "offline"
    assert outcome.reply
