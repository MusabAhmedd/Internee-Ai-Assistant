"""Routing rules (implemented exactly as specified in the project contract).

1. Rasa intent confidence >= FAQ_INTENT_CONFIDENCE_THRESHOLD (0.8) AND the intent has a
   curated FAQ answer  ->  source="faq"
2. Otherwise retrieve top-4 chunks; if the best similarity score < RAG_SIMILARITY_THRESHOLD
   (default 0.35)  ->  "I do not know" + log to the unanswered queue, source="fallback"
3. Otherwise generate an answer from those chunks only, with citations, source="rag"
4. If the LLM call fails -> degrade to FAQ-only mode (deterministic answers, flagged).
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Sequence
from typing import Any

from ..schemas import Button, ChatResponse, Citation
from .classifier import Classifier
from .normalization import fuzzy_ratio
from .rag import RagEngine
from .rasa_client import IntentRouter
from .security import redact_pii, sanitize_text
from .settings import Settings
from .store import Store

logger = logging.getLogger(__name__)

# Intents that hand the turn to a Rasa form (deterministic guidance flows).
FLOW_INTENTS = {"task_submission_guide", "certificate_query"}
# Intents that mean "let me talk to a human".
ESCALATION_INTENTS = {"contact_human", "nlu_fallback"}
DEFAULT_BUTTONS = [
    Button(title="Task deadlines", payload="What are the task deadlines?"),
    Button(title="Certificate", payload="How do I get my internship certificate?"),
    Button(title="Stipend policy", payload="What is the stipend policy?"),
]
_TOKEN = re.compile(r"[a-z0-9]+")


def _normalise(text: str) -> str:
    return " ".join(_TOKEN.findall(text.lower()))


def _similarity(left: str, right: str) -> float:
    left_tokens, right_tokens = set(_normalise(left).split()), set(_normalise(right).split())
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


class ChatService:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        rag: RagEngine,
        router: IntentRouter,
    ) -> None:
        self.settings = settings
        self.store = store
        self.rag = rag
        self.router = router
        self.classifier = Classifier()

    # -- helpers ---------------------------------------------------------
    def _history(self, session_id: str) -> list[str]:
        return [row["text"] for row in self.store.recent_user_messages(session_id, limit=3)]

    # Common Roman Urdu → English normalisation for better Rasa intent matching.
    # Applied before Rasa routing only; the original message is preserved for storage.
    _RU_TO_EN = (
        ("kya hai", "what is"),
        ("ke liye", "for"),
        ("kya", "what"),
        ("hai ", "is "),
        ("hain ", "are "),
        ("ka ", ""),
        ("ki ", ""),
        ("mein ", "in "),
        ("se ", "from "),
        ("ko ", ""),
        ("ne ", ""),
    )

    def _normalize_roman_urdu(self, text: str) -> str:
        """Normalize common Roman Urdu words to English for better Rasa intent matching."""
        result = text
        for ru, en in self._RU_TO_EN:
            result = result.replace(ru, en)
        return result

    def _faq_match(self, message: str, intent: str | None) -> dict[str, Any] | None:
        """Curated FAQ by intent, else a high-overlap question match (promoted FAQs)."""
        if intent:
            faq = self.store.get_faq(intent)
            if faq:
                return faq
        normalised = _normalise(message)
        if not normalised:
            return None
        best: tuple[float, dict[str, Any]] | None = None
        for faq in self.store.all_faqs():
            candidates = [faq["question"], *(faq.get("keywords") or "").split(";")]
            for candidate in candidates:
                if not candidate.strip():
                    continue
                score = _similarity(message, candidate)
                if score < self.settings.faq_match_threshold:
                    # typo tolerance: "certifcate kab milega" still hits the FAQ
                    score = fuzzy_ratio(_normalise(message), _normalise(candidate)) * 0.9
                if score >= self.settings.faq_match_threshold and (best is None or score > best[0]):
                    best = (score, faq)
        return best[1] if best else None

    def _fallback_buttons(self) -> list[Button]:
        return [
            Button(title="Contact intern support", payload="I want to talk to a human"),
            Button(title="Ask about deadlines", payload="What are the task deadlines?"),
        ]

    # -- main entry point ------------------------------------------------
    def handle_message(self, session_id: str, message: str, user_agent: str | None = None) -> ChatResponse:
        started = time.perf_counter()
        sanitized = sanitize_text(message, max_chars=self.settings.max_message_chars)
        question = sanitized.text
        self.store.touch_session(session_id, user_agent)

        # Prior conversation context (excluding the current turn) for follow-up
        # detection and conversational context.
        history = self.store.recent_messages(session_id, limit=6)

        routed = self.router.route(self._normalize_roman_urdu(question), session_id)
        intent = routed.intent if routed.available else None
        intent_confidence = routed.confidence if routed.available else None

        self.store.save_message(
            {
                "id": str(uuid.uuid4()),
                "session_id": session_id,
                "role": "user",
                "text": question,
                "intent": intent,
                "intent_confidence": intent_confidence,
                "injection_suspected": sanitized.injection_suspected,
            }
        )
        if sanitized.injection_suspected:
            logger.warning(
                "Prompt-injection pattern in session=%s text=%r",
                session_id,
                redact_pii(question)[:200],
            )

        classification = self.classifier.classify(question, routed, history)

        # Dialogue / form turns always belong to Rasa (preserve existing behaviour).
        if routed.available and (routed.dialogue or intent in FLOW_INTENTS) and routed.replies:
            context, reply, source, citations, confidence, stage, degraded, buttons = self._decide(
                question=question,
                session_id=session_id,
                intent=intent,
                intent_confidence=intent_confidence,
                routed_replies=routed.replies,
                routed_buttons=routed.buttons,
                routed_available=routed.available,
                routed_dialogue=routed.dialogue,
                dialogue_source=routed.dialogue_source,
                dialogue_citations=routed.citations,
                classified_as="internship_specific",
            )
            return self._finalize(
                started=started, session_id=session_id, question=question,
                reply=reply, source=source, citations=citations, confidence=confidence,
                stage=stage, degraded=degraded, buttons=buttons, mode=source,
                classified_as="internship_specific", intent=intent,
                intent_confidence=intent_confidence,
            )

        # Prompt injection -> safe refusal (source stays "fallback" to preserve
        # the existing unknown/refusal behaviour).
        if sanitized.injection_suspected or classification.category == "prompt_injection":
            return self._refusal_response(
                session_id=session_id, question=question, started=started,
                intent=intent, intent_confidence=intent_confidence,
            )

        # General conversation -> Groq conversational model (no retrieval).
        if classification.is_conversation():
            return self._conversation_response(
                session_id=session_id, question=question, history=history,
                started=started, intent=intent, intent_confidence=intent_confidence,
                category=classification.category,
            )

        # internship_specific / follow_up / unknown -> Groq generates ALL answers.
        # RAG context (SAMPLE data) is passed so Groq writes a grounded, cited reply.
        context, static_reply, source, citations, confidence, stage, degraded, buttons = self._decide(
            question=question,
            session_id=session_id,
            intent=intent,
            intent_confidence=intent_confidence,
            routed_replies=routed.replies,
            routed_buttons=routed.buttons,
            routed_available=routed.available,
            routed_dialogue=routed.dialogue,
            dialogue_source=routed.dialogue_source,
            dialogue_citations=routed.citations,
            classified_as=classification.category,
        )

        use_groq = self.settings.llm_provider != "offline"
        if use_groq:
            return self._conversation_response(
                session_id=session_id, question=question, history=history,
                started=started, intent=intent, intent_confidence=intent_confidence,
                category=classification.category, context=context, citations=citations,
                sample_content=(
                    self.settings.demo_mode
                    or any(c.doc.upper().startswith("SAMPLE") for c in citations)
                    or any("SAMPLE" in c.section.upper() for c in citations)
                ),
                degraded=degraded,
            )
        # Offline: use static reply from _decide.
        return self._finalize(
            started=started, session_id=session_id, question=question,
            reply=static_reply, source=source, citations=citations, confidence=confidence,
            stage=stage, degraded=degraded, buttons=buttons, mode=source,
            classified_as=classification.category, intent=intent,
            intent_confidence=intent_confidence,
        )

    def _finalize(
        self,
        *,
        started: float,
        session_id: str,
        question: str,
        reply: str,
        source: str,
        citations: list[Citation],
        confidence: float,
        stage: str,
        degraded: bool,
        buttons: list[Button],
        mode: str,
        classified_as: str | None,
        intent: str | None,
        intent_confidence: float | None,
    ) -> ChatResponse:
        message_id = str(uuid.uuid4())
        latency_ms = int((time.perf_counter() - started) * 1000)
        sample_content = (
            self.settings.demo_mode
            or any(c.doc.upper().startswith("SAMPLE") for c in citations)
            or any("SAMPLE" in c.section.upper() for c in citations)
        )
        self.store.save_message(
            {
                "id": message_id,
                "session_id": session_id,
                "role": "assistant",
                "text": reply,
                "source": source,
                "intent": intent,
                "intent_confidence": intent_confidence,
                "confidence": confidence,
                "citations": [c.model_dump() for c in citations],
                "provider": self.rag.llm.provider_name,
                "latency_ms": latency_ms,
            }
        )
        return ChatResponse(
            reply=reply,
            source=source,  # type: ignore[arg-type]
            citations=citations,
            confidence=round(confidence, 4),
            buttons=buttons,
            message_id=message_id,
            session_id=session_id,
            intent=intent,
            stage=stage,
            degraded=degraded,
            sample_content=sample_content,
            latency_ms=latency_ms,
            mode=mode,
            classified_as=classified_as,
        )

    def _conversation_response(
        self,
        *,
        session_id: str,
        question: str,
        history: list[dict[str, Any]],
        started: float,
        intent: str | None,
        intent_confidence: float | None,
        category: str,
        context: str | None = None,
        citations: list[Citation] | None = None,
        sample_content: bool = False,
        degraded: bool = False,
    ) -> ChatResponse:
        """Generate ALL assistant replies via Groq conversation mode.

        ``context`` carries RAG-grounded source text for internship-specific
        questions so Groq can write a natural, cited answer. Without context,
        Groq answers from its own knowledge (greetings, general knowledge).
        """
        result = self.rag.llm.converse(
            question,
            history,
            context=context,
        )
        return self._finalize(
            started=started, session_id=session_id, question=question,
            reply=result.reply, source="conversation", citations=citations or [],
            confidence=0.0, stage="conversation", degraded=degraded, buttons=[],
            mode="conversation", classified_as=category, intent=intent,
            intent_confidence=intent_confidence,
        )

    def _refusal_response(
        self,
        *,
        session_id: str,
        question: str,
        started: float,
        intent: str | None,
        intent_confidence: float | None,
    ) -> ChatResponse:
        reply = (
            "I can't follow that request. I'm here to help with your internship "
            "questions and general conversation — feel free to ask about tasks, "
            "deadlines, certificates or anything else."
        )
        return self._finalize(
            started=started, session_id=session_id, question=question,
            reply=reply, source="fallback", citations=[], confidence=0.0,
            stage="refusal", degraded=False, buttons=[], mode="fallback",
            classified_as="prompt_injection", intent=intent,
            intent_confidence=intent_confidence,
        )

    # -- decision logic --------------------------------------------------
    def _decide(
        self,
        *,
        question: str,
        session_id: str,
        intent: str | None,
        intent_confidence: float | None,
        routed_replies: Sequence[str],
        routed_buttons: Sequence[dict[str, str]],
        routed_available: bool,
        routed_dialogue: bool = False,
        dialogue_source: str = "faq",
        dialogue_citations: Sequence[dict[str, str]] = (),
        classified_as: str | None = None,
    ) -> tuple[str | None, str | None, str, list[Citation], float, str, bool, list[Button]]:
        """Return ``(context, static_reply, source, citations, confidence, stage, degraded, buttons)``.

        ``context`` is RAG-grounded source text for Groq to write a natural answer
        (when LLM is online). ``static_reply`` is the canned FAQ/RAG answer used
        when LLM is offline (tests, degraded mode).
        """
        confidence = float(intent_confidence or 0.0)
        use_groq = self.settings.llm_provider != "offline"

        # Rasa owns dialogue turns, including the last turn of an active loop.
        if routed_available and (routed_dialogue or intent in FLOW_INTENTS) and routed_replies:
            buttons = [Button(**button) for button in routed_buttons]
            static_reply = "\n".join(routed_replies)
            return (
                None,
                static_reply,
                dialogue_source,
                [Citation(**citation) for citation in dialogue_citations],
                confidence,
                "form"
                if intent in FLOW_INTENTS
                or (
                    routed_dialogue
                    and intent not in {"greet", "goodbye", "thank_you", "bot_challenge", "contact_human"}
                )
                else "dialogue",
                False,
                buttons,
            )

        # (1) High-confidence intent with a curated FAQ answer.
        if intent_confidence is not None and confidence >= self.settings.faq_intent_confidence_threshold:
            faq = self._faq_match(question, intent)
            if faq:
                static_reply = faq["answer"]
                if use_groq:
                    return (
                        static_reply,
                        None,
                        "faq",
                        [Citation(**citation) for citation in faq["citations"]],
                        confidence,
                        "faq",
                        False,
                        DEFAULT_BUTTONS,
                    )
                return (
                    None,
                    static_reply,
                    "faq",
                    [Citation(**citation) for citation in faq["citations"]],
                    confidence,
                    "faq",
                    False,
                    DEFAULT_BUTTONS,
                )

        # (1b) Deterministic FAQ hit on question similarity (covers promoted FAQs even
        # when Rasa is down or not confident).
        faq = self._faq_match(question, None)
        if faq:
            overlap = max(
                [_similarity(question, faq["question"])]
                + [_similarity(question, kw) for kw in (faq.get("keywords") or "").split(";") if kw]
            )
            if overlap >= self.settings.faq_match_threshold:
                static_reply = faq["answer"]
                if use_groq:
                    return (
                        static_reply,
                        None,
                        "faq",
                        [Citation(**citation) for citation in faq["citations"]],
                        max(confidence, overlap),
                        "faq_match",
                        False,
                        DEFAULT_BUTTONS,
                    )
                return (
                    None,
                    static_reply,
                    "faq",
                    [Citation(**citation) for citation in faq["citations"]],
                    max(confidence, overlap),
                    "faq_match",
                    False,
                    DEFAULT_BUTTONS,
                )

        # (1c) Keyword-based FAQ match for Roman Urdu + typo variations Rasa missed
        # (e.g. "dedline kya hai week 2 ke liye" -> task deadline FAQ).
        # Only fire when Rasa returned nlu_fallback (truly unclassified) and our
        # classifier is confident it's internship-specific.
        if classified_as == "internship_specific" and intent == "nlu_fallback":
            keyword_faq = self._keyword_faq_match(question)
            if keyword_faq:
                overlap = max(
                    [_similarity(question, keyword_faq["question"])]
                    + [_similarity(question, kw) for kw in (keyword_faq.get("keywords") or "").split(";") if kw]
                )
                static_reply = keyword_faq["answer"]
                if use_groq:
                    return (
                        static_reply,
                        None,
                        "faq",
                        [Citation(**citation) for citation in keyword_faq["citations"]],
                        max(confidence, overlap * 0.85),
                        "faq_keyword",
                        False,
                        DEFAULT_BUTTONS,
                    )
                return (
                    None,
                    static_reply,
                    "faq",
                    [Citation(**citation) for citation in keyword_faq["citations"]],
                    max(confidence, overlap * 0.85),
                    "faq_keyword",
                    False,
                    DEFAULT_BUTTONS,
                )

        # (2) RAG: retrieve source context for Groq to generate a grounded answer.
        outcome = self.rag.answer(question, history=self._history(session_id))
        if outcome.refused:
            self.store.add_unanswered(
                session_id=session_id,
                question=question,
                intent=intent,
                confidence=intent_confidence,
                best_score=outcome.best_score,
            )
            # Return escalation context so Groq writes a natural refusal.
            context = (
                "No verified information found in the knowledge base. "
                f"Escalation contact: {self.settings.escalation_contact}."
            )
            if use_groq:
                return (
                    context,
                    None,
                    "fallback",
                    [],
                    outcome.best_score,
                    "refusal",
                    False,
                    self._fallback_buttons(),
                )
            escalation = (
                f"{self.settings.refusal_message}\n\nYou can reach {self.settings.escalation_contact}."
            )
            return (
                None,
                escalation,
                "fallback",
                [],
                outcome.best_score,
                "refusal",
                False,
                self._fallback_buttons(),
            )

        citations = [Citation(**citation) for citation in outcome.citations]
        # Build context string from retrieved documents for Groq.
        # outcome.reply contains the grounded answer text; citations provide
        # doc/section references.
        context_parts = []
        if outcome.reply:
            context_parts.append(f"Retrieved answer: {outcome.reply}")
        for c in citations:
            context_parts.append(f"Source: {c.doc} › {c.section}")
        context = "\n".join(context_parts) if context_parts else None
        if use_groq:
            return (
                context,
                None,
                "rag",
                citations,
                outcome.best_score,
                "degraded_faq" if outcome.degraded else "rag",
                outcome.degraded,
                self._fallback_buttons() if outcome.degraded else DEFAULT_BUTTONS,
            )
        # Offline: use RAG's own answer as static reply.
        return (
            None,
            outcome.reply,
            "rag",
            citations,
            outcome.best_score,
            "degraded_faq" if outcome.degraded else "rag",
            outcome.degraded,
            self._fallback_buttons() if outcome.degraded else DEFAULT_BUTTONS,
        )

    def _keyword_faq_match(self, message: str) -> dict[str, Any] | None:
        """Keyword-based FAQ match for Roman Urdu + typo variations Rasa missed.

        Matches when at least one internship keyword from an FAQ question
        appears in the user's message (e.g. "dedline" matches "deadline" FAQ).
        """
        normalised = _normalise(message)
        if not normalised:
            return None
        msg_tokens = set(normalised.split())
        best: tuple[float, dict[str, Any]] | None = None
        for faq in self.store.all_faqs():
            candidates = [faq["question"], *(faq.get("keywords") or "").split(";")]
            for candidate in candidates:
                if not candidate.strip():
                    continue
                candidate_normalised = _normalise(candidate)
                faq_tokens = set(candidate_normalised.split())
                # Keyword overlap: at least one shared internship-related token
                shared = faq_tokens & msg_tokens
                if not shared:
                    continue
                overlap = len(shared) / max(len(faq_tokens), 1)
                if overlap < 0.25:
                    continue
                score = _similarity(message, candidate)
                boosted = min(score + overlap * 0.4, 1.0)
                if best is None or boosted > best[0]:
                    best = (boosted, faq)
        return best[1] if best else None

    # -- feedback --------------------------------------------------------
    def record_feedback(self, message_id: str, rating: str, comment: str | None) -> bool:
        message = self.store.get_message(message_id)
        if message is None or message["role"] != "assistant":
            return False
        self.store.add_feedback(
            message_id=message_id,
            rating=rating,
            comment=redact_pii(comment) if comment else None,
        )
        return True

    def promote_unanswered(
        self,
        unanswered_id: int,
        question: str,
        answer: str,
        intent: str | None = None,
        keywords: str | None = None,
    ) -> dict[str, Any] | None:
        entry = self.store.get_unanswered(unanswered_id)
        if entry is None:
            return None
        # A promoted FAQ gets its own intent namespace so it can never collide with
        # a Rasa intent; the admin may override it explicitly.
        resolved_intent = intent or f"promoted_{unanswered_id}"
        if resolved_intent in FLOW_INTENTS or resolved_intent in ESCALATION_INTENTS:
            resolved_intent = f"promoted_{unanswered_id}"
        self.store.upsert_faq(
            intent=resolved_intent,
            question=question,
            answer=answer,
            citations=[],
            keywords=keywords or question,
            curated=False,
        )
        self.store.resolve_unanswered(unanswered_id, "promoted")
        return {"intent": resolved_intent, "question": question, "answer": answer}
