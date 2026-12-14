"""End-to-end happy path across the whole gateway contract.

One test drives the full jury journey in a single session:
FAQ answer -> feedback -> RAG answer with citations -> refusal -> admin stats ->
promote-to-FAQ -> the same question is now answered from the FAQ.
"""

from __future__ import annotations

from tests.conftest import FakeRouter


def test_full_journey(client, router: FakeRouter, admin_headers):
    session = "e2e-session-1"

    # 1. FAQ answer for a high-confidence intent
    router.intent = "task_deadline"
    router.confidence = 0.96
    faq = client.post("/api/chat", json={"session_id": session, "message": "When is the deadline?"})
    assert faq.status_code == 200
    faq_body = faq.get_json()
    assert faq_body["source"] == "faq"
    assert faq_body["citations"]

    # 2. thumbs up on that answer
    assert (
        client.post("/api/feedback", json={"message_id": faq_body["message_id"], "rating": "up"}).status_code
        == 204
    )

    # 3. RAG answer with citations for an open question
    router.intent = "unseen_intent"
    router.confidence = 0.4
    rag = client.post(
        "/api/chat",
        json={"session_id": session, "message": "What format should I submit the report in?"},
    )
    assert rag.status_code == 200
    rag_body = rag.get_json()
    assert rag_body["source"] == "rag"
    assert rag_body["citations"]
    assert rag_body["sample_content"] is True

    # 4. refusal for something outside the knowledge base
    unknown_question = "Which bus goes to the Lahore office?"
    fallback = client.post("/api/chat", json={"session_id": session, "message": unknown_question})
    fallback_body = fallback.get_json()
    assert fallback_body["source"] == "fallback"
    assert fallback_body["citations"] == []

    # 5. admin sees the traffic
    stats = client.get("/admin/stats", headers=admin_headers).get_json()
    assert stats["chats"] >= 3
    assert stats["unanswered_count"] >= 1
    assert any(item["intent"] == "task_deadline" for item in stats["top_intents"])

    # 6. promote the refused question into the FAQ table
    queue = client.get("/admin/unanswered", headers=admin_headers).get_json()["items"]
    entry = next(item for item in queue if item["question"] == unknown_question)
    promote = client.post(
        f"/admin/unanswered/{entry['id']}/promote",
        headers=admin_headers,
        json={
            "question": unknown_question,
            "answer": "SAMPLE: ask intern support for commute guidance through a portal ticket.",
        },
    )
    assert promote.status_code == 201

    # 7. the same question is now answered deterministically (Rasa still does not know it)
    router.intent = "unseen_intent"
    router.confidence = 0.3
    again = client.post("/api/chat", json={"session_id": session, "message": unknown_question})
    again_body = again.get_json()
    assert again_body["source"] == "faq"
    assert "intern support" in again_body["reply"].lower()

    # 8. downstream feedback on the promoted answer still works
    assert (
        client.post(
            "/api/feedback",
            json={"message_id": again_body["message_id"], "rating": "down", "comment": "needs detail"},
        ).status_code
        == 204
    )
    stats_after = client.get("/admin/stats", headers=admin_headers).get_json()
    assert stats_after["ratings_count"] == 2
    assert stats_after["avg_rating"] == 0.5
