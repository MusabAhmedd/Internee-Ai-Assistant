"""Regression checks for configuration defects identified during review."""

from pathlib import Path

import yaml

from gateway.services.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def test_rasa_tracker_uses_supported_sql_type():
    endpoints = yaml.safe_load((ROOT / "rasa/endpoints.yml").read_text())
    assert endpoints["tracker_store"]["type"] == "SQL"
    assert endpoints["tracker_store"]["dialect"] == "sqlite"


def test_example_does_not_override_provider_threshold():
    lines = (ROOT / ".env.example").read_text().splitlines()
    assert not any(line.startswith("RAG_SIMILARITY_THRESHOLD=") for line in lines)


def test_local_threshold_default(monkeypatch):
    monkeypatch.delenv("RAG_SIMILARITY_THRESHOLD", raising=False)
    monkeypatch.setenv("EMBED_PROVIDER", "local-tfidf")
    assert Settings().rag_similarity_threshold == 0.2
