"""Small synthetic smoke test; never use real intern data."""

import uuid

from locust import HttpUser, between, task


class ChatUser(HttpUser):
    wait_time = between(0.5, 1.0)

    def on_start(self):
        self.session_id = str(uuid.uuid4())

    @task
    def chat(self):
        with self.client.post(
            "/api/chat",
            json={"session_id": self.session_id, "message": "When are task deadlines?"},
            name="POST /api/chat",
            catch_response=True,
        ) as response:
            if response.status_code != 200:
                response.failure(f"HTTP {response.status_code}")
            else:
                try:
                    if response.json().get("source") not in ("faq", "rag", "fallback"):
                        response.failure("Invalid source")
                except ValueError:
                    response.failure("Invalid JSON")
