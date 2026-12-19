---
description: Fact extraction from sessions — status, on or off
---
Argument: $ARGUMENTS

- empty or `status` → call `memory_facts action=status` and report it in one or two lines: on or off, why (project.toml or the FIELDBOOK_FACTS override), how many facts are stored, and whether an observer model is configured (without one, nothing is extracted).
- `on` → `memory_facts action=on`.
- `off` → `memory_facts action=off`. Facts already saved stay searchable; delete them with `fieldbook forget` if needed.

Facts are short dated statements the observer saves from sessions, each with a quote, without a review step. They rank below reviewed entries and never go into AGENTS.md or exports.
