---
description: List entries whose evidence files changed and walk through re-verification
---
Call `memory_stale`.

If nothing is stale, say so and stop. Otherwise, for each entry (one at a time, most important kind first: verification, assumption, decision, lesson):

1. `memory_get` the entry and show me its claim and which evidence file changed.
2. Look at what changed in the file if you can (git diff, or compare the relevant keywords/sections of the `.inp`), and tell me whether the entry's claim plausibly still holds.
3. Ask me what to do:
   - **still valid** → `memory_reverify <id>` with a short note on what was checked;
   - **needs a new check** → leave it flagged and note the check to run (for verifications: which mesh/run to repeat);
   - **no longer true** → draft the replacement and record it with `supersedes=<id>` after I confirm.

Extra instructions: $ARGUMENTS
