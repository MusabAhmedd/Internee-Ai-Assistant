# Rasa workflows

## 1. Project layout

```text
rasa/
  config.yml                 DIET + sparse features, TED, RulePolicy, FallbackClassifier
  domain.yml                 intents, entities, slots, forms, responses, actions
  data/nlu.yml               36 intents (English + Roman-Urdu), entities, synonyms
  data/rules.yml             FAQ -> action_rag_lookup, form start/cancel/handoff
  data/stories.yml           small talk and FAQ dialogue
  actions/actions.py         form validation, RAG lookup, escalation
  endpoints.yml              action endpoint + SQL tracker store
  credentials.yml            REST channel
  tests/nlu_test_data.yml    held-out NLU (97 utterances)
  tests/test_stories.yml     held-out core (18 stories)
```

## 2. Intents

- **Task:** `task_submission`, `task_deadline`, `task_guidelines`, `task_submission_guide`,
  `submission_format`, `late_submission`, `plagiarism_policy`, `inform_task`.
- **Certificate:** `certificate_request`, `certificate_query`, `certificate_delay`,
  `inform_certificate`.
- **Policy:** `stipend_policy`, `stipend_payment_status`, `attendance_policy`, `leave_request`,
  `working_hours`, `communication_channels`, `tool_access`, `grading_criteria`,
  `project_feedback`, `internship_duration`, `onboarding_process`, `mentor_assignment`,
  `tech_issue`.
- **Control:** `greet`, `goodbye`, `thank_you`, `bot_challenge`, `contact_human`, `cancel`,
  `inform_deliverable`, `nlu_fallback`.

Entities: `week`, `task_name`, `deliverable_type`, `certificate_type`, `completion_week`
(with synonyms, e.g. `zipped` -> `zip`).

## 3. Forms

### Task submission form

`task_submission_form`, required slots in this order:

1. `week`
2. `task_name`
3. `deliverable_type`

Prompts:

- "Which week is the task for? Please say a week number from 1 to 6."
- "Which task are you submitting? For example: week 3 feature build."
- "What are you submitting: a PDF document, a ZIP archive, or a public URL?"

Validation (`actions.py`):

- `week`: accepts `3`, `week 3`, `3rd week`, `week three`; rejects outside 1–6.
- `task_name`: rejects blank, >100 chars, question-like text (`?`, `what/why/how/...`) and
  bare week values; otherwise accepts.
- `deliverable_type`: maps `pdf/document/report`, `zip/archive`, `url/link/public url`,
  `pull request/pr`, `video link`.

On completion, `validate_task_submission_form` calls the gateway internal RAG endpoint with a
week-specific prompt and returns the published rules plus the week/deliverable. It does not
invent a policy and does not look up personal records. The call uses `fast=true`, so the
gateway returns a deterministic extractive answer instead of waiting on Groq.

Slot-fill precedence: while a form is active, rules for `inform_task`,
`inform_deliverable`, `inform_certificate` and (for the certificate form)
`internship_duration` predict the form action. Without these, a generic FAQ rule such as
`submission_format` could preempt the form when the intern types a short answer like "zip".
The `internship_duration` FAQ rule is disabled while a form is active so "6 weeks" fills the
certificate period.

### Certificate query form

`certificate_query_form`:

1. `certificate_type` (`completion`, `experience`)
2. `completion_week` (1–6; accepts "6 weeks")

Prompts:

- "Which document do you need: the completion certificate or an experience letter?"
- "Which week or internship period are you asking about? Please answer with a number from 1 to 6."

On completion it calls the gateway and returns the published eligibility rules with an explicit
"I cannot look up your personal record" notice when appropriate.

## 4. Slot mappings and topic switching

Each slot uses `from_entity` plus `from_text` with a `not_intent` guard. The guard lists
knowledge/small-talk intents (stipend, attendance, deadline, certificate, greeting, human,
cancel, etc.) so they are **not** swallowed as slot values.

When a guarded intent arrives mid-form:

