---
description: Propose this session's decisions, conventions, assumptions and checks for project memory
---
Review this session for durable project memory. Nothing is saved directly: each item becomes a proposal that I accept in /review-memory.

1. List what we actually settled: decisions I agreed to, conventions I stated, modelling assumptions (with validity range and basis), verifications we ran (with their numbers and units) and solver lessons (error → cause → fix). Skip task status, TODOs and options we only discussed or rejected.
2. For each, call `memory_search` first. If an accepted entry already says it, skip it; if one conflicts, show me both.
3. For links, use only existing entity ids (`memory_search kind=entity`); if a part, model file, load case or material is missing, ask me before creating it with `memory_entity_upsert`.
4. Show me the list and wait for my go-ahead.
5. For each approved item call `memory_propose` with kind, a short title, a one-sentence statement, `quotes` = my exact words (and the tool output for verifications and lessons) copied verbatim from this session, `rationale` only if I gave a reason, and `links=[{"rel": "applies_to", "to": "<entity id>"}]`. Quotes are checked against the session log; report any it marks unverified.
6. Then show the new proposals with `memory_review_list` and offer to accept them right away.

Extra focus from me, if any: $ARGUMENTS
