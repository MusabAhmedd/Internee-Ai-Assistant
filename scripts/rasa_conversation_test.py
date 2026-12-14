"""End-to-end conversation test against a running gateway + Rasa stack.

This exercises the flows that unit tests cannot: real NLU, real forms, real topic
switching and the real gateway/RAG path. It requires `docker compose up -d` and a
healthy Rasa model (the first boot trains one).

Usage:
    python scripts/rasa_conversation_test.py
    GATEWAY_URL=http://localhost:8000 python scripts/rasa_conversation_test.py
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid

GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:8000").rstrip("/")
# Compose publishes Rasa on loopback; check it directly because the gateway caches
# /health for 10 s and can report "ok" while Rasa is still loading a model.
RASA_HEALTH_URL = os.getenv("RASA_HEALTH_URL", "http://127.0.0.1:5005").rstrip("/")


def chat(session_id: str, message: str) -> dict:
    body = __import__("json").dumps({"session_id": session_id, "message": message}).encode()
    request = urllib.request.Request(
        f"{GATEWAY_URL}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return __import__("json").loads(response.read().decode())


def check(name: str, condition: bool, detail: str = "") -> bool:
    print(("PASS " if condition else "FAIL ") + name + (f" :: {detail}" if detail else ""))
    return condition


def wait_for_rasa(timeout: float = 600.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{RASA_HEALTH_URL}/version", timeout=3) as response:
                response.read()
            with urllib.request.urlopen(f"{GATEWAY_URL}/health", timeout=5) as response:
                health = json.loads(response.read().decode())
            if health.get("gateway") != "ok":
                time.sleep(2)
                continue
            # /version answers before the model is loaded. A real parse call is the
            # only reliable readiness signal for Rasa.
            body = json.dumps({"text": "hello"}).encode()
            request = urllib.request.Request(
                f"{RASA_HEALTH_URL}/model/parse",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError, ValueError):
            pass
        time.sleep(2)
    return False


def main() -> int:
    if not wait_for_rasa():
        print("FAIL: gateway/Rasa did not become healthy; run `docker compose up -d --build` first")
        return 2
    # Warm the model/action server so the first real turn is not charged with cold-start
    # latency (Rasa's first inference can exceed the webhook timeout on a busy host).
    for _ in range(2):
        try:
            chat(f"warmup-{uuid.uuid4().hex[:8]}", "hello")
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(1)
    ok = True
    session = f"e2e-{uuid.uuid4().hex[:8]}"
    first = chat(session, "I want to submit my task")
    ok &= check(
        "task form starts",
        first["stage"] == "form" and first["intent"] == "task_submission_guide",
        f"stage={first['stage']} intent={first['intent']}",
    )
    ok &= check("first prompt asks for the week", "week" in first["reply"].lower(), first["reply"])

    switched = chat(session, "What is the stipend policy?")
    ok &= check(
        "topic switch answers stipend without losing the form",
        switched["source"] in {"faq", "rag"} and "stipend" in switched["reply"].lower(),
        f"source={switched['source']} reply={switched['reply'][:80]}",
    )

    week = chat(session, "week 3")
    ok &= check("form resumes after the interruption", week["stage"] == "form", week["reply"])

    name = chat(session, "feature build")
    ok &= check("form asks for the deliverable next", name["stage"] == "form", name["reply"])

    submitted = chat(session, "zip")
    ok &= check(
        "form submits with week-specific guidance",
        submitted["stage"] == "form" and "week 3" in submitted["reply"].lower(),
        submitted["reply"][:120],
    )

    cert = f"e2e-cert-{uuid.uuid4().hex[:8]}"
    c1 = chat(cert, "I want information about my certificate")
    c2 = chat(cert, "Internship completion certificate")
    c3 = chat(cert, "6 weeks")
    ok &= check("certificate form starts", c1["stage"] == "form", c1["reply"])
    ok &= check("certificate form asks for the period", c2["stage"] == "form", c2["reply"])
    ok &= check(
        "certificate form completes and refuses personal records",
        c3["stage"] == "form"
        and (
            "cannot look up your personal record" in c3["reply"].lower() or "personal" in c3["reply"].lower()
        ),
        c3["reply"][:120],
    )

    cancel = f"e2e-cancel-{uuid.uuid4().hex[:8]}"
    chat(cancel, "I want to submit my task")
    cancelled = chat(cancel, "cancel")
    ok &= check("cancel deactivates the form", "cancelled" in cancelled["reply"].lower(), cancelled["reply"])
    after = chat(cancel, "When is the deadline?")
    ok &= check(
        "conversation continues after cancellation",
        after["source"] in {"faq", "rag"},
        f"source={after['source']}",
    )

    escalation = chat(f"e2e-human-{uuid.uuid4().hex[:8]}", "I want to talk to a human")
    ok &= check(
        "human escalation is explicit", "human" in escalation["reply"].lower(), escalation["reply"][:100]
    )

    print("E2E RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.URLError as exc:
        print(f"FAIL: cannot reach gateway at {GATEWAY_URL}: {exc}")
        raise SystemExit(2) from exc
