"""Shared pytest fixtures.

Two things make the tests fast and deterministic:
* Rasa is replaced by ``FakeRouter`` (same interface as ``RasaClient``), so no Rasa server
  is needed for the gateway test-suite.
* The knowledge index is built once per session from the real ``/knowledge`` folder into a
  temp directory; each test gets its own SQLite database.
"""

from __future__ import annotations

import csv
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pytest

# Keep the default suite deterministic and offline. Live provider checks live in
# scripts/live_smoke.py and the RAG evaluation, which are run explicitly.
os.environ.setdefault("LLM_PROVIDER", "offline")
os.environ.setdefault("EMBED_PROVIDER", "local-tfidf")

from gateway.app import create_app
from gateway.services.chat_service import ChatService
from gateway.services.embeddings import Embedder
from gateway.services.ingest import build_index
from gateway.services.llm import LLMClient
from gateway.services.rag import RagEngine
from gateway.services.rasa_client import RasaResult
from gateway.services.settings import Settings
from gateway.services.store import Store

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass
class FakeRouter:
    """Implements the IntentRouter protocol used by ChatService."""

    name: str = "fake"
    intent: str = "task_deadline"
    confidence: float = 0.95
    replies: list[str] = field(default_factory=list)
    buttons: list[dict[str, str]] = field(default_factory=list)
    available: bool = True
    dialogue: bool = False
    dialogue_source: str = "faq"
    citations: list[dict[str, str]] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)

    def route(self, message: str, session_id: str) -> RasaResult:
        self.calls.append((message, session_id))
        return RasaResult(
            available=self.available,
            intent=self.intent,
            confidence=self.confidence,
            replies=list(self.replies),
            buttons=list(self.buttons),
            dialogue=self.dialogue,
            dialogue_source=self.dialogue_source,
            citations=list(self.citations),
        )

    def health(self) -> dict[str, object]:
        return {"status": "ok" if self.available else "down", "url": "fake"}


@pytest.fixture(scope="session")
def index_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the vector index once for the whole test session."""
    target = tmp_path_factory.mktemp("index")
    settings = Settings()
    settings.knowledge_dir = REPO_ROOT / "knowledge"
    settings.index_dir = target
    settings.db_path = target / "session.sqlite3"
    store = Store(settings.db_path)
    report = build_index(settings, store=store)
    assert report.chunks > 0
    return target


@pytest.fixture(scope="session")
def session_index(index_dir: Path) -> Path:
    return index_dir


@pytest.fixture()
def settings(tmp_path: Path, session_index: Path) -> Settings:
    base = Settings()
    base.index_dir = session_index
    base.db_path = tmp_path / "chat.sqlite3"
    # Seed the per-test database with the curated FAQs produced by the session-scoped
    # ingest, so the FAQ path is available without re-ingesting for every test.
    seeded = session_index / "session.sqlite3"
    if seeded.exists() and not base.db_path.exists():
        # The store runs in WAL mode, so a plain file copy would miss the -wal
        # sidecar. Use the sqlite3 backup API instead.
        import sqlite3

        source = sqlite3.connect(str(seeded))
        try:
            target = sqlite3.connect(str(base.db_path))
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
    base.knowledge_dir = REPO_ROOT / "knowledge"
    base.admin_token = "test-admin-token"
    base.internal_token = "test-internal-token"
    base.rate_limit_per_minute = 240
    base.rate_limit_burst = 240
    base.escalation_contact = "SAMPLE support desk"
    return base


@pytest.fixture()
def router() -> FakeRouter:
    return FakeRouter()


@pytest.fixture()
def app(settings: Settings, router: FakeRouter):
    application = create_app(settings)
    application.extensions["chat_service"].router = router
    application.extensions["router"] = router
    application.config.update(TESTING=True)
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def store(settings: Settings) -> Store:
    return Store(settings.db_path)


@pytest.fixture()
def rag(settings: Settings) -> RagEngine:
    return RagEngine(settings, Embedder(settings), LLMClient(settings))


@pytest.fixture()
def admin_headers() -> dict[str, str]:
    return {"X-Admin-Token": "test-admin-token"}


@pytest.fixture()
def tiny_knowledge(tmp_path: Path) -> Path:
    """A miniature knowledge folder covering all four loaders."""
    knowledge = tmp_path / "knowledge"
    knowledge.mkdir()
    (knowledge / "SAMPLE_policy.md").write_text(
        "# Sample policy (SAMPLE)\n\n## Deadlines\n\nWeekly tasks are due on Sunday at 23:59 PKT.\n",
        encoding="utf-8",
    )
    (knowledge / "faq.csv").write_text(
        "intent,question,answer,keywords\n"
        "sample_intent,When is the deadline?,The deadline is Sunday 23:59 PKT.,deadline\n",
        encoding="utf-8",
    )
    return knowledge


@pytest.fixture()
def sample_chat(client, router: FakeRouter) -> dict[str, object]:
    router.intent = "task_deadline"
    router.confidence = 0.97
    response = client.post("/api/chat", json={"session_id": "sess-sample", "message": "when is the deadline"})
    assert response.status_code == 200, response.data
    return response.get_json()


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


__all__ = ["FakeRouter", "create_app", "ChatService", "shutil", "write_csv", "read_json"]
