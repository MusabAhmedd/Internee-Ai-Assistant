"""Optional Dialogflow ES adapter - same interface as ``RasaClient``.

Why it exists: proves the gateway is not welded to Rasa. Enable it with
``INTENT_ROUTER=dialogflow``. It speaks the public Dialogflow ES v2 REST API:

    POST https://dialogflow.googleapis.com/v2/projects/{project_id}/agent/sessions/{session}:detectIntent
    body: {"queryInput": {"text": {"text": ..., "languageCode": "en"}}}

HONEST LIMITATION (see docs/KNOWN_GAPS.md):
    Authentication uses a pre-minted OAuth2 access token supplied in
    ``DIALOGFLOW_ACCESS_TOKEN``. Minting that token from a service-account JSON key
    (JWT grant) is NOT_IMPLEMENTED here, and no Dialogflow agent/intents are committed
    to this repo - you must point it at your own project. The adapter is therefore
    exercised only by unit tests with a stubbed HTTP layer, never in the demo.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

import requests

from ..services.rasa_client import RasaResult

logger = logging.getLogger(__name__)

API_ROOT = "https://dialogflow.googleapis.com/v2"


@dataclass
class DialogflowConfig:
    project_id: str = ""
    language_code: str = "en"
    access_token: str = ""
    timeout: float = 8.0
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> DialogflowConfig:
        return cls(
            project_id=os.getenv("DIALOGFLOW_PROJECT_ID", "").strip(),
            language_code=os.getenv("DIALOGFLOW_LANGUAGE_CODE", "en").strip(),
            access_token=os.getenv("DIALOGFLOW_ACCESS_TOKEN", "").strip(),
            timeout=float(os.getenv("DIALOGFLOW_TIMEOUT_SECONDS", "8")),
        )


class DialogflowAdapter:
    name = "dialogflow"

    def __init__(
        self, config: DialogflowConfig | None = None, session: requests.Session | None = None
    ) -> None:
        self.config = config or DialogflowConfig.from_env()
        self._session = session or requests.Session()

    @property
    def configured(self) -> bool:
        return bool(self.config.project_id and self.config.access_token)

    def _endpoint(self, session_id: str) -> str:
        return f"{API_ROOT}/projects/{self.config.project_id}/agent/sessions/{session_id}:detectIntent"

    def route(self, message: str, session_id: str) -> RasaResult:
        if not self.configured:
            return RasaResult(
                available=False,
                error="dialogflow_not_configured (DIALOGFLOW_PROJECT_ID / DIALOGFLOW_ACCESS_TOKEN)",
            )
        started = time.perf_counter()
        payload = {
            "queryInput": {"text": {"text": message, "languageCode": self.config.language_code}},
            "queryParams": {"timeZone": "Asia/Karachi"},
        }
        try:
            response = self._session.post(
                self._endpoint(session_id),
                json=payload,
                headers={"Authorization": f"Bearer {self.config.access_token}"},
                timeout=self.config.timeout,
            )
            response.raise_for_status()
            body = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Dialogflow unavailable: %s", exc)
            return RasaResult(available=False, error=str(exc))

        result = body.get("queryResult") or {}
        intent = str((result.get("intent") or {}).get("displayName") or "nlu_fallback")
        confidence = float(result.get("intentDetectionConfidence") or 0.0)
        replies: list[str] = []
        if result.get("fulfillmentText"):
            replies.append(str(result["fulfillmentText"]))
        for msg in result.get("fulfillmentMessages") or []:
            text_block = msg.get("text") or {}
            for line in text_block.get("text") or []:
                if line and line not in replies:
                    replies.append(str(line))
        parameters = result.get("parameters") or {}
        entities = [
            {"entity": key, "value": value, "confidence": None}
            for key, value in parameters.items()
            if value not in ("", None, [])
        ]
        return RasaResult(
            available=True,
            intent=intent,
            confidence=confidence,
            entities=entities,
            replies=replies,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok" if self.configured else "down",
            "url": API_ROOT,
            "error": "" if self.configured else "not_configured",
        }


def build_router(settings, rasa_client) -> Any:
    """Factory used by the Flask app: INTENT_ROUTER=rasa|dialogflow."""
    choice = os.getenv("INTENT_ROUTER", "rasa").strip().lower()
    if choice == "dialogflow":
        return DialogflowAdapter()
    return rasa_client
