"""Service-to-service endpoints used by Rasa custom actions.

Protected by a shared secret header (X-Internal-Token). When INTERNAL_TOKEN is not
configured, the endpoints answer 503 instead of running unauthenticated.
"""

from __future__ import annotations

import hmac

from flask import Blueprint, current_app, jsonify, request
from pydantic import ValidationError

from ..schemas import InternalRagRequest
from ..services.chat_service import ChatService
from ..services.settings import Settings

internal_bp = Blueprint("internal", __name__)


def _authorised(settings: Settings) -> bool:
    if not settings.internal_token:
        return False
    supplied = request.headers.get("X-Internal-Token", "")
    return hmac.compare_digest(supplied, settings.internal_token)


@internal_bp.post("/internal/rag")
def internal_rag():
    settings: Settings = current_app.extensions["settings"]
    if not settings.internal_token:
        return jsonify({"error": "internal_token_not_configured"}), 503
    if not _authorised(settings):
        return jsonify({"error": "unauthorised"}), 401
    payload = request.get_json(silent=True) or {}
    try:
        parsed = InternalRagRequest.model_validate(payload)
    except ValidationError as exc:
        return jsonify({"error": "validation_error", "detail": [e["msg"] for e in exc.errors()]}), 400

    service: ChatService = current_app.extensions["chat_service"]
    outcome = service.rag.answer(
        parsed.message, history=service._history(parsed.session_id), fast=parsed.fast
    )
    return (
        jsonify(
            {
                "reply": outcome.reply,
                "source": "fallback" if outcome.refused else "rag",
                "citations": outcome.citations,
                "confidence": round(outcome.best_score, 4),
                "degraded": outcome.degraded,
                "provider": outcome.provider,
                "model": outcome.model,
                "latency_ms": outcome.latency_ms,
            }
        ),
        200,
    )


@internal_bp.get("/internal/faq")
def internal_faq():
    settings: Settings = current_app.extensions["settings"]
    if not settings.internal_token:
        return jsonify({"error": "internal_token_not_configured"}), 503
    if not _authorised(settings):
        return jsonify({"error": "unauthorised"}), 401
    intent = request.args.get("intent", "").strip()
    store = current_app.extensions["store"]
    faq = store.get_faq(intent) if intent else None
    if not faq:
        return jsonify({"error": "not_found", "intent": intent}), 404
    return jsonify(faq), 200
