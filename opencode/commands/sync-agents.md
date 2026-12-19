---
description: Check AGENTS.md against project memory and create or refresh it
---
Call `agents_md_check`.

- If it recommends "create", call `agents_md_update` with mode="full" and write=false.
- If it recommends "sync", call `agents_md_update` with mode="block" and write=false (use mode="full" instead if I wrote "full" here: $ARGUMENTS).
- If it says up to date, tell me and stop.

Show me the diff. For a "full" draft, check every command it lists against the repo and point out anything you can't verify. Apply with write=true only after I confirm.
