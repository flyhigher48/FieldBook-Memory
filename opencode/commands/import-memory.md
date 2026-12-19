---
description: Import CLAUDE.md, AGENTS.md, Cursor rules or Claude Code memory as proposals to review
---
Import existing memory from $ARGUMENTS (one of: claude-memory, claude-md, agents-md, cursor-rules; if empty, preview all four).

1. Call `memory_import(source, apply=false)` and show me the preview: what is new, what is already in memory, and what was skipped.
2. Point out items whose guessed kind looks wrong, and items that are not project knowledge (personal preferences, one-off instructions).
3. Only after I say so, call `memory_import(source, apply=true)`. Then remind me to review the proposals with /review-memory: nothing is accepted automatically.
