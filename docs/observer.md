# Background observer

The observer never writes reviewed knowledge directly. It runs in the daemon's worker thread, on its own model, and produces journals and proposals, plus, unless you turn them off, short dated **facts** (see [Facts](#facts)).

**Capture.** At each checkpoint the plugin sends the session's new messages to the daemon (`observe_append`). The daemon only appends them to `.agent-memory/.inbox/<session>.jsonl`, which takes a few milliseconds, and queues the session. The checkpoints, by priority:

1. **fix_detected:** an engineering tool succeeds after a solver error.
2. **compaction:** the window about to be summarised.
3. **idle:** the session finished; debounced 20 s, and cancelled if you type again.
4. **shutdown:** OpenCode closes.
5. **catch-up:** anything left unprocessed when the daemon starts.

Subagent sessions roll up to their root session. Cursors in `.inbox/cursors.json` make every stage restartable, so a crash or a closed OpenCode loses nothing.

**Pipeline per session:**

1. **Preprocess:**
   - injected `<project_memory>` blocks are removed;
   - secrets are redacted (API keys, tokens, passwords, private keys);
   - tool output is trimmed to its error lines and tail;
   - memory-tool calls collapse to `[recorded D-0007]`;
   - the batch starts with the last 3 already-processed messages, marked context-only.
2. **Journal:** the observer model writes additions to today's journal for the root session. Without a model, or if the call fails, the journal is built deterministically: first request as the goal, prompts, tool runs with their status, files touched. Journals link `applies_to` the entities they name. They are never exported and never in AGENTS.md, and in retrieval they are only weak, recency-decayed seeds (weight 0.3, half-life 14 days) that are never expanded through.
3. **Extract:** at most 8 candidates, as strict JSON. Each one has `state` (decided / proposed / discussed) and `evidence` quotes with message number and speaker. The prompt includes the recorded titles, the known entities and your last 5 rejections; invalid JSON gets one repair retry. Extraction waits until there are 2 user messages, except at fix, compaction and shutdown checkpoints.
4. **Deterministic checks.** A candidate is dropped unless all of these pass:

   | Check | Rule |
   |---|---|
   | quotes | every quote is found (fuzzy, ≥ 90 %) in the cited message, and the speaker matches; not all quotes may come from context-only messages |
   | injection | no evidence from a message containing prompt-injection markers ("ignore previous instructions"…) |
   | confirmation | decisions, practices, assumptions: `state = decided` with a user/document quote of ≥ 5 words, or a short "yes" plus a quote of the assistant message it answers |
   | numbers | every number in title, statement, cause, fix and quantities appears in a quote; quantities need units |
   | rationale | kept only if a quote states it; otherwise blanked, not dropped |
   | lesson | an error quote and a later success or user confirmation; signatures are rebuilt from the error quote |
   | verification | at least one numeric quantity with a unit |
   | links | targets must exist; invented ids are dropped |
   | sensitivity / schema | no redacted secrets; valid kind, title and statement |
5. **Judge** (optional, `[models.verify]` or the observer model): checks that the quotes support claims with numbers (`judge = "numbers"`, the default), every claim (`"all"`), or none (`"off"`). A judge error never drops a candidate; it is noted on the proposal.
6. **Dedupe:** same claim as an open proposal → its quotes are merged there. Same as an accepted entry → an `add_evidence` proposal that only appends quotes. Contradicts an accepted entry → a `conflict` proposal, decided by the judge for entries that share an `applies_to` target, a similar title or cosine ≥ 0.75. A conflict supersedes the old entry when accepted, and is shown first.
7. **Rank and caps:** score = kind weight + user quotes + rationale/links/numbers bonuses (conflicts on top). The defaults are at most 5 new proposals per checkpoint and 15 per day. With 30 or more open, only lessons and conflicts get through. Whatever is cut is listed in the journal's *Not proposed* section.

**Review:** use `/review-memory`, `memory_review_decide(id, accept | reject | edit_accept, reason, edits)` or `python -m fieldbook_memory review`.
- **Accept** creates a normal entry whose `## Evidence` section keeps the quotes. It links `derived_from` the journal or the source document.
- **Reject** asks for a reason: `not_decided | wrong | duplicate | trivial | sensitive | other`. The last rejections are shown to the extractor as examples.
- **Expiry:** unreviewed proposals are archived after 14 days.

**Metrics and guardrails:** `metrics.json` counts proposals by kind, decisions, drops by check and runs. After at least 20 decided proposals:
- below 30 % acceptance, the observer is restricted to lessons and conflicts, at most 3 per checkpoint;
- above 70 %, `/observer` suggests the opt-in `auto_accept = ["lesson"]`.

`/observer pause` stops capture for confidential work.

**Models:** each task has its own endpoint (`[models.observer]`, `[models.verify]`, `[models.draft]`, `[models.embed]` in `project.toml`, or `MEMORY_<TASK>_MODEL` / `_BASE_URL` / `_API_KEY`).
- verify and draft fall back to observer, then to `MEMORY_LLM_*`; embed never falls back to a chat model.
- Each endpoint has a concurrency limit (`max_concurrency`, default 1).
- Calls retry 429 and 5xx responses with jittered exponential backoff (`MEMORY_LLM_RETRIES` 3, `MEMORY_BACKOFF_BASE` 1 s).
- Point the observer at its own server or port so it never competes with your main agent.

**Evaluate a model** before switching: `python -m fieldbook_memory eval --model llama3.1:8b --base-url http://gpu:8001/v1`.
- It runs the labelled transcripts in `tests/fixtures/observer/` (`*.jsonl` + `*.toml` with `[[expect]]` and `[[forbid]]`) in a scratch vault.
- It prints precision, recall, forbidden hits, drops by check and token usage.
- Add your own anonymised sessions as fixtures.

## Facts

Proposals are for decisions, lessons and practices, and each one waits for your review. Facts cover the small things said in passing that later questions depend on: "the staging database moved to db-02", "Sam owns the export job", "I prefer metric units". The observer saves them directly as `fact` entries (`F-0001`, in `.agent-memory/facts/`).

- **Backed by a quote:** each fact must quote the session word for word, using the same fuzzy quote check as proposals. A fact the model made up is dropped.
- **Dated:** relative dates are resolved against the session date, and `valid_from` is the session day.
- **Updates:** a newer fact about the same subject supersedes the older one. The old fact stays available for history questions ("what was it before?").
- **Lower trust:** facts rank below reviewed entries (weight 0.8). They never go into AGENTS.md, exports, team vaults or the review inbox. They are searched like any entry, whatever the agent profile.
- **Cost:** one extra model call per observer batch.

**On or off.** Facts are on by default, but only do anything when an observer model is configured. To switch:

| Where | Status | Turn off | Turn on |
|---|---|---|---|
| CLI | `fieldbook facts` | `fieldbook facts off` | `fieldbook facts on` |
| OpenCode | `/facts` | `/facts off` | `/facts on` |
| project.toml | | `[observer] facts = false` | `facts = true` |
| one process | | `FIELDBOOK_FACTS=0` | `FIELDBOOK_FACTS=1` |

`fieldbook doctor` and `/observer` show the current state. `fieldbook facts list` lists what is stored. Turning facts off keeps the facts already saved; remove them with `fieldbook forget`.
