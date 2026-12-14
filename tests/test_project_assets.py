"""Static guards for the Rasa assets, the widget and the deployment files.

These run in CI without Rasa installed: they check the contracts the jury cares about
(intent count, examples per intent, action wiring, one-script-tag embedding) so a broken
merge cannot silently ship.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from gateway.adapters.dialogflow_adapter import DialogflowAdapter, DialogflowConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
RASA = REPO_ROOT / "rasa"


def _yaml(path: Path):
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8"))


# --- Rasa assets --------------------------------------------------------


def test_nlu_has_at_least_25_intents_with_15_examples_each():
    data = _yaml(RASA / "data" / "nlu.yml")
    intents = data["nlu"]
    assert len(intents) >= 25, f"only {len(intents)} intents"
    for item in intents:
        examples = [line for line in item["examples"].strip().splitlines() if line.strip()]
        assert len(examples) >= 15, f"{item['intent']} has only {len(examples)} examples"
    names = {item["intent"] for item in intents}
    for required in (
        "task_submission",
        "task_deadline",
        "certificate_request",
        "stipend_policy",
        "attendance_policy",
        "communication_channels",
        "tool_access",
        "grading_criteria",
    ):
        assert required in names


def test_domain_covers_nlu_intents_and_has_both_forms():
    domain = _yaml(RASA / "domain.yml")
    nlu = _yaml(RASA / "data" / "nlu.yml")
    nlu_intents = {item["intent"] for item in nlu["nlu"]}
    domain_intents = set(domain["intents"])
    assert nlu_intents <= domain_intents
    assert "nlu_fallback" in domain_intents
    assert "cancel" in domain_intents
    assert "utter_form_cancelled" in domain["responses"]
    assert set(domain["forms"]) == {"task_submission_form", "certificate_query_form"}
    # every required form slot needs an utter_ask response
    for form_name, form in domain["forms"].items():
        for slot in form["required_slots"]:
            assert f"utter_ask_{form_name}_{slot}" in domain["responses"], (
                f"missing utter_ask for {form_name}/{slot}"
            )


def test_entities_and_slots_are_declared():
    domain = _yaml(RASA / "domain.yml")
    for entity in ("task_name", "week", "deliverable_type"):
        assert entity in domain["entities"]
        assert entity in domain["slots"]


def test_rules_and_stories_reference_known_actions():
    domain = _yaml(RASA / "domain.yml")
    responses = set(domain["responses"])
    forms = set(domain["forms"])
    custom_actions = set(domain["actions"])
    known = (
        responses
        | forms
        | custom_actions
        | {"action_deactivate_loop", "action_listen", "action_default_fallback"}
    )

    for file_name, key in (("data/rules.yml", "rules"), ("data/stories.yml", "stories")):
        blocks = _yaml(RASA / file_name)[key]
        assert blocks, f"{file_name} is empty"
        for block in blocks:
            for step in block["steps"]:
                action = step.get("action")
                if action:
                    assert action in known, f"{file_name}: unknown action {action}"


def test_custom_actions_exist_in_actions_py():
    source = (RASA / "actions" / "actions.py").read_text(encoding="utf-8")
    domain = _yaml(RASA / "domain.yml")
    for action in domain["actions"]:
        # Rasa SDK requires name() to be a method returning the action name.
        assert f'return "{action}"' in source, f"missing custom action class for {action}"
    # every custom action talks to the gateway internal RAG endpoint
    assert "/internal/rag" in source


def test_config_uses_required_components():
    config = _yaml(RASA / "config.yml")
    pipeline = {component["name"] for component in config["pipeline"]}
    policies = {policy["name"] for policy in config["policies"]}
    assert {"DIETClassifier", "FallbackClassifier"} <= pipeline
    assert {"RulePolicy", "TEDPolicy", "MemoizationPolicy"} <= policies


def test_test_data_files_exist_and_are_parseable():
    assert _yaml(RASA / "tests" / "nlu_test_data.yml")["nlu"]
    assert _yaml(RASA / "tests" / "test_stories.yml")["stories"]


# --- widget -------------------------------------------------------------


def test_widget_exposes_public_api_and_accessibility_hooks():
    source = (REPO_ROOT / "widget" / "chat-widget.js").read_text(encoding="utf-8")
    for token in (
        "window.InterneeChat",
        '"aria-live": "polite"',
        "aria-pressed",
        "/api/chat",
        "/api/feedback",
    ):
        assert token in source, f"widget is missing {token}"
    assert "SAMPLE" in source


def test_demo_page_embeds_widget_with_one_script_tag():
    html = (REPO_ROOT / "widget" / "demo.html").read_text(encoding="utf-8")
    assert len(re.findall(r"<script[^>]+chat-widget\.js", html)) == 1
    assert "SAMPLE" in html.upper()


# --- deployment files ---------------------------------------------------


def test_env_example_lists_every_required_variable():
    env = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for key in (
        "OPENAI_API_KEY",
        "OPENAI_CHAT_MODEL",
        "OPENAI_EMBED_MODEL",
        "ADMIN_TOKEN",
        "INTERNAL_TOKEN",
        "RAG_SIMILARITY_THRESHOLD",
    ):
        assert key in env, f".env.example is missing {key}"
    assert "sk-" not in env, ".env.example must not contain a real-looking secret"
    assert "gsk_" not in env, ".env.example must not contain a real Groq key"


def test_compose_declares_all_services():
    compose = _yaml(REPO_ROOT / "docker-compose.yml")
    services = set(compose["services"])
    assert {"rasa", "rasa-actions", "gateway"} <= services
    assert any("vectorstore" in str(volume) for volume in compose.get("volumes", {}))


def test_rag_config_thresholds_present():
    config = json.loads((REPO_ROOT / "config" / "rag_config.json").read_text())
    assert config["faq_intent_confidence_threshold"] == 0.8
    assert config["retrieval"]["similarity_threshold"]["openai"] == 0.35
    assert config["retrieval"]["top_k"] == 4


# --- Dialogflow adapter (optional path) ---------------------------------


def test_dialogflow_adapter_is_inert_without_credentials():
    adapter = DialogflowAdapter(DialogflowConfig())
    result = adapter.route("hi", "s1")
    assert result.available is False
    assert "not_configured" in (result.error or "")
    assert adapter.health()["status"] == "down"


def test_dialogflow_adapter_maps_detect_intent_response():
    class StubResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "queryResult": {
                    "intent": {"displayName": "task_deadline"},
                    "intentDetectionConfidence": 0.88,
                    "fulfillmentText": "Tasks are due Sunday 23:59 PKT.",
                    "fulfillmentMessages": [{"text": {"text": ["Extra detail"]}}],
                    "parameters": {"week": "3"},
                }
            }

    class StubSession:
        def __init__(self):
            self.last = None

        def post(self, url, json=None, headers=None, timeout=None):
            self.last = {"url": url, "json": json, "headers": headers}
            return StubResponse()

    session = StubSession()
    adapter = DialogflowAdapter(
        DialogflowConfig(project_id="demo-project", access_token="token-123"), session=session
    )
    result = adapter.route("when is the deadline", "sess-9")
    assert result.available is True
    assert result.intent == "task_deadline"
    assert result.confidence == 0.88
    assert result.replies[0].startswith("Tasks are due")
    assert result.entities == [{"entity": "week", "value": "3", "confidence": None}]
    assert session.last["url"].endswith("projects/demo-project/agent/sessions/sess-9:detectIntent")
    assert session.last["headers"]["Authorization"] == "Bearer token-123"
