---
description: Propose a project memory entry to the team vault (branch + merge request)
---
I want to share $ARGUMENTS with the team vault.

1. `memory_get` each entry and show it to me with its level and links. Tell me if anything in it is specific to this project (local paths, part revisions, people) and should be reworded first.
2. Wait for my go-ahead, then call `memory_promote(entry_id, vault)` for each one.
3. Report the branch, whether a merge request was opened, and who reviews it. The entry reaches the team only when the merge request is merged.
