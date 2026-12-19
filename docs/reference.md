# Reference

## Tools (MCP)

| Tool | Purpose |
|---|---|
| `memory_search`, `memory_get`, `memory_list` | Find and read entries (all kinds) |
| `memory_neighbors(id, depth, rels)` | "What verified this?", "what depends on this part?" |
| `memory_context(query, budget_tokens, focus_paths, agent, explain)` | The injected pack, for harnesses without the plugin; `explain` adds why each entry is there |
| `memory_why(entry_id, query, agent)` | Why an entry is, or is not, in the pack for a query |
| `memory_record_decision` / `_assumption` / `_verification` / `_lesson`, `memory_add_practice` | Record entries; `applies_to=[entity ids]`, `links=[{rel,to,note}]`, `supersedes=` |
| `memory_link`, `memory_link_review` | Add a typed link; accept or reject proposed ones |
| `memory_entity_upsert`, `memory_entity_merge` | Dedupe-first entities; merge duplicates (links are re-pointed) |
| `memory_set_status`, `memory_review` | Accept or deprecate; list everything awaiting review |
| `memory_review_list(limit)`, `memory_review_decide(id, action, reason, edits)` | Observer proposals with their quotes; accept / reject (with reason) / edit_accept |
| `memory_propose(kind, title, statement, quotes, …)` | Create a proposal (used by `/remember`); quotes are verified against the session log |
| `memory_observer_status`, `memory_observer_control(pause\|resume)` | Observer state and metrics; pause capture |
| `memory_facts(status\|on\|off)` | Fact extraction from sessions: state, or switch it ([observer] facts) |
| `memory_lint` | Dangling links, unknown relations, supersedes cycles, accepted→deprecated links, orphan entities, units, stale evidence |
| `memory_match_error(log_text, path)` | Solver log → matching lessons |
| `memory_attach_evidence`, `memory_reverify`, `memory_stale` | Evidence lifecycle |
| `memory_export` | Tables for reports and slides |
| `memory_extract(text, save, source)` | Notes, reports, OCR text → quote-checked proposals (preview with `save=false`) |
| `agents_md_check`, `agents_md_update(mode, write)` | AGENTS.md lifecycle |
| `memory_ask(question, as_of, max_sources)` | Cited answer from reviewed memory, with gaps |
| `memory_timeline(entity_id)` | An entity's history: decisions, supersedes, verifications, revisions |
| `memory_promote(entry_id, vault)` | Branch + commit + merge request to a shared team vault |
| `memory_savings(days)` | Context saved by packs, usage rate, never-used notes (local data) |
| `memory_import(source, apply)` | Proposals from claude-memory, claude-md, agents-md or cursor-rules (preview unless `apply`) |

`memory_search` takes `as_of=YYYY-MM-DD`.

## CLI

```
python -m fieldbook_memory                         # MCP server (stdio)
python -m fieldbook_memory daemon                  # JSON-lines service for the plugin
python -m fieldbook_memory init                    # write .agent-memory/project.toml
python -m fieldbook_memory check [--fail-if-stale] # AGENTS.md, lint counts, stale evidence, solver-version watch
python -m fieldbook_memory lint --fail [--strict]  # exit 1 on errors (or on warnings with --strict): pre-commit
python -m fieldbook_memory stale                   # exit 1 if any evidence changed
python -m fieldbook_memory context "query" [--budget 800] [--focus models/a.inp]
python -m fieldbook_memory match-error job.msg     # or - for stdin
python -m fieldbook_memory export --kinds assumption,verification --fmt md
python -m fieldbook_memory sync [--full] [--dry-run]
python -m fieldbook_memory search "job queue" | list --kind lesson --status proposed | get L-0007
python -m fieldbook_memory extract report.txt --save --doc "Rig report 2026-03" --page 12   # → proposals
python -m fieldbook_memory review [--list]          # interactive: accept / reject (reason) / edit / skip
python -m fieldbook_memory stats                    # observer metrics and guardrail
python -m fieldbook_memory observe --catch-up       # process captured sessions now (or --session ID, --status)
python -m fieldbook_memory eval --model M [--base-url U] [--judge-model J] [--fixtures DIR] [--json]
python -m fieldbook_memory context "query" --agent plan --explain   # plan, link paths, factors, left-out candidates
python -m fieldbook_memory why ID "query" [--agent plan]            # why an entry is, or is not, in the pack
python -m fieldbook_memory ask "why C3D10M?" [--as-of 2026-03-01] [--json]
python -m fieldbook_memory timeline part-bracket-rev-c
python -m fieldbook_memory confidence D-0012
python -m fieldbook_memory pages [ENTITY] [--force]   # entity-page proposals
python -m fieldbook_memory consolidate [--dry-run]    # weekly tidy-up proposals; unmerge PR-… undoes a merge
python -m fieldbook_memory forget ID | --entity E | --session S [--yes]
python -m fieldbook_memory guard --install | --staged
python -m fieldbook_memory scan-secrets [--fix]      # secrets in the vault and AGENTS.md
python -m fieldbook_memory models list | pull embed  # local embedding model (downloads once, verified)
python -m fieldbook_memory savings [--days 30] [--json]   # context saved, used notes, never-used notes (local)
python -m fieldbook_memory graph-health [--json]     # orphans, pages missing, unverified claims, conflicts
python -m fieldbook_memory facts [status|on|off|list] # fact extraction from sessions
python -m fieldbook_memory import claude-memory|claude-md|agents-md|cursor-rules [--apply] [--from PATH]
python -m fieldbook_memory promote ID [--vault ENG] [--no-push] | vaults [status|sync] | resolve FILE…
python -m fieldbook_memory doctor | migrate [--write] | rebuild | backup [--to DIR] | report [--out FILE]
python -m fieldbook_memory bench retrieval [--save --label L] [--reranker llm]
python -m fieldbook_memory bench knowledge [--arms no-memory,full-vault,bm25] [--split dev|test] [--save]  # project-knowledge benchmark
python -m fieldbook_memory bench scale [--sizes 1000,5000,20000] [--keep DIR] [--save]   # cold start, pack latency, cache size
```

