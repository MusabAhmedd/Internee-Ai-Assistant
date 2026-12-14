"""Ingestion: loaders for md/pdf/docx/csv, chunking rules, index build, SAMPLE flags."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gateway.services.ingest import (
    Section,
    build_index,
    chunk_sections,
    load_csv,
    load_docx,
    load_markdown,
    load_pdf,
)
from gateway.services.settings import Settings
from gateway.services.store import Store


def test_chunk_sections_respects_boundaries_and_overlap():
    long_text = ". ".join(f"Sentence number {i} about deadlines" for i in range(60))
    chunks = chunk_sections([Section(heading="A", text=long_text)], chunk_size=300, overlap=60)
    assert len(chunks) > 1
    assert all(len(text) <= 400 for _, text in chunks)
    assert all(heading == "A" for heading, _ in chunks)
    # consecutive chunks share some text because of the overlap window
    assert any(chunks[i][1][-40:].split(".")[0] in chunks[i + 1][1] for i in range(len(chunks) - 1))


def test_chunk_sections_rejects_absurd_size():
    with pytest.raises(ValueError):
        chunk_sections([Section(heading="A", text="x")], chunk_size=10)


def test_markdown_sections_use_heading_path(tmp_path: Path):
    path = tmp_path / "SAMPLE_doc.md"
    path.write_text("# Top\n\nIntro text.\n\n## Child\n\nChild text here.\n", encoding="utf-8")
    document = load_markdown(path)
    assert document.sample is True
    headings = [section.heading for section in document.sections]
    assert "Top" in headings
    assert "Top > Child" in headings


def test_non_sample_file_is_not_flagged(tmp_path: Path):
    path = tmp_path / "real_policy.md"
    path.write_text("# Policy\n\nReal content.\n", encoding="utf-8")
    assert load_markdown(path).sample is False


def test_csv_loader_produces_faq_rows(tmp_path: Path):
    path = tmp_path / "SAMPLE_faq.csv"
    path.write_text(
        "intent,question,answer,keywords\n"
        "task_deadline,When is the deadline?,Sunday 23:59 PKT.,deadline;due\n"
        ",Ignored row without intent,answer text,\n",
        encoding="utf-8",
    )
    document, faqs = load_csv(path)
    assert document.sample is True
    assert len(faqs) == 1
    assert faqs[0].intent == "task_deadline"
    assert faqs[0].section == "When is the deadline?"


def test_docx_loader(tmp_path: Path):
    import docx

    path = tmp_path / "SAMPLE_check.docx"
    document = docx.Document()
    document.add_heading("Onboarding", level=1)
    document.add_paragraph("Accept the portal invitation email.")
    document.save(path)
    loaded = load_docx(path)
    assert loaded.kind == "docx"
    assert any("portal invitation" in section.text for section in loaded.sections)


def test_pdf_loader(tmp_path: Path):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    path = tmp_path / "SAMPLE_page.pdf"
    styles = getSampleStyleSheet()
    SimpleDocTemplate(str(path), pagesize=A4).build(
        [Paragraph("Support tickets are answered within 3 working days.", styles["Normal"])]
    )
    loaded = load_pdf(path)
    assert loaded.kind == "pdf"
    assert "3 working days" in " ".join(section.text for section in loaded.sections)


def test_build_index_writes_manifest_chunks_and_faqs(tmp_path: Path, tiny_knowledge: Path):
    settings = Settings()
    settings.knowledge_dir = tiny_knowledge
    settings.index_dir = tmp_path / "index"
    settings.db_path = tmp_path / "db.sqlite3"
    store = Store(settings.db_path)

    report = build_index(settings, store=store)

    assert report.documents == 2
    assert report.chunks >= 2
    assert report.faqs == 1
    assert (settings.index_dir / "manifest.json").exists()
    manifest = json.loads((settings.index_dir / "manifest.json").read_text())
    assert manifest["chunks"] == report.chunks
    assert manifest["fingerprint"]
    first_chunk = json.loads((settings.index_dir / "chunks.jsonl").read_text().splitlines()[0])
    assert {"chunk_id", "doc", "section", "text", "sample"} <= set(first_chunk)
    assert store.get_faq("sample_intent") is not None


def test_build_index_skips_unsupported_files(tmp_path: Path):
    knowledge = tmp_path / "k"
    knowledge.mkdir()
    (knowledge / "notes.xyz").write_text("ignored", encoding="utf-8")
    (knowledge / "SAMPLE_ok.md").write_text("# H\n\nContent here.\n", encoding="utf-8")
    settings = Settings()
    settings.knowledge_dir = knowledge
    settings.index_dir = tmp_path / "index"
    report = build_index(settings, store=None)
    assert report.documents == 1
    assert any("unsupported" in item for item in report.skipped)


def test_build_index_raises_on_empty_knowledge(tmp_path: Path):
    knowledge = tmp_path / "empty"
    knowledge.mkdir()
    settings = Settings()
    settings.knowledge_dir = knowledge
    settings.index_dir = tmp_path / "index"
    with pytest.raises(RuntimeError):
        build_index(settings, store=None)
