---
description: Record a solver/CAD lesson from the last error and its fix
---
Record a lesson from the solver or CAD error we just dealt with.

1. Find the error: the most recent failed tool output in this session, or a `.msg`/`.sta`/`.dat`/`.log` file I name here: $ARGUMENTS. If it's a file, call `memory_match_error` with `path=`; otherwise with `log_text=` and the relevant excerpt. This also stores the error's signatures. If it reports an existing lesson that already covers this, show it to me and ask whether to update it (record a new one with `supersedes`) instead of adding a duplicate.
2. Draft the lesson:
   - **Symptom**: what we saw, in one or two sentences, quoting the key solver message.
   - **Cause**: what actually caused it, as we established it (say "unconfirmed" if we didn't).
   - **Fix**: exactly what we changed, with values (e.g. stabilization factor, increment size, element type).
   - **How to detect early**: a check that would have caught it sooner, if any.
3. Work out the links: `applies_to` the model file and part (call `memory_entity_upsert` with type `model_file` / `part` to get their ids), and `fixed_by` any decision that encodes the fix (`memory_search` for it; if the fix is a new modelling choice, offer to record that decision first).
4. Show me the draft and the links, and wait for my go-ahead.
5. Save with `memory_record_lesson` and `use_last_error=true` (or pass `signatures=[…]` / `log_text=` explicitly), plus `applies_to=[…]` and `fixed_by=[…]`.
