"""Public chat + feedback endpoints."""

from __future__ import annotations

import logging

from flask import Blueprint, Response, current_app, jsonify, request
from pydantic import ValidationError

from ..schemas import ChatRequest, FeedbackRequest
from ..services.chat_service import ChatService
from ..services.security import SlidingWindowRateLimiter

logger = logging.getLogger(__name__)
chat_bp = Blueprint("chat", __name__)


def _service() -> ChatService:
    return current_app.extensions["chat_service"]


def _limiter() -> SlidingWindowRateLimiter:
    return current_app.extensions["rate_limiter"]


def _client_key(session_id: str | None = None) -> str:
    settings = current_app.extensions["settings"]
    forwarded = request.headers.get("X-Forwarded-For", "")
    if settings.trust_proxy and forwarded:
        ip = forwarded.split(",")[0].strip()
    else:
        ip = request.remote_addr or "unknown"
    return f"{ip}:{session_id}" if session_id else ip


def _rate_limited(session_id: str | None = None) -> Response | None:
    allowed, retry_after = _limiter().allow(_client_key(session_id))
    if allowed:
        return None
    return (
        jsonify(
            {
                "error": "rate_limited",
                "detail": "Too many requests. Please wait a moment and try again.",
                "retry_after": retry_after,
            }
        ),
        429,
        {"Retry-After": str(int(max(1, retry_after)))},
    )


@chat_bp.post("/api/chat")
def api_chat():
    blocked = _rate_limited()
    if blocked is not None:
        return blocked
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"error": "invalid_json", "detail": "Body must be JSON"}), 400
    try:
        parsed = ChatRequest.model_validate(payload)
    except ValidationError as exc:
        return (
            jsonify(
                {
                    "error": "validation_error",
                    "detail": [error["msg"] for error in exc.errors()],
                }
            ),
            400,
        )
    response = _service().handle_message(
        session_id=parsed.session_id,
        message=parsed.message,
        user_agent=request.headers.get("User-Agent"),
    )
    return jsonify(response.model_dump()), 200


@chat_bp.post("/api/feedback")
def api_feedback():
    blocked = _rate_limited()
    if blocked is not None:
        return blocked
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"error": "invalid_json", "detail": "Body must be JSON"}), 400
    try:
        parsed = FeedbackRequest.model_validate(payload)
    except ValidationError as exc:
        return (
            jsonify({"error": "validation_error", "detail": [e["msg"] for e in exc.errors()]}),
            400,
        )
    service = _service()
    if not service.record_feedback(parsed.message_id, parsed.rating, parsed.comment):
        return jsonify({"error": "unknown_message_id"}), 404
    return Response(status=204)
