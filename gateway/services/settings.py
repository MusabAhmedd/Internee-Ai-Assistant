"""Central configuration for the gateway.

Every tunable lives here. Values come from, in order of precedence:
1. environment variables (12-factor, used in docker-compose / Render / Railway),
2. /config/rag_config.json (versioned retrieval + routing defaults),
3. safe baked-in defaults.

No secrets are ever read from the JSON file: tokens and API keys are env-only.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv

load_dotenv(override=False)

REPO_ROOT = Path(__file__).resolve().parents[2]

ProviderName = Literal["openai", "groq", "offline", "local-tfidf"]

# Documents an administrator may add through the dashboard. Deliberately excludes
# executable and script formats; the content is still treated as untrusted text.
DEFAULT_UPLOAD_EXTENSIONS = (".md", ".markdown", ".txt", ".pdf", ".docx", ".csv")


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None or value.strip() == "" else value.strip()


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:  # pragma: no cover - covered by config test
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:  # pragma: no cover
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _load_json_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


class Settings:
    """Immutable-ish settings object built once per process."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or Path(
            _env_str("RAG_CONFIG_PATH", str(REPO_ROOT / "config" / "rag_config.json"))
        )
        cfg = _load_json_config(self.config_path)
        retrieval = cfg.get("retrieval", {})
        chunking = cfg.get("chunking", {})
        rate = cfg.get("rate_limit", {})

        # --- service identity / networking -------------------------------
        self.app_env = _env_str("APP_ENV", "development")
        self.host = _env_str("HOST", "0.0.0.0")
        self.port = _env_int("PORT", 8000)
        self.rasa_base_url = _env_str("RASA_BASE_URL", "http://localhost:5005").rstrip("/")
        self.rasa_timeout = _env_float("RASA_TIMEOUT_SECONDS", 8.0)
        self.rasa_enabled = _env_bool("RASA_ENABLED", True)

        # --- paths --------------------------------------------------------
        self.knowledge_dir = Path(_env_str("KNOWLEDGE_DIR", str(REPO_ROOT / "knowledge")))
        self.data_dir = Path(_env_str("DATA_DIR", str(REPO_ROOT / "data")))
        self.index_dir = Path(_env_str("INDEX_DIR", str(self.data_dir / "index")))
        self.db_path = Path(_env_str("DB_PATH", str(self.data_dir / "chat.sqlite3")))
        self.prompt_path = Path(
            _env_str("RAG_PROMPT_PATH", str(REPO_ROOT / "gateway" / "prompts" / "rag_answer.md"))
        )
        self.log_dir = Path(_env_str("LOG_DIR", str(REPO_ROOT / "logs")))
        self.usage_log_path = self.log_dir / "llm_usage.jsonl"

        # --- providers ----------------------------------------------------
        self.openai_api_key = os.getenv("OPENAI_API_KEY", "")
        self.openai_chat_model = _env_str("OPENAI_CHAT_MODEL", "gpt-4o-mini")
        self.openai_embed_model = _env_str("OPENAI_EMBED_MODEL", "text-embedding-3-small")
        self.openai_timeout = _env_float(
            "OPENAI_TIMEOUT_SECONDS", float(cfg.get("openai_timeout_seconds", 20))
        )
        self.openai_max_retries = _env_int("OPENAI_MAX_RETRIES", int(cfg.get("openai_max_retries", 3)))
        # Groq (OpenAI-compatible chat completions; no embedding endpoint)
        self.groq_api_key = os.getenv("GROQ_API_KEY", "")
        self.groq_chat_model = _env_str("GROQ_CHAT_MODEL", "openai/gpt-oss-20b")
        self.groq_base_url = _env_str("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
        self.groq_timeout = _env_float("GROQ_TIMEOUT_SECONDS", 20.0)
        self.groq_max_retries = _env_int("GROQ_MAX_RETRIES", 3)
        self.llm_provider = self._resolve_provider(
            _env_str("LLM_PROVIDER", "auto"), allow={"auto", "openai", "groq", "offline"}
        )
        self.embed_provider = self._resolve_provider(
            _env_str("EMBED_PROVIDER", "auto"), allow={"auto", "openai", "local-tfidf"}
        )
        if self.llm_provider == "auto":
            if self.openai_api_key:
                self.llm_provider = "openai"
            elif self.groq_api_key:
                self.llm_provider = "groq"
            else:
                self.llm_provider = "offline"
        if self.embed_provider == "auto":
            self.embed_provider = "openai" if self.openai_api_key else "local-tfidf"
        if self.llm_provider == "openai" and not self.openai_api_key:
            self.llm_provider = "offline"
            self.degraded_reason = "OPENAI_API_KEY missing; using offline extractive provider"
        elif self.llm_provider == "groq" and not self.groq_api_key:
            self.llm_provider = "offline"
            self.degraded_reason = "GROQ_API_KEY missing; using offline extractive provider"
        else:
            self.degraded_reason = ""

        # --- routing / retrieval -----------------------------------------
        self.faq_intent_confidence_threshold = _env_float(
            "FAQ_INTENT_CONFIDENCE_THRESHOLD",
            float(cfg.get("faq_intent_confidence_threshold", 0.8)),
        )
        # Deterministic lexical FAQ match (used when Rasa is down or unsure).
        self.faq_match_threshold = _env_float("FAQ_MATCH_THRESHOLD", 0.8)
        self.rag_top_k = _env_int("RAG_TOP_K", int(retrieval.get("top_k", 4)))
        thresholds = retrieval.get("similarity_threshold", {})
        default_threshold = float(thresholds.get(self.embed_provider, 0.35))
        self.rag_similarity_threshold = _env_float("RAG_SIMILARITY_THRESHOLD", default_threshold)
        self.chunk_size = _env_int("CHUNK_SIZE", int(chunking.get("chunk_size", 900)))
        self.chunk_overlap = _env_int("CHUNK_OVERLAP", int(chunking.get("chunk_overlap", 150)))
        self.prompt_version = str(cfg.get("prompt_version", "v1"))

        # --- safety -------------------------------------------------------
        self.admin_token = os.getenv("ADMIN_TOKEN", "")
        self.internal_token = os.getenv("INTERNAL_TOKEN", "")
        self.rate_limit_per_minute = _env_int(
            "RATE_LIMIT_PER_MINUTE", int(rate.get("requests_per_minute", 30))
        )
        self.rate_limit_burst = _env_int("RATE_LIMIT_BURST", int(rate.get("burst", 10)))
        self.max_message_chars = _env_int("MAX_MESSAGE_CHARS", 1000)
        self.max_session_id_chars = _env_int("MAX_SESSION_ID_CHARS", 64)
        self.log_pii = _env_bool("LOG_PII", False)
        self.cors_origins = [
            origin.strip() for origin in _env_str("CORS_ALLOWED_ORIGINS", "*").split(",") if origin.strip()
        ]
        # Only read X-Forwarded-For when the app is explicitly behind a trusted proxy.
        self.trust_proxy = _env_bool("TRUST_PROXY", False)
        self.max_upload_bytes = _env_int("MAX_UPLOAD_BYTES", 5 * 1024 * 1024)
        self.allowed_upload_extensions = tuple(
            extension.strip().lower()
            for extension in _env_str("UPLOAD_EXTENSIONS", ",".join(DEFAULT_UPLOAD_EXTENSIONS)).split(",")
            if extension.strip()
        )
        self.escalation_contact = _env_str(
            "ESCALATION_CONTACT",
            "Internee.pk intern support (SAMPLE value - configure ESCALATION_CONTACT)",
        )
        self.refusal_message = _env_str(
            "RAG_REFUSAL_MESSAGE",
            "I could not find that in the Interns knowledge base, so I will not guess. "
            "Please contact intern support for help.",
        )
        self.demo_mode = _env_bool("DEMO_MODE", True)

    @staticmethod
    def _resolve_provider(raw: str, allow: set[str]) -> str:
        value = raw.strip().lower()
        if value not in allow:
            raise ValueError(f"provider must be one of {sorted(allow)}, got {raw!r}")
        return value

    # ------------------------------------------------------------------
    @property
    def llm_configured(self) -> bool:
        if self.llm_provider == "openai":
            return bool(self.openai_api_key)
        if self.llm_provider == "groq":
            return bool(self.groq_api_key)
        return False

    def is_degraded(self) -> bool:
        return not self.llm_configured

    def public_dict(self) -> dict[str, Any]:
        """Settings safe to expose on /health or in the admin UI (no secrets)."""
        return {
            "app_env": self.app_env,
            "llm_provider": self.llm_provider,
            "openai_chat_model": self.openai_chat_model,
            "groq_chat_model": self.groq_chat_model,
            "embed_provider": self.embed_provider,
            "openai_embed_model": self.openai_embed_model,
            "rag_top_k": self.rag_top_k,
            "rag_similarity_threshold": self.rag_similarity_threshold,
            "faq_intent_confidence_threshold": self.faq_intent_confidence_threshold,
            "faq_match_threshold": self.faq_match_threshold,
            "prompt_version": self.prompt_version,
            "degraded_reason": self.degraded_reason,
            "trust_proxy": self.trust_proxy,
            "cors_origins": self.cors_origins,
            "max_upload_bytes": self.max_upload_bytes,
            "allowed_upload_extensions": list(self.allowed_upload_extensions),
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """Used by tests that need to swap env vars between cases."""
    get_settings.cache_clear()
