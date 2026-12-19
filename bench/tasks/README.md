# Task benchmark (template)

The retrieval benchmark (`fieldbook bench retrieval`) measures whether the right entries reach the
pack. The task benchmark measures whether that changes what the agent *does*. It runs on your own
workflows, so this folder holds only a template. Copy `tasks.example.toml` to `tasks.toml` and fill in
tasks from your project.

Run each task twice, each time in a fresh session: once with memory and once without
(start the prompt with `!nomem`). Then score it:

| metric | how |
|---|---|
| success | the `check` command passes, or a reviewer marks the result correct |
| memory-consistent | the agent did not contradict an accepted entry (`must_respect`) |
| cited | the answer cites the IDs in `should_cite` |
| turns / tokens | from the harness's session stats |
| repeated mistakes | a known error (`avoid_signatures`) shows up in the tool output |

Record results in `results.jsonl`, one JSON object per run:
`{"task", "memory": true|false, "success", "consistent", "cited", "turns", "tokens", "when"}`.
Two runs per task are noisy: repeat the set and compare medians.
