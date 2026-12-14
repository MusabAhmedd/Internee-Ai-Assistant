# Three-minute demo script (SAMPLE only)

Before the demo, start the services and verify `/health`. With no API key the LLM reports down; offline extractive answers are marked as such. Do not present these fictional SAMPLE policies as real.

1. Open `/demo`; show the SAMPLE disclaimer. Ask “When is my task deadline?” and point out the FAQ source and sample label.
2. Ask an open question about the sample handbook and show the retrieved citations. If it refuses, explain the confidence threshold rather than implying an answer exists.
3. Ask an unrelated question; show the refusal. Use a thumbs rating.
4. Open `/admin/dashboard`, enter your own admin token and show the unanswered queue and feedback. Promote an unanswered question with an explicitly SAMPLE answer; re-ask the exact question to see FAQ matching.
5. State the limitations: form topic-switching and answer grounding remain unreliable; no real Internee policies, no live OpenAI evaluation and Docker deployment unverified. See KNOWN_GAPS.md.
