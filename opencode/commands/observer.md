---
description: Background observer status, pause/resume, and how it is doing
---
Argument: $ARGUMENTS

- empty or `status` → call `memory_observer_status` and summarise: on/paused, models, unprocessed messages, open proposals, acceptance rate over 30 days, what the checks dropped most, the last run (and its error, if any) and any guardrail in effect. If acceptance is low, suggest what to change (e.g. a bigger `[models.observer]`, `judge = "all"`, or rejecting with precise reasons). If there are open proposals, offer /review-memory.
- `pause` → `memory_observer_control action=pause` (nothing from sessions is captured until resumed; use it for confidential work).
- `resume` → `memory_observer_control action=resume`.

Do not change project.toml yourself; tell me the setting to change instead.
