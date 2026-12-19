---
description: Review proposals from the observer, /remember and memory_extract (accept, reject with a reason, or edit)
---
Call `memory_review_list` (limit 10, or the number I give here: $ARGUMENTS). It shows conflicts first, then the rest by score, each with its verbatim evidence quotes and check results, followed by any legacy proposed entries, proposed links and likely duplicate entities.

Show me each proposal compactly:
`PR-… · action kind · title` / statement / the quotes (speaker: “…”) / target entry for add_evidence, supersede or conflict / any note (e.g. judge error, unverified quotes).
For conflicts, also `memory_get` the target and show both claims side by side.

Suggest accept / reject / edit for each, with a one-line reason; flag anything whose quotes do not really say what the statement claims. Let me answer in bulk (e.g. "accept 1-3, reject 4 not_decided, edit 5 title=…"). Then apply only what I said:
- accept → `memory_review_decide id action=accept`;
- reject → `memory_review_decide id action=reject reason=not_decided|wrong|duplicate|trivial|sensitive|other` (ask me for the reason if I didn't give one; it teaches the observer);
- edit → `memory_review_decide id action=edit_accept edits={...}` (title, statement, rationale, kind, tags, links, cause, fix, quantities).

Legacy items, if listed: entries via `memory_set_status` (accepted/deprecated), links via `memory_link_review`, duplicates via `memory_entity_merge keep_id merge_id`.

Never accept anything I did not approve. Finish with `memory_lint` and report anything it finds.
