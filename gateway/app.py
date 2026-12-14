"""Flask gateway: chat API, admin API, health checks, widget hosting.

Run locally:      python -m gateway.app
Production:       gunicorn -w 2 -b 0.0.0.0:8000 "gateway.app:create_app()"
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify, redirect, request, send_from_directory
from pydantic import ValidationError
from werkzeug.exceptions import HTTPException

from .routes.admin import admin_bp
from .routes.chat import chat_bp
from .routes.internal import internal_bp
from .schemas import HealthResponse
from .services.chat_service import ChatService
from .services.embeddings import Embedder
from .services.llm import LLMClient
from .services.rag import RagEngine
from .services.rasa_client import RasaClient
from .services.security import SlidingWindowRateLimiter
from .services.settings import Settings, get_settings
from .services.store import Store

logger = logging.getLogger(__name__)


@dataclass
class Services:
    settings: Settings
    store: Store
    embedder: Embedder
    llm: LLMClient
    rag: RagEngine
    router: Any
    chat_service: ChatService
    rate_limiter: SlidingWindowRateLimiter
    router_name: str = "rasa"


def build_services(settings: Settings) -> Services:
    store = Store(settings.db_path)
    embedder = Embedder(settings)
    llm = LLMClient(settings)
    rag = RagEngine(settings, embedder, llm)
    rasa = RasaClient(settings)
    from .adapters.dialogflow_adapter import build_router

    router = build_router(settings, rasa)
    chat_service = ChatService(settings, store, rag, router)
    limiter = SlidingWindowRateLimiter(
        requests_per_minute=settings.rate_limit_per_minute,
        burst=settings.rate_limit_burst,
    )
    return Services(
        settings=settings,
        store=store,
        embedder=embedder,
        llm=llm,
        rag=rag,
        router=router,
        chat_service=chat_service,
        rate_limiter=limiter,
        router_name=getattr(router, "name", "rasa"),
    )


def create_app(settings: Settings | None = None) -> Flask:
    settings = settings or get_settings()
    logging.basicConfig(
        level=logging.INFO if settings.app_env != "development" else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    app = Flask(__name__, static_folder=None)
    # Uploads need a larger ceiling; JSON bodies are capped separately below.
    app.config["MAX_CONTENT_LENGTH"] = max(settings.max_upload_bytes, 64 * 1024)
    app.config["JSON_SORT_KEYS"] = False

    services = build_services(settings)
    app.extensions["settings"] = services.settings
    app.extensions["store"] = services.store
    app.extensions["rag"] = services.rag
    app.extensions["llm"] = services.llm
    app.extensions["router"] = services.router
    app.extensions["chat_service"] = services.chat_service
    app.extensions["rate_limiter"] = services.rate_limiter
    app.extensions["services"] = services

    app.register_blueprint(chat_bp)
    app.register_blueprint(internal_bp)
    app.register_blueprint(admin_bp)

    # -- health --------------------------------------------------------
    @app.get("/health")
    def health():
        rasa_health = services.router.health()
        llm_health = services.llm.health()
        payload = HealthResponse(
            gateway="ok",
            rasa="ok" if rasa_health.get("status") == "ok" else "down",
            llm="ok" if llm_health.get("available") and settings.llm_configured else "down",
            detail={
                "gateway": {
                    "index_ready": services.rag.is_ready,
                    "index_chunks": services.rag.chunk_count,
                    "index_stale": services.rag.index_is_stale(),
                    "router": services.router_name,
                },
                "rasa": rasa_health,
                "llm": llm_health,
                "config": settings.public_dict(),
            },
        )
        return jsonify(payload.model_dump()), 200

    # -- widget hosting (one script tag) -------------------------------
    @app.get("/chat-widget.js")
    def widget_script():
        response = send_from_directory(
            str(settings_widget_dir()), "chat-widget.js", mimetype="text/javascript"
        )
        response.headers["Cache-Control"] = "public, max-age=300"
        return response

    @app.get("/demo")
    def demo_page():
        return send_from_directory(str(settings_widget_dir()), "demo.html")

    @app.get("/")
    def index():
        return redirect("/demo")

    # -- CORS for the embeddable widget --------------------------------
    @app.before_request
    def limit_json_body():
        """JSON requests stay small; only /admin/upload may send a larger body."""
        if request.path.startswith("/admin/upload"):
            return None
        length = request.content_length or 0
        if length > 64 * 1024:
            return (
                jsonify({"error": "payload_too_large", "detail": "JSON body exceeds 64 KB"}),
                413,
            )
        return None

    @app.after_request
    def add_security_headers(response):
        origin = request.headers.get("Origin", "")
        allowed = settings.cors_origins
        if origin and "*" in allowed:
            response.headers["Access-Control-Allow-Origin"] = "*"
        elif origin and origin in allowed:
            response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Admin-Token, X-Internal-Token"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if response.mimetype == "text/html":
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "connect-src 'self'; frame-ancestors 'self'",
            )
        return response

    @app.errorhandler(ValidationError)
    def handle_validation_error(exc: ValidationError):
        return jsonify({"error": "validation_error", "detail": exc.errors()}), 400

    @app.errorhandler(413)
    def handle_too_large(_exc):
        return (
            jsonify(
                {
                    "error": "payload_too_large",
                    "detail": f"request body exceeds {settings.max_upload_bytes} bytes",
                }
            ),
            413,
        )

    @app.errorhandler(404)
    def handle_not_found(_exc):
        return jsonify({"error": "not_found", "path": request.path}), 404

    @app.errorhandler(HTTPException)
    def handle_http_error(exc: HTTPException):
        return jsonify({"error": exc.name.lower().replace(" ", "_")}), exc.code or 500

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception):  # pragma: no cover - safety net
        logger.exception("Unhandled error on %s", request.path)
        return jsonify({"error": "internal_error"}), 500

    logger.info(
        "gateway ready: llm=%s embed=%s router=%s index_ready=%s",
        services.llm.provider_name,
        settings.embed_provider,
        services.router_name,
        services.rag.is_ready,
    )
    return app


def settings_widget_dir():
    from pathlib import Path

    configured = Path(os.getenv("WIDGET_DIR", str(Path(__file__).resolve().parents[1] / "widget")))
    if configured.exists():
        return configured
    fallback = Path(__file__).resolve().parents[1] / "widget"
    return fallback


app = create_app()


if __name__ == "__main__":  # pragma: no cover
    settings = get_settings()
    app.run(host=settings.host, port=settings.port, debug=False)
