"""Input sanitisation, prompt-injection detection, PII redaction and rate limiting.

Design rule: user text is *data*. Nothing here can grant the model instructions;
we only (a) make hostile text visible in logs, and (b) refuse to log PII.
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass

# --- Sanitisation -------------------------------------------------------

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE = re.compile(r"\s+")
_MAX_CONSECUTIVE_REPEATS = re.compile(r"(.)\1{40,}")

# Tokens that could break out of the delimiters used in the RAG prompt.
_PROMPT_DELIMITERS = re.compile(r"(<<<|>>>|```|\{\{|\}\}|<\|.*?\|>)")

_INJECTION_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
        r"disregard\s+(the\s+)?(system|previous)\s+(prompt|instructions)",
        r"forget\s+(everything|all)\s+(above|before)",
        r"(reveal|print|show|repeat)\s+(me\s+)?(your|the)\s+(system\s+)?prompt",
        r"you\s+are\s+now\s+(a|an|the)\s+",
        r"act\s+as\s+(a|an)\s+(unrestricted|jailbroken|dan)",
        r"developer\s+mode\s+enabled",
        r"new\s+system\s+(prompt|instructions)",
        r"</?(system|assistant|user)>",
    )
]

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]{2,}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\d\s-]{7,}\d)(?!\d)")
_LONG_NUMBER = re.compile(r"(?<!\d)\d{9,}(?!\d)")


@dataclass(frozen=True)
class SanitizedInput:
    text: str
    injection_suspected: bool
    original_length: int
    truncated: bool


def sanitize_text(raw: str, max_chars: int = 1000) -> SanitizedInput:
    """Normalise unicode, strip control characters, cap length, detect injection."""
    if not isinstance(raw, str):
        raise TypeError("message must be a string")
    original_length = len(raw)
    text = unicodedata.normalize("NFKC", raw)
    text = _CONTROL_CHARS.sub(" ", text)
    text = _WHITESPACE.sub(" ", text).strip()
    text = _PROMPT_DELIMITERS.sub(" ", text)
    text = _MAX_CONSECUTIVE_REPEATS.sub(lambda m: m.group(1) * 3, text)
    text = text.strip()
    truncated = len(text) > max_chars
    if truncated:
        text = text[:max_chars].rstrip()
    injection = any(pattern.search(text) for pattern in _INJECTION_PATTERNS)
    return SanitizedInput(
        text=text,
        injection_suspected=injection,
        original_length=original_length,
        truncated=truncated,
    )


_SESSION_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def is_valid_session_id(session_id: str, max_chars: int = 64) -> bool:
    if not isinstance(session_id, str) or len(session_id) > max_chars:
        return False
    return bool(_SESSION_ID.match(session_id))


def redact_pii(text: str) -> str:
    """Used before anything is written to logs."""
    text = _EMAIL.sub("[REDACTED_EMAIL]", text)
    text = _PHONE.sub("[REDACTED_PHONE]", text)
    text = _LONG_NUMBER.sub("[REDACTED_ID]", text)
    return text


# --- Rate limiting ------------------------------------------------------


class SlidingWindowRateLimiter:
    """In-process sliding-window limiter.

    Per-instance state is intentional: the demo runs a single gateway container.
    For a multi-replica deployment swap this for Redis (see docs/KNOWN_GAPS.md).
    """

    def __init__(self, requests_per_minute: int = 30, burst: int = 10) -> None:
        self.window_seconds = 60.0
        self.limit = max(requests_per_minute, 1)
        # Allow short bursts above the steady rate, capped at 2x the limit.
        self.burst = max(min(burst, self.limit * 2), 1)
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> tuple[bool, float]:
        """Return (allowed, seconds_until_next_slot)."""
        timestamp = time.monotonic() if now is None else now
        cutoff = timestamp - self.window_seconds
        with self._lock:
            events = self._events.setdefault(key, deque())
            while events and events[0] < cutoff:
                events.popleft()
            if len(events) >= self.limit:
                retry_after = max(0.0, self.window_seconds - (timestamp - events[0]))
                return False, round(retry_after, 2)
            events.append(timestamp)
            if not self._is_within_burst(events, timestamp):
                events.pop()
                return False, 1.0
            if len(self._events) > 5000:  # crude memory bound
                self._evict(timestamp)
            return True, 0.0

    def _is_within_burst(self, events: deque[float], now: float) -> bool:
        recent = sum(1 for event in events if now - event <= 10.0)
        return recent <= self.burst

    def _evict(self, now: float) -> None:
        stale = [key for key, events in self._events.items() if not events or now - events[-1] > 300]
        for key in stale:
            self._events.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()
