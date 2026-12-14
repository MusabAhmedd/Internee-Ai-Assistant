"""Admin API endpoints (token protected)."""

from __future__ import annotations

import hmac
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from pydantic import ValidationError
from werkzeug.utils import secure_filename

from ..schemas import PromoteRequest
from ..services.chat_service import ChatService
from ..services.ingest import build_index
from ..services.settings import Settings

admin_bp = Blueprint("admin", __name__)


def _settings() -> Settings:
    return current_app.extensions["settings"]


def _authorised() -> tuple[bool, str | None]:
    settings = _settings()
    if not settings.admin_token:
        return False, "admin_token_not_configured"
    supplied = request.headers.get("X-Admin-Token", "")
    if not hmac.compare_digest(supplied, settings.admin_token):
        return False, "unauthorised"
    return True, None


@admin_bp.post("/admin/reindex")
def reindex():
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    settings = _settings()
    store = current_app.extensions["store"]
    rag = current_app.extensions["rag"]
    try:
        report = build_index(settings, store=store, embedder=rag.embedder)
    except RuntimeError as exc:
        return jsonify({"error": "ingest_failed", "detail": str(exc)}), 400
    rag.load()
    body = report.as_dict()
    body["index_ready"] = rag.is_ready
    return jsonify(body), 200


