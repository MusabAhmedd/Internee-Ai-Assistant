"""Rasa custom actions.

Design: Rasa owns dialogue (intents, slots, forms, fallbacks); the gateway owns
knowledge. Every policy sentence comes from ``POST /internal/rag`` so there is exactly
one grounded source of truth and no duplicated policy text in this repo.

Any gateway failure is handled explicitly - the action says it cannot reach the
knowledge base instead of improvising an answer.
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from typing import Any

from rasa_sdk import Action, FormValidationAction, Tracker
from rasa_sdk.events import SlotSet
from rasa_sdk.executor import CollectingDispatcher
from rasa_sdk.types import DomainDict

logger = logging.getLogger(__name__)

GATEWAY_URL = os.getenv("GATEWAY_URL", "http://gateway:8000").rstrip("/")
INTERNAL_TOKEN = os.getenv("INTERNAL_TOKEN", "")
ESCALATION_CONTACT = os.getenv(
    "ESCALATION_CONTACT",
    "intern support through the portal support ticket form (SAMPLE value)",
)
REQUEST_TIMEOUT = float(os.getenv("GATEWAY_TIMEOUT_SECONDS", "15"))

VALID_DELIVERABLE_TYPES = {
    "pdf": "pdf",
    "document": "pdf",
    "doc": "pdf",
    "docx": "pdf",
    "report": "pdf",
    "zip": "zip",
    "archive": "zip",
    "code": "zip",
    "url": "url",
    "link": "url",
    "public url": "url",
    "pull request": "pull request",
    "pr": "pull request",
    "video link": "video link",
}
VALID_CERTIFICATE_TYPES = {
    "completion": "completion",
    "completion certificate": "completion",
    "certificate": "completion",
    "experience": "experience",
    "experience letter": "experience",
    "letter": "experience",
}

_QUESTION_STARTERS = (
    "what",
    "when",
    "where",
    "why",
    "how",
    "who",
    "which",
    "is",
    "are",
    "do",
    "does",
    "did",
    "can",
    "could",
    "should",
    "would",
    "kya",
    "kab",
    "kahan",
    "kaise",
    "kitna",
    "kitni",
)
_WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
}


def _extract_week(slot_value: Any) -> int | None:
    """Accept '3', 'week 3', '3rd week', 'week three' and return 1..6 or None."""
    raw = str(slot_value or "").strip().lower()
    match = re.search(r"\d+", raw)
    if match:
        return int(match.group())
    for word, number in _WORD_NUMBERS.items():
        if re.search(rf"\b{word}\b", raw):
            return number
    return None


def _match_choice(value: str, aliases: dict[str, str]) -> str | None:
    """Longest-alias-first containment match, so 'a zip file' resolves to 'zip'."""
    normalised = re.sub(r"[^a-z0-9 ]+", " ", value.lower())
    normalised = " ".join(normalised.split())
    for alias in sorted(aliases, key=len, reverse=True):
        if alias in normalised:
            return aliases[alias]
    return None


class GatewayClient:
    """Thin, timeout-bound client for the gateway's internal RAG endpoint."""

    def rag(self, session_id: str, message: str, fast: bool = False) -> dict[str, Any] | None:
        if not INTERNAL_TOKEN:
            logger.error("INTERNAL_TOKEN is not configured; cannot call the gateway")
            return None
        body = json.dumps({"session_id": session_id, "message": message, "fast": fast}).encode("utf-8")
        request = urllib.request.Request(
            f"{GATEWAY_URL}/internal/rag",
            data=body,
            headers={"Content-Type": "application/json", "X-Internal-Token": INTERNAL_TOKEN},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict) or "reply" not in payload:
                raise ValueError("unexpected gateway payload")
            return payload
        except (urllib.error.URLError, OSError, ValueError) as exc:
            logger.warning("gateway /internal/rag failed: %s", exc)
            return None


CLIENT = GatewayClient()


def _say_unknown(dispatcher: CollectingDispatcher) -> None:
    dispatcher.utter_message(
        text=(
            "I could not reach the intern knowledge base just now, so I will not guess. "
            f"Please contact {ESCALATION_CONTACT}."
        ),
        json_message={"gateway_source": "fallback", "citations": []},
    )


