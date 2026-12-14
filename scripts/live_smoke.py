"""Live smoke test against the configured provider (Groq/OpenAI) and gateway.

This is NOT part of the default pytest run: it calls the real provider and is
intended for a manual/release check.

Usage:
    python scripts/live_smoke.py            # gateway paths with the real provider
    python scripts/live_smoke.py --provider # one direct chat completion
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from gateway.app import create_app  # noqa: E402
from gateway.services.llm import Chunk, LLMClient  # noqa: E402
from gateway.services.settings import Settings  # noqa: E402


def check_direct_provider(settings: Settings) -> int:
    llm = LLMClient(settings)
    health = llm.health()
    print("provider health:", json.dumps(health))
    if health["provider"] == "offline":
        print("FAIL: no live provider configured (set GROQ_API_KEY or OPENAI_API_KEY)")
        return 1
    context = [
        Chunk(
            chunk_id="c1",
            doc="manual.md",
            section="Test",
            text="Interns submit tasks on the portal every Sunday.",
            score=0.9,
        )
    ]
    result = llm.generate(
        "When do interns submit tasks?",
        context,
    )
    print("direct completion:", json.dumps(result.structured.model_dump()))
    return 0 if result.structured.answer else 1


def check_gateway(settings: Settings) -> int:
    app = create_app(settings)
    app.config.update(TESTING=True)
    client = app.test_client()
    failures: list[str] = []

    health = client.get("/health").get_json()
    print("health:", json.dumps(health))
    if health["llm"] != "ok":
        failures.append("gateway /health reports llm != ok")

    cases = [
        ("sess-live-faq", "When are task deadlines?", "faq"),
        ("sess-live-rag", "What should the week 5 report contain?", "rag"),
        ("sess-live-fallback", "Who won the football world cup in 2018?", "fallback"),
    ]
    for session, message, expected_source in cases:
        response = client.post("/api/chat", json={"session_id": session, "message": message})
        body = response.get_json()
        print(
            f"chat[{expected_source}]:",
            json.dumps(
                {
                    "status": response.status_code,
                    "source": body["source"],
                    "stage": body["stage"],
                    "sample": body["sample_content"],
                    "citations": body["citations"][:2],
                    "reply": body["reply"][:160],
                }
            ),
        )
        if body["source"] != expected_source:
            failures.append(f"{message!r}: expected source {expected_source}, got {body['source']}")

    feedback = client.post(
        "/api/feedback",
        json={
            "message_id": client.post(
                "/api/chat",
                json={"session_id": "sess-live-faq", "message": "When are task deadlines?"},
            ).get_json()["message_id"],
            "rating": "up",
        },
    )
    print("feedback status:", feedback.status_code)
    if feedback.status_code != 204:
        failures.append("feedback did not return 204")

    if failures:
        print("FAILURES:")
        for failure in failures:
            print(" -", failure)
        return 1
    print("live smoke: PASS")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", action="store_true", help="only test the direct provider call")
    args = parser.parse_args()
    settings = Settings()
    print(
        "settings:",
        json.dumps(
            {
                "llm_provider": settings.llm_provider,
                "embed_provider": settings.embed_provider,
                "cors": settings.cors_origins,
                "trust_proxy": settings.trust_proxy,
            }
        ),
    )
    if args.provider:
        return check_direct_provider(settings)
    return check_gateway(settings)


if __name__ == "__main__":
    raise SystemExit(main())
