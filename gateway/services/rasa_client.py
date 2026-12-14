"""Rasa REST client (intent routing + dialogue responses).

Two Rasa endpoints are used, on purpose:

* ``POST /model/parse``          - NLU only. Returns the ranked intent with a confidence
                                   score, which the gateway needs for the 0.8 FAQ gate.
* ``POST /webhooks/rest/webhook`` - runs the dialogue (rules, stories, forms) and returns
                                   the bot's replies/quick replies for this turn.

Both are HTTP timeouts + one retry; any failure marks Rasa ``down`` and the gateway
falls back to the RAG path instead of erroring out.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import requests

from .settings import Settings

logger = logging.getLogger(__name__)

# A form's validation message / re-prompt is still dialogue. These prefixes cover
# the prompts in rasa/domain.yml without needing a tracker round-trip.
_FORM_PROMPT_PREFIXES = (
    "which ",
    "what are you submitting",
    "please ",
    "the sample internship",
    "do you need",
    "accepted deliverable",
    "for your completion request",
    "for your experience request",
    "here is your submission checklist",
)


def _looks_like_form_prompt(replies: Sequence[str]) -> bool:
    return any(
        reply.strip().lower().startswith(prefix) for reply in replies for prefix in _FORM_PROMPT_PREFIXES
    )


@dataclass
class RasaResult:
    available: bool
    intent: str = "nlu_fallback"
    confidence: float = 0.0
    entities: list[dict[str, Any]] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)
    buttons: list[dict[str, str]] = field(default_factory=list)
    error: str | None = None
    latency_ms: int = 0
    dialogue: bool = False
    dialogue_source: str = "faq"
    citations: list[dict[str, str]] = field(default_factory=list)


class IntentRouter(Protocol):
    """Interface shared by the Rasa client and the optional Dialogflow adapter."""

    name: str

    def route(self, message: str, session_id: str) -> RasaResult: ...

    def health(self) -> dict[str, Any]: ...


class RasaClient:
    name = "rasa"

    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        self.settings = settings
        self.base_url = settings.rasa_base_url
        self._session = session or requests.Session()
        self._healthy: bool | None = None
        self._last_check = 0.0

    # -- low level -------------------------------------------------------
    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        try:
            response = self._session.post(
                f"{self.base_url}{path}",
                json=payload,
                timeout=self.settings.rasa_timeout,
            )
            if response.status_code >= 500:
                raise requests.HTTPError(f"{response.status_code} from Rasa {path}")
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            # No retry: under load a retry doubles the wait. The gateway falls back
            # to FAQ/RAG, which is the right behaviour for a saturated Rasa process.
            raise RuntimeError(f"Rasa call {path} failed: {exc}") from exc

    # -- public API ------------------------------------------------------
    def parse(self, message: str) -> dict[str, Any]:
        return self._post("/model/parse", {"text": message})

    def respond(self, message: str, session_id: str) -> list[dict[str, Any]]:
        return self._post(
            "/webhooks/rest/webhook",
            {"sender": session_id, "message": message},
        )

    def route(self, message: str, session_id: str) -> RasaResult:
        if not self.settings.rasa_enabled:
            return RasaResult(available=False, error="rasa_disabled")
        started = time.perf_counter()
        try:
            parsed = self.parse(message)
        except RuntimeError as exc:
            logger.warning("Rasa NLU unavailable: %s", exc)
            self._healthy = False
            return RasaResult(available=False, error=str(exc))

        intent_block = parsed.get("intent") or {}
        intent = str(intent_block.get("name") or "nlu_fallback")
        try:
            confidence = float(intent_block.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        entities = [
            {
                "entity": item.get("entity"),
                "value": item.get("value"),
                "confidence": item.get("confidence_entity"),
            }
            for item in (parsed.get("entities") or [])
            if isinstance(item, dict)
        ]

        replies: list[str] = []
        buttons: list[dict[str, str]] = []
        citations: list[dict[str, str]] = []
        dialogue_source = "faq"
        knowledge_signal = False
        try:
            # Rasa's webhook response already contains every bot message and button.
            # A separate tracker GET is not needed for routing (it was pure overhead:
            # one extra HTTP round-trip plus a SQLite query per message).
            for message_block in self.respond(message, session_id):
                if not isinstance(message_block, dict):
                    continue
                custom = message_block.get("custom") or {}
                if isinstance(custom, dict):
                    knowledge_signal = knowledge_signal or custom.get("gateway_route") == "knowledge"
                    if custom.get("gateway_source") in ("faq", "rag", "fallback"):
                        dialogue_source = custom["gateway_source"]
                    for citation in custom.get("citations", []):
                        if isinstance(citation, dict) and citation.get("doc") and citation.get("section"):
                            citations.append(
                                {"doc": str(citation["doc"]), "section": str(citation["section"])}
                            )
                if message_block.get("text"):
                    replies.append(str(message_block["text"]))
                for button in message_block.get("buttons") or []:
                    if isinstance(button, dict) and button.get("title"):
                        buttons.append(
                            {
                                "title": str(button["title"]),
                                "payload": str(button.get("payload") or button["title"]),
                            }
                        )
        except (RuntimeError, requests.RequestException, ValueError) as exc:
            # NLU worked but dialogue failed: still usable, RAG path will answer.
            logger.warning("Rasa dialogue unavailable: %s", exc)
            replies = []
            self._healthy = False
            return RasaResult(available=False, error=str(exc))

        self._healthy = True
        control_intents = {
            "greet",
            "goodbye",
            "thank_you",
            "bot_challenge",
            "contact_human",
            "task_submission_guide",
            "certificate_query",
            "cancel",
        }
        # Slot fills that belong to a Rasa form. The form's final guidance is a bot
        # message on one of these intents, so it must be shown rather than replaced
        # by a gateway RAG answer.
        form_fill_intents = {"inform_task", "inform_deliverable", "inform_certificate"}
        dialogue = (
            bool(replies)
            and not knowledge_signal
            and (intent in control_intents or intent in form_fill_intents or _looks_like_form_prompt(replies))
        )
        return RasaResult(
            available=True,
            intent=intent,
            confidence=confidence,
            entities=entities,
            replies=replies,
            buttons=buttons,
            latency_ms=int((time.perf_counter() - started) * 1000),
            dialogue=dialogue,
            dialogue_source=dialogue_source,
            citations=citations,
        )

    def health(self, max_age_seconds: float = 10.0) -> dict[str, Any]:
        now = time.monotonic()
        if self._healthy is not None and now - self._last_check < max_age_seconds:
            return {"status": "ok" if self._healthy else "down", "url": self.base_url}
        self._last_check = now
        if not self.settings.rasa_enabled:
            self._healthy = False
            return {"status": "down", "url": self.base_url, "error": "disabled"}
        try:
            response = self._session.get(self.base_url + "/", timeout=2.0)
            self._healthy = response.status_code < 500
        except requests.RequestException as exc:
            logger.info("Rasa health check failed: %s", exc)
            self._healthy = False
        return {
            "status": "ok" if self._healthy else "down",
            "url": self.base_url,
        }