class ValidateTaskSubmissionForm(FormValidationAction):
    def name(self) -> str:
        return "validate_task_submission_form"

    def validate_week(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> dict[str, Any]:
        week = _extract_week(slot_value)
        if week is None:
            dispatcher.utter_message(text="I need a week number from 1 to 6, for example: week 3.")
            return {"week": None}
        if not 1 <= week <= 6:
            dispatcher.utter_message(
                text="The SAMPLE internship runs for 6 weeks, so please give a week from 1 to 6."
            )
            return {"week": None}
        return {"week": str(week)}

    def validate_deliverable_type(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> dict[str, Any]:
        matched = _match_choice(str(slot_value or ""), VALID_DELIVERABLE_TYPES)
        if matched:
            return {"deliverable_type": matched}
        dispatcher.utter_message(
            text="Accepted deliverable types are PDF, ZIP, public URL, pull request link or video link. Which one is it?"
        )
        return {"deliverable_type": None}

    def validate_task_name(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> dict[str, Any]:
        value = str(slot_value or "").strip()
        lowered = value.lower()
        looks_like_question = "?" in value or lowered.startswith(_QUESTION_STARTERS)
        looks_like_week = bool(re.fullmatch(r"(week\s*)?\d+\s*(st|nd|rd|th)?", lowered))
        if len(value) < 2 or len(value) > 100 or looks_like_question or looks_like_week:
            dispatcher.utter_message(text="Please give the task name, for example: week 3 feature build.")
            return {"task_name": None}
        return {"task_name": value}


class ValidateCertificateQueryForm(FormValidationAction):
    def name(self) -> str:
        return "validate_certificate_query_form"

    def validate_certificate_type(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> dict[str, Any]:
        matched = _match_choice(str(slot_value or ""), VALID_CERTIFICATE_TYPES)
        if matched:
            return {"certificate_type": matched}
        dispatcher.utter_message(text="Do you need the completion certificate or an experience letter?")
        return {"certificate_type": None}

    def validate_completion_week(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> dict[str, Any]:
        week = _extract_week(slot_value)
        if week is None:
            dispatcher.utter_message(text="Please answer with a week number from 1 to 6.")
            return {"completion_week": None}
        if not 1 <= week <= 6:
            dispatcher.utter_message(text="Please give a week number from 1 to 6.")
            return {"completion_week": None}
        return {"completion_week": str(week)}


class ActionTaskGuidanceSummary(Action):
    def name(self) -> str:
        return "action_task_guidance_summary"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> list[dict[str, Any]]:
        task_name = tracker.get_slot("task_name") or "the weekly task"
        week = tracker.get_slot("week") or "?"
        deliverable_type = tracker.get_slot("deliverable_type") or "?"
        question = f"What is the week {week} {task_name} task?"
        payload = CLIENT.rag(tracker.sender_id, question, fast=True)
        intro = (
            f"Here is your submission checklist for week {week} ({task_name}), "
            f"deliverable type: {deliverable_type}:"
        )
        if payload is None:
            dispatcher.utter_message(text=intro)
            _say_unknown(dispatcher)
            return []
        reply = str(payload.get("reply", "")).strip()
        if payload.get("source") == "fallback" or not reply:
            dispatcher.utter_message(
                text=f"{intro}\n{reply or 'I could not find relevant guidance and will not guess.'}\nPlease contact {ESCALATION_CONTACT}.",
                json_message={"gateway_source": "fallback", "citations": []},
            )
            return [SlotSet("guidance", None)]
        dispatcher.utter_message(
            text=f"{intro}\n{reply}",
            json_message={
                "gateway_source": payload.get("source", "rag"),
                "citations": payload.get("citations", []),
            },
        )
        return [
            SlotSet("guidance", reply),
            SlotSet(
                "guidance_citations",
                "; ".join(f"{c.get('doc')} > {c.get('section')}" for c in (payload.get("citations") or [])),
            ),
        ]


class ActionCertificateStatusSummary(Action):
    def name(self) -> str:
        return "action_certificate_status_summary"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> list[dict[str, Any]]:
        certificate_type = tracker.get_slot("certificate_type") or "completion"
        completion_week = tracker.get_slot("completion_week") or "?"
        dispatcher.utter_message(
            text=(
                "I cannot look up your personal record, so I cannot confirm your own status. "
                "I can tell you the published rules that decide it."
            )
        )
        payload = CLIENT.rag(
            tracker.sender_id,
            f"What are the eligibility rules and issuance timeline for the {certificate_type} certificate?",
            fast=True,
        )
        if payload is None:
            _say_unknown(dispatcher)
            return []
        reply = str(payload.get("reply", "")).strip()
        if payload.get("source") == "fallback" or not reply:
            dispatcher.utter_message(
                text=f"{reply or 'I could not find relevant guidance and will not guess.'}\nPlease contact {ESCALATION_CONTACT}.",
                json_message={"gateway_source": "fallback", "citations": []},
            )
            return []
        dispatcher.utter_message(
            text=(f"For your {certificate_type} request in week {completion_week}: {reply}"),
            json_message={
                "gateway_source": payload.get("source", "rag"),
                "citations": payload.get("citations", []),
            },
        )
        return []


class ActionRagLookup(Action):
    """Answers any FAQ intent from the gateway's grounded knowledge base."""

    def name(self) -> str:

        return "action_rag_lookup"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> list[dict[str, Any]]:
        # Gateway owns FAQ/RAG selection. Signal it without generating twice.
        dispatcher.utter_message(json_message={"gateway_route": "knowledge"})
        return []


class ActionHandleFallback(Action):
    """Stage 2 of the two-stage fallback: rephrase once, then escalate."""

    def name(self) -> str:

        return "action_handle_fallback"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> list[dict[str, Any]]:
        count = float(tracker.get_slot("fallback_count") or 0) + 1
        if count >= 2:
            dispatcher.utter_message(response="utter_escalate")
            return [SlotSet("fallback_count", 0.0), SlotSet("asked_human", True)]
        dispatcher.utter_message(response="utter_ask_rephrase")
        return [SlotSet("fallback_count", count)]


class ActionEscalate(Action):
    def name(self) -> str:
        return "action_escalate"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> list[dict[str, Any]]:
        dispatcher.utter_message(
            text=(
                "To speak with a human, please reach "
                f"{ESCALATION_CONTACT} and include your intern ID, the week number and the task name."
            )
        )
        return [SlotSet("asked_human", True)]