**Upgrading from v0.3:** run `fieldbook migrate` to see the diff. `migrate --write` makes a backup first, then adds `schema: 4`, validity dates and `origin`. v0.4 reads older files without migrating. It refuses to write files with a newer schema.

**Daemon protocol (v2):** JSON lines over stdio; see [adapters/generic/README.md](../adapters/generic/README.md) for every method.

## Environment variables (Python side)

| Variable | Default | |
|---|---|---|
| `MEMORY_LLM_BASE_URL` | `OPENAI_BASE_URL` | e.g. `http://localhost:8000/v1` |
| `MEMORY_LLM_API_KEY` | `OPENAI_API_KEY`, else `sk-local` | |
| `MEMORY_LLM_MODEL` | — | Fallback for every chat task (observer, verify, draft) |
| `MEMORY_<TASK>_MODEL` / `_BASE_URL` / `_API_KEY` | — | Per task: `OBSERVER`, `VERIFY`, `DRAFT`, `EMBED`, `RERANK`, `PLAN` (the last two fall back to `verify`); override `[models.<task>]` |
| `FIELDBOOK_BACKUP_DIR` | `~/.fieldbook/backups` | `fieldbook backup` / `migrate --write` |
| `MEMORY_LLM_RETRIES` / `MEMORY_BACKOFF_BASE` | 3 / 1.0 s | Retries on 429, 5xx and connection errors |
| `FIELDBOOK_SHUTDOWN_GRACE_S` | 20 | Daemon: time to finish queued observer work after OpenCode closes |
| `MEMORY_EMBED_MODEL` / `MEMORY_EMBED_BASE_URL` | — / LLM base URL | Optional hybrid search through an API |
| `FIELDBOOK_EMBED` | `auto` | `auto`, `local`, `api` or `none`; `[models.embed] provider` wins |
| `FIELDBOOK_FACTS` | — | `0` or `1`: overrides `[observer] facts` for this process |
| `FIELDBOOK_BENCH_BASE_URL` / `_MODEL` / `_API_KEY` / `_EXTRA_BODY` | `MEMORY_LLM_*` | Endpoint for `bench longmem --qa` and `--mode facts` |
| `FIELDBOOK_MODEL_DIR` | `~/.cache/fieldbook/models` | Where local models are stored |
| `MEMORY_PROJECT_DIR` | nearest dir with `.git` or `.agent-memory` from cwd | |
| `MEMORY_GLOBAL_DIR` | `~/.agent-memory-global` | Empty string disables global practices |
| `MEMORY_AUTO_SYNC_AGENTS` | off | `1` to refresh the block after writes |
| `MEMORY_LLM_MAX_TOKENS` / `MEMORY_LLM_TIMEOUT` | 4096 / 180 s | |

`<think>…</think>` blocks from reasoning models are stripped, and JSON is parsed out of code fences, so `response_format` support isn't required. The `openai` package is only imported when an LLM or embedding call is actually made.
