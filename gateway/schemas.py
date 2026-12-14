"""Pydantic request/response models - the API contract, enforced at the boundary."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Source = Literal["faq", "rag", "fallback", "conversation"]
Rating = Literal["up", "down"]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    message: str = Field(min_length=1, max_length=1000)

    @field_validator("message")
    @classmethod
    def message_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class Citation(BaseModel):
    doc: str
    section: str


class Button(BaseModel):
    title: str
    payload: str


class ChatResponse(BaseModel):
    """Contract: {reply, source, citations, confidence, buttons?}.

    Additive, documented fields: message_id (needed for /api/feedback), intent,
    stage, degraded, sample_content, latency_ms.
    """

    reply: str
    source: Source
    citations: list[Citation] = Field(default_factory=list)
    confidence: float = 0.0
    buttons: list[Button] = Field(default_factory=list)
    message_id: str
    session_id: str
    intent: str | None = None
    stage: str = "answer"
    degraded: bool = False
    sample_content: bool = False
    latency_ms: int = 0
    mode: str = "rag"
    classified_as: str | None = None


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    rating: Rating
    comment: str | None = Field(default=None, max_length=500)


class PromoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=500)
    answer: str = Field(min_length=3, max_length=2000)
    intent: str | None = Field(default=None, max_length=64)
    keywords: str | None = Field(default=None, max_length=300)


class InternalRagRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=1000)
    # Form summaries need a fast, deterministic answer: skip the LLM and use the
    # extractive provider so the Rasa action never blocks the webhook.
    fast: bool = False


class HealthComponent(BaseModel):
    status: Literal["ok", "down", "degraded"]


class HealthResponse(BaseModel):
    gateway: Literal["ok"]
    rasa: Literal["ok", "down"]
    llm: Literal["ok", "down"]
    detail: dict[str, object] = Field(default_factory=dict)
