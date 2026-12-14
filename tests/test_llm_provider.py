"""OpenAI provider behaviour with a stubbed HTTP layer (no network, no key needed)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from gateway.services.llm import (
    Chunk,
    LLMError,
    LLMOutputError,
    OpenAIProvider,
    UsageLogger,
)
from gateway.services.settings import Settings


class StubCompletions:
    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        content = self.contents.pop(0)
        if isinstance(content, Exception):
            raise content
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=11, completion_tokens=7),
        )


def make_provider(tmp_path, contents, max_retries=2):
    settings = Settings()
    settings.openai_api_key = "sk-test-not-real"
    settings.openai_max_retries = max_retries
    settings.usage_log_path = tmp_path / "usage.jsonl"
    provider = OpenAIProvider(settings, UsageLogger(settings.usage_log_path))
    stub = StubCompletions(contents)
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=stub))
    return provider, stub, settings


CONTEXT = [
    Chunk(chunk_id="c1", doc="SAMPLE_a.md", section="Deadlines", text="Due Sunday 23:59 PKT.", score=0.8)
]


def test_valid_json_is_returned_and_logged(tmp_path):
    payload = json.dumps(
        {
            "answer": "Tasks are due Sunday 23:59 PKT.",
            "citations": [{"doc": "SAMPLE_a.md", "section": "Deadlines"}],
            "grounded": True,
            "used_chunk_ids": ["c1"],
        }
    )
    provider, stub, settings = make_provider(tmp_path, [payload])
    result = provider.generate("sys", "user", CONTEXT)
    assert result.structured.grounded is True
    assert result.prompt_tokens == 11
    assert stub.calls == 1
    logged = (tmp_path / "usage.jsonl").read_text().strip().splitlines()
    assert len(logged) == 1
    assert json.loads(logged[0])["ok"] is True


def test_malformed_json_triggers_one_repair_attempt(tmp_path):
    good = json.dumps({"answer": "ok", "citations": [], "grounded": True, "used_chunk_ids": []})
    provider, stub, _ = make_provider(tmp_path, ["this is not json", good])
    result = provider.generate("sys", "user", CONTEXT)
    assert result.repaired is True
    assert stub.calls == 2


def test_schema_violation_after_repair_raises_output_error(tmp_path):
    bad = json.dumps({"answer": "", "citations": [], "grounded": True})
    provider, stub, _ = make_provider(tmp_path, [bad, bad], max_retries=2)
    with pytest.raises(LLMOutputError):
        provider.generate("sys", "user", CONTEXT)
    assert stub.calls == 2


def test_transport_error_is_retried_then_raised(tmp_path):
    good = json.dumps({"answer": "retried", "citations": [], "grounded": True, "used_chunk_ids": []})
    provider, stub, _ = make_provider(tmp_path, [RuntimeError("connection reset"), good], max_retries=2)
    result = provider.generate("sys", "user", CONTEXT)
    assert result.structured.answer == "retried"
    assert stub.calls == 2


def test_usage_log_records_failures(tmp_path):
    provider, _, settings = make_provider(
        tmp_path, [RuntimeError("boom"), RuntimeError("boom")], max_retries=2
    )
    with pytest.raises(LLMError):
        provider.generate("sys", "user", CONTEXT)
    lines = settings.usage_log_path.read_text().strip().splitlines()
    assert any(json.loads(line)["ok"] is False for line in lines)


def test_circuit_breaker_opens_after_repeated_failures(tmp_path):
    from gateway.services.llm import LLMClient

    settings = Settings()
    settings.openai_api_key = "sk-test-not-real"
    settings.llm_provider = "openai"  # resolution happens in Settings.__init__
    settings.openai_max_retries = 1
    settings.usage_log_path = tmp_path / "usage.jsonl"
    client = LLMClient(settings)

    def boom(*args, **kwargs):
        raise LLMError("down")

    client._provider.generate = boom  # type: ignore[method-assign]
    for _ in range(3):
        with pytest.raises(LLMError):
            client.generate("q", CONTEXT)
    assert client.available is False


# --- Groq provider -------------------------------------------------------


def _groq_provider(tmp_path, contents, max_retries=2):
    from gateway.services.llm import GroqProvider

    settings = Settings()
    settings.groq_api_key = "gsk-test-not-real"
    settings.groq_max_retries = max_retries
    provider = object.__new__(GroqProvider)
    provider.settings = settings
    provider.model = settings.groq_chat_model
    provider._usage_logger = UsageLogger(tmp_path / "usage.jsonl")
    stub = StubCompletions(contents)
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=stub))
    return provider, stub


def test_groq_provider_parses_json_and_logs_usage(tmp_path):
    payload = json.dumps(
        {
            "answer": "Tasks are due Sunday 23:59 PKT.",
            "citations": [{"doc": "SAMPLE_a.md", "section": "Deadlines"}],
            "grounded": True,
            "used_chunk_ids": ["c1"],
        }
    )
    provider, stub = _groq_provider(tmp_path, [payload])
    result = provider.generate("sys", "user", CONTEXT)
    assert result.provider == "groq"
    assert result.structured.grounded is True
    assert result.prompt_tokens == 11
    assert stub.calls == 1
    logged = (tmp_path / "usage.jsonl").read_text().strip().splitlines()
    assert json.loads(logged[0])["provider"] == "groq"


def test_groq_provider_repairs_invalid_json_once(tmp_path):
    good = json.dumps({"answer": "ok", "citations": [], "grounded": True, "used_chunk_ids": []})
    provider, stub = _groq_provider(tmp_path, ["not json", good])
    result = provider.generate("sys", "user", CONTEXT)
    assert result.repaired is True
    assert stub.calls == 2


def test_settings_select_groq_when_only_groq_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.setenv("EMBED_PROVIDER", "local-tfidf")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-live-ish")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings()
    assert settings.llm_provider == "groq"
    assert settings.llm_configured is True


def test_settings_fall_back_to_offline_without_keys(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings()
    assert settings.llm_provider == "offline"
    assert settings.llm_configured is False