@admin_bp.post("/admin/upload")
def upload_document():
    """Accept a single knowledge-base document and optionally reindex.

    Security: admin token, extension allow-list, size cap (Flask's
    MAX_CONTENT_LENGTH), sanitized basename, no path traversal, and an explicit
    ``confirm=true`` when the target file already exists.
    """
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    settings = _settings()

    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        return jsonify({"error": "missing_file", "detail": "attach a file field named 'file'"}), 400

    # Reject any path component outright instead of trying to sanitise it away.
    original = uploaded.filename
    if "/" in original or "\\" in original or original in {".", ".."}:
        return jsonify({"error": "invalid_filename"}), 400
    safe_name = secure_filename(original)
    if not safe_name:
        return jsonify({"error": "invalid_filename"}), 400

    extension = Path(safe_name).suffix.lower()
    if extension not in settings.allowed_upload_extensions:
        return (
            jsonify(
                {
                    "error": "unsupported_type",
                    "detail": f"allowed: {', '.join(settings.allowed_upload_extensions)}",
                }
            ),
            400,
        )

    knowledge_dir = Path(settings.knowledge_dir)
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    target = knowledge_dir / safe_name
    # Defense in depth: the resolved path must stay inside the knowledge dir.
    if target.resolve().parent != knowledge_dir.resolve():
        return jsonify({"error": "invalid_path"}), 400

    confirm = str(request.form.get("confirm", "")).strip().lower() in {"1", "true", "yes", "on"}
    if target.exists() and not confirm:
        return (
            jsonify(
                {
                    "error": "file_exists",
                    "detail": "set confirm=true to overwrite the existing document",
                    "file": safe_name,
                }
            ),
            409,
        )

    size = 0
    try:
        with target.open("wb") as handle:
            while True:
                chunk = uploaded.stream.read(64 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    handle.close()
                    target.unlink(missing_ok=True)
                    return (
                        jsonify(
                            {
                                "error": "file_too_large",
                                "detail": f"limit is {settings.max_upload_bytes} bytes",
                            }
                        ),
                        413,
                    )
                handle.write(chunk)
    except OSError as exc:
        target.unlink(missing_ok=True)
        return jsonify({"error": "write_failed", "detail": str(exc)}), 500

    body: dict[str, object] = {
        "stored": safe_name,
        "bytes": size,
        "reindexed": False,
    }
    if request.form.get("reindex", "true").strip().lower() in {"1", "true", "yes", "on"}:
        store = current_app.extensions["store"]
        rag = current_app.extensions["rag"]
        try:
            report = build_index(settings, store=store, embedder=rag.embedder)
        except RuntimeError as exc:
            body["reindex_error"] = str(exc)
            return jsonify(body), 200
        rag.load()
        body["reindexed"] = True
        body["index"] = report.as_dict()
        body["index"]["index_ready"] = rag.is_ready
    return jsonify(body), 201


@admin_bp.get("/admin/stats")
def stats():
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    store = current_app.extensions["store"]
    data = store.stats()
    data["top_questions"] = store.top_questions(limit=5)
    rag = current_app.extensions["rag"]
    data["index"] = {
        "ready": rag.is_ready,
        "chunks": rag.chunk_count,
        "stale": rag.index_is_stale(),
        "manifest": rag.manifest,
    }
    return jsonify(data), 200


def _limit(default: int = 100, maximum: int = 500) -> int:
    try:
        value = int(request.args.get("limit", default))
    except (TypeError, ValueError):
        return default
    return max(1, min(value, maximum))


@admin_bp.get("/admin/feedback")
def feedback():
    """Feedback review, including negative feedback with the reviewed answer."""
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    rating = request.args.get("rating")
    if rating is not None and rating not in {"up", "down"}:
        return jsonify({"error": "invalid_rating"}), 400
    store = current_app.extensions["store"]
    return (
        jsonify({"items": store.list_feedback(rating=rating, limit=_limit())}),
        200,
    )


@admin_bp.get("/admin/faqs")
def faqs():
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    store = current_app.extensions["store"]
    return jsonify({"items": store.list_faqs(limit=_limit(500))}), 200


@admin_bp.delete("/admin/faqs/<int:faq_id>")
def delete_faq(faq_id: int):
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    if str(request.args.get("confirm", "")).strip().lower() not in {"1", "true", "yes", "on"}:
        return (
            jsonify(
                {
                    "error": "confirm_required",
                    "detail": "pass ?confirm=true to delete a FAQ permanently",
                }
            ),
            400,
        )
    store = current_app.extensions["store"]
    if not store.delete_faq(faq_id):
        return jsonify({"error": "not_found"}), 404
    return jsonify({"deleted": faq_id}), 200


@admin_bp.get("/admin/config")
def config():
    """Non-secret configuration."""
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    return jsonify(_settings().public_dict()), 200


@admin_bp.get("/admin/health")
def admin_health():
    """Component health for the dashboard (no secrets)."""
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    services = current_app.extensions["services"]
    return (
        jsonify(
            {
                "gateway": "ok",
                "rasa": services.router.health(),
                "llm": services.llm.health(),
                "index": {
                    "ready": services.rag.is_ready,
                    "chunks": services.rag.chunk_count,
                    "stale": services.rag.index_is_stale(),
                    "manifest": services.rag.manifest,
                },
                "config": _settings().public_dict(),
            }
        ),
        200,
    )


@admin_bp.get("/admin/unanswered")
def unanswered():
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    store = current_app.extensions["store"]
    status = request.args.get("status", "open")
    if status not in {"open", "promoted", "dismissed"}:
        return jsonify({"error": "invalid_status"}), 400
    return jsonify({"items": store.list_unanswered(status=status)}), 200


@admin_bp.post("/admin/unanswered/<int:unanswered_id>/promote")
def promote(unanswered_id: int):
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    payload = request.get_json(silent=True) or {}
    try:
        parsed = PromoteRequest.model_validate(payload)
    except ValidationError as exc:
        return jsonify({"error": "validation_error", "detail": [e["msg"] for e in exc.errors()]}), 400
    service: ChatService = current_app.extensions["chat_service"]
    result = service.promote_unanswered(
        unanswered_id=unanswered_id,
        question=parsed.question,
        answer=parsed.answer,
        intent=parsed.intent,
        keywords=parsed.keywords,
    )
    if result is None:
        return jsonify({"error": "not_found"}), 404
    return jsonify(result), 201


@admin_bp.post("/admin/unanswered/<int:unanswered_id>/dismiss")
def dismiss(unanswered_id: int):
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    store = current_app.extensions["store"]
    if store.get_unanswered(unanswered_id) is None:
        return jsonify({"error": "not_found"}), 404
    store.resolve_unanswered(unanswered_id, "dismissed")
    return jsonify({"status": "dismissed"}), 200


@admin_bp.get("/admin/transcripts/<session_id>")
def transcripts(session_id: str):
    """Export a full conversation transcript for a session."""
    ok, reason = _authorised()
    if not ok:
        return jsonify({"error": reason}), 401 if reason == "unauthorised" else 503
    store = current_app.extensions["store"]
    messages = store.get_messages_by_session(session_id)
    if not messages:
        return jsonify({"error": "not_found", "detail": "No messages for session " + session_id}), 404
    return jsonify({"session_id": session_id, "messages": messages}), 200
