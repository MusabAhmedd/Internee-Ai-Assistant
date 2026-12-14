"""Locust load test for the FAQ/chat path (no LLM cost).

Run against a live gateway:
    python -m locust -f tests/load/locustfile.py --headless \
        -u 10 -r 2 -t 20s --host http://localhost:8000
"""

from __future__ import annotations

import uuid

from locust import HttpUser, between, task


class ChatUser(HttpUser):
    wait_time = between(0.5, 1.5)

    def on_start(self) -> None:
        self.session_id = f"load-{uuid.uuid4().hex[:10]}"

    @task(3)
    def faq_question(self) -> None:
        with self.client.post(
            "/api/chat",
            json={"session_id": self.session_id, "message": "When are task deadlines?"},
            catch_response=True,
        ) as response:
            if response.status_code != 200:
                response.failure(f"status {response.status_code}")
            elif response.json().get("source") not in {"faq", "rag", "dialogue"}:
                response.failure("unexpected source")

    @task(1)
    def health(self) -> None:
        self.client.get("/health")