1. The slot mapping does not fire.
2. The matching FAQ rule answers the question via `action_rag_lookup` (gateway RAG/FAQ).
3. The form remains active; the next slot answer resumes it.

Example verified end to end:

| User | Bot |
|---|---|
| I want to submit my task | Which week is the task for? |
| What is the stipend policy? | (stipend answer; form preserved) |
| week 3 | Which task are you submitting? |
| feature build | What are you submitting: PDF, ZIP or URL? |
| zip | "Here is your submission checklist for week 3 (feature build), deliverable type: zip: …" |

## 5. Rules

- Each knowledge intent -> `action_rag_lookup` (the action emits a `gateway_route: knowledge`
  custom payload; the gateway answers and Rasa does not duplicate the answer).
- Small talk -> `utter_*` responses.
- `contact_human` -> `action_escalate` (deactivates forms, explicit escalation text).
- Form starts:
  - `task_submission_guide` -> `task_submission_form`
  - `certificate_query` / `certificate_request` -> `certificate_query_form`
- Form handoff: `contact_human` inside either form -> deactivate + escalate.
- Cancel: `cancel` inside either form -> deactivate + `utter_form_cancelled`.

## 6. Fallback and out-of-scope

- `FallbackClassifier` threshold 0.6; `nlu_fallback` -> `action_handle_fallback`
  (two-stage: `utter_ask_rephrase`, then `utter_escalate`).
- The gateway **does not** forward `nlu_fallback` text outside active forms; it uses its own
  RAG/refusal path so unknown questions reach the unanswered queue. This is a deliberate
  single-path choice (documented in `KNOWN_GAPS.md`).
- `action_rag_lookup` on gateway failure emits `utter_knowledge_unavailable` instead of
  inventing an answer.

## 7. Configuration

`rasa/config.yml`:

- Language `en`; pipeline `WhitespaceTokenizer`, `RegexFeaturizer`, `LexicalSyntacticFeaturizer`,
  `CountVectorsFeaturizer` (word + char_wb), `DIETClassifier` (80 epochs, 50 dim),
  `EntitySynonymMapper`, `FallbackClassifier(0.6)`, `RegexMessageHandler`.
- Policies: `MemoizationPolicy`, `TEDPolicy` (max_history 5, 100 epochs), `RulePolicy`
  (core_fallback_threshold 0.3, enable_fallback_prediction true).
- Assistant id: `placeholder_internee_assistant_v1` (required for Rasa Pro; harmless OSS).

## 8. Training and testing (actual)

```sh
docker run --rm \
  -v "$PWD/rasa:/app" \
  --entrypoint rasa internee-rasa:test \
  train --out /app/models --fixed-model-name intern-assistant --force
```

- `rasa data validate`: no story structure conflicts; warnings only for intents/utterances not
  referenced by stories (expected for FAQ intents handled by the gateway).
- `rasa test nlu --nlu tests/nlu_test_data.yml`: accuracy **0.845**, macro F1 **0.840**
  (97 held-out utterances).
- `rasa test core --stories tests/test_stories.yml`: **18/18** correct, F1 1.000.
- `scripts/rasa_conversation_test.py` against the Compose stack: **PASS** (task form, topic
  switch, certificate form, cancel, escalation).

To retrain after editing `rasa/`:

```sh
docker compose exec rasa rasa train --out /app/models --fixed-model-name intern-assistant --force
docker compose restart rasa
```

The model volume persists; restarting Rasa alone does not retrain.

## 9. Known limitations

- NLU support for some classes is only 3 held-out utterances; treat metrics as indicative.
- `from_text` mappings can capture a short phrase intended as a topic switch if the classifier
  is unsure; validation then rejects it and the form re-prompts.
- The gateway owns FAQ/RAG, so Rasa's own NLG for FAQ intents is not used.
- Session persistence uses the SQL tracker; restarts keep the tracker in the `tracker` volume.
- Quick replies are static text, not context-aware buttons.