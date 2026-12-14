"""Knowledge-base ingestion: markdown / PDF / DOCX / CSV -> chunks -> FAISS index.

Real Internee.pk policy documents can be dropped into ``/knowledge`` as-is; no code
changes are required. Files whose name starts with ``SAMPLE_`` (or which live under a
``sample`` folder, or CSV rows with ``sample=true``) are flagged SAMPLE and the flag
travels with every chunk into the UI so the jury can see placeholder content.

Usage:
    python -m gateway.services.ingest --knowledge knowledge --index data/index
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .embeddings import Embedder
from .settings import Settings, get_settings
from .store import Store

SUPPORTED_EXTENSIONS = {".md", ".markdown", ".pdf", ".docx", ".csv", ".txt"}
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


@dataclass
class Section:
    heading: str
    text: str


@dataclass
class Document:
    name: str
    path: str
    kind: str
    sample: bool
    sections: list[Section] = field(default_factory=list)


@dataclass
class FaqRow:
    intent: str
    question: str
    answer: str
    keywords: str
    doc: str
    section: str
    sample: bool


@dataclass
class IngestReport:
    documents: int
    chunks: int
    seconds: float
    faqs: int
    skipped: list[str]
    provider: str
    model: str

    def as_dict(self) -> dict[str, object]:
        return {
            "documents": self.documents,
            "chunks": self.chunks,
            "seconds": round(self.seconds, 3),
            "faqs": self.faqs,
            "skipped": self.skipped,
            "embed_provider": self.provider,
            "embed_model": self.model,
        }


def _is_sample(path: Path) -> bool:
    return path.name.startswith("SAMPLE_") or "sample" in {part.lower() for part in path.parts}


# --- loaders ------------------------------------------------------------


def load_markdown(path: Path) -> Document:
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(buffer).strip()
        if text:
            heading = " > ".join(title for _, title in stack) or "Overview"
            sections.append(Section(heading=heading, text=text))
        buffer.clear()

    for line in path.read_text(encoding="utf-8").splitlines():
        match = _HEADING.match(line)
        if match:
            flush()
            level = len(match.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, match.group(2).strip()))
        else:
            buffer.append(line)
    flush()
    return Document(
        name=path.name, path=str(path), kind="markdown", sample=_is_sample(path), sections=sections
    )


def load_text(path: Path) -> Document:
    text = path.read_text(encoding="utf-8")
    return Document(
        name=path.name,
        path=str(path),
        kind="text",
        sample=_is_sample(path),
        sections=[Section(heading="Document", text=text)],
    )


def load_pdf(path: Path) -> Document:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    sections = []
    for number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            sections.append(Section(heading=f"Page {number}", text=text))
    return Document(name=path.name, path=str(path), kind="pdf", sample=_is_sample(path), sections=sections)


def load_docx(path: Path) -> Document:
    import docx

    document = docx.Document(str(path))
    sections: list[Section] = []
    heading = "Document"
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(buffer).strip()
        if text:
            sections.append(Section(heading=heading, text=text))
        buffer.clear()

    for paragraph in document.paragraphs:
        style = (paragraph.style.name or "").lower()
        content = paragraph.text.strip()
        if not content:
            continue
        if style.startswith("heading") or style == "title":
            flush()
            heading = content
        else:
            buffer.append(content)
    flush()
    for table in document.tables:
        rows = [" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows]
        if rows:
            sections.append(Section(heading=f"{heading} (table)", text="\n".join(rows)))
    return Document(name=path.name, path=str(path), kind="docx", sample=_is_sample(path), sections=sections)


def load_csv(path: Path) -> tuple[Document, list[FaqRow]]:
    """CSV FAQ format: intent,question,answer,keywords[,sample]."""
    sections: list[Section] = []
    faqs: list[FaqRow] = []
    file_is_sample = _is_sample(path)
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            question = (row.get("question") or "").strip()
            answer = (row.get("answer") or "").strip()
            if not question or not answer:
                continue
            intent = (row.get("intent") or "").strip()
            keywords = (row.get("keywords") or "").strip()
            row_sample = str(row.get("sample", "")).strip().lower() in {"1", "true", "yes"}
            sample = file_is_sample or row_sample
            sections.append(Section(heading=question, text=f"Q: {question}\nA: {answer}"))
            if intent:
                faqs.append(
                    FaqRow(
                        intent=intent,
                        question=question,
                        answer=answer,
                        keywords=keywords,
                        doc=path.name,
                        section=question,
                        sample=sample,
                    )
                )
    return (
        Document(name=path.name, path=str(path), kind="csv", sample=file_is_sample, sections=sections),
        faqs,
    )


# --- chunking -----------------------------------------------------------


def chunk_sections(
    sections: Iterable[Section], chunk_size: int = 900, overlap: int = 150
) -> list[tuple[str, str]]:
    """Character-window chunking that never crosses a section boundary."""
    if chunk_size <= 50:
        raise ValueError("chunk_size must be greater than 50 characters")
    overlap = max(0, min(overlap, chunk_size // 2))
    chunks: list[tuple[str, str]] = []
    for section in sections:
        text = section.text.strip()
        if not text:
            continue
        if len(text) <= chunk_size:
            chunks.append((section.heading, text))
            continue
        start = 0
        while start < len(text):
            end = min(start + chunk_size, len(text))
            if end < len(text):
                # prefer breaking on a paragraph or sentence boundary
                boundary = max(text.rfind("\n\n", start, end), text.rfind(". ", start, end))
                if boundary > start + chunk_size // 2:
                    end = boundary + 1
            piece = text[start:end].strip()
            if piece:
                chunks.append((section.heading, piece))
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
    return chunks


# --- index build --------------------------------------------------------


def _load_all(knowledge_dir: Path) -> tuple[list[Document], list[FaqRow], list[str]]:
    documents: list[Document] = []
    faqs: list[FaqRow] = []
    skipped: list[str] = []
    for path in sorted(knowledge_dir.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            skipped.append(f"{path.name} (unsupported type)")
            continue
        try:
            if suffix in {".md", ".markdown"}:
                documents.append(load_markdown(path))
            elif suffix == ".txt":
                documents.append(load_text(path))
            elif suffix == ".pdf":
                documents.append(load_pdf(path))
            elif suffix == ".docx":
                documents.append(load_docx(path))
            elif suffix == ".csv":
                document, rows = load_csv(path)
                documents.append(document)
                faqs.extend(rows)
        except Exception as exc:  # noqa: BLE001 - one bad file must not break ingest
            skipped.append(f"{path.name} ({type(exc).__name__}: {exc})")
    return documents, faqs, skipped


def build_index(
    settings: Settings,
    store: Store | None = None,
    embedder: Embedder | None = None,
) -> IngestReport:
    started = time.perf_counter()
    embedder = embedder or Embedder(settings)
    documents, faqs, skipped = _load_all(settings.knowledge_dir)
    records: list[dict[str, object]] = []
    texts: list[str] = []
    for document in documents:
        for position, (heading, text) in enumerate(
            chunk_sections(document.sections, settings.chunk_size, settings.chunk_overlap)
        ):
            chunk_id = f"{document.name}#{position}"
            records.append(
                {
                    "chunk_id": chunk_id,
                    "doc": document.name,
                    "section": heading,
                    "text": text,
                    "sample": document.sample,
                    "kind": document.kind,
                }
            )
            texts.append(f"{document.name} {heading}\n{text}")

    if not records:
        raise RuntimeError(
            f"no indexable content found in {settings.knowledge_dir} (supported: .md .txt .pdf .docx .csv)"
        )

    settings.index_dir.mkdir(parents=True, exist_ok=True)
    embedder.fit_documents(texts)  # learned IDF for the local-tfidf provider
    embedder.save_state(settings.index_dir)
    vectors = embedder.embed_documents(texts)

    with (settings.index_dir / "chunks.jsonl.tmp").open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    (settings.index_dir / "chunks.jsonl.tmp").replace(settings.index_dir / "chunks.jsonl")

    import scipy.sparse as sp

    if sp.issparse(vectors):
        # Lexical provider: sparse TF-IDF matrix (tiny on disk, exact cosine).
        sp.save_npz(settings.index_dir / "vectors.npz", vectors.tocsr())
        backend = "sparse-cosine"
    else:
        try:
            import faiss

            index = faiss.IndexFlatIP(int(vectors.shape[1]))
            index.add(vectors.astype("float32"))
            faiss.write_index(index, str(settings.index_dir / "faiss.index.tmp"))
            (settings.index_dir / "faiss.index.tmp").replace(settings.index_dir / "faiss.index")
            backend = "faiss"
        except Exception:  # noqa: BLE001 - numpy fallback keeps ingest working
            vectors.astype("float32").tofile(settings.index_dir / "vectors.npy")
            backend = "numpy"

    manifest = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "documents": len(documents),
        "chunks": len(records),
        "dim": int(vectors.shape[1]),
        "backend": backend,
        "embed_provider": embedder.provider,
        "embed_model": embedder.model,
        "fingerprint": embedder.fingerprint(),
        "chunk_size": settings.chunk_size,
        "chunk_overlap": settings.chunk_overlap,
        "sample_documents": sum(1 for doc in documents if doc.sample),
        "knowledge_dir": str(settings.knowledge_dir),
    }
    (settings.index_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    faq_count = 0
    if store is not None and faqs:
        store.clear_faqs(curated_only=True)
        for row in faqs:
            store.upsert_faq(
                intent=row.intent,
                question=row.question,
                answer=row.answer,
                citations=[{"doc": row.doc, "section": row.section}],
                keywords=row.keywords,
                curated=True,
            )
            faq_count += 1

    return IngestReport(
        documents=len(documents),
        chunks=len(records),
        seconds=time.perf_counter() - started,
        faqs=faq_count,
        skipped=skipped,
        provider=embedder.provider,
        model=embedder.model,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild the intern knowledge-base index")
    parser.add_argument("--knowledge", help="knowledge directory (default: KNOWLEDGE_DIR)")
    parser.add_argument("--index", help="index output directory (default: INDEX_DIR)")
    parser.add_argument("--db", help="sqlite path for curated FAQs (default: DB_PATH)")
    parser.add_argument("--no-faqs", action="store_true", help="skip curated FAQ upsert")
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.knowledge:
        settings.knowledge_dir = Path(args.knowledge)
    if args.index:
        settings.index_dir = Path(args.index)
    if args.db:
        settings.db_path = Path(args.db)

    store = None if args.no_faqs else Store(settings.db_path)
    report = build_index(settings, store=store)
    print(json.dumps(report.as_dict(), indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
