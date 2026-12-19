# Features

## Engineering features

- **Evidence and staleness:** `memory_attach_evidence(id, path)` stores the repo-relative path, size and hash. When the file changes, the entry is flagged `⚠ evidence changed` in packs, `memory_get`, `agents_md_check`, `lint` and `stale`. The flag is computed on read and never written to the file. After reviewing, `memory_reverify(id)` re-hashes the files and appends `verified_on` to a *Verification log* section.
- **Verification quantities:** `[{"name","value","unit","criterion","passed","mesh_size","run"}]`. Lint warns when `unit` is missing. Link runs by id (`"run": "mlflow:7f3a…"`); never paste raw results.
- **Solver-error lessons:** `***ERROR`/`***WARNING` blocks (including wrapped lines) and known phrases are pulled from `.msg/.sta/.dat/.log` text. Each one is normalised to a stable signature: lowercase, with paths, quoted names, instance/node/element ids and numbers removed. An exact signature hit scores 1.0; otherwise BM25 runs over Symptom + signatures. The top 3 lessons come back with their `fixed_by` targets. Each match also saves the signatures, so `/lesson` (`use_last_error=true`) can fill them in. New lessons get a solver tag such as `abaqus-2024`.
- **Solver-version watch:** when `constants.solver` changes, `fieldbook check` reports the change. It also lists accepted lessons and decisions tagged with another version of that solver.
- **Ingestion from OCR text and reports:** `memory_extract(text, save, source={"doc": "...", "page": 12})` runs the observer pipeline over the document. Paragraphs count as authoritative `document` messages, so the confirmation rule is met by the document's own words. `save=false` previews the candidates that pass the checks; `save=true` creates proposals, never entries. The named document becomes a `source_doc` entity, and accepted entries link `derived_from` it, with the page in the link note.
- **Export:** `memory_export` and `python -m fieldbook_memory export --kinds assumption,verification --fmt md|csv|json [--entity part-…] [--preset assumptions|verification|decisions]` build a traceable table: ID, statement, basis, applies to, verified by, status and evidence state. Entries with `exportable: false` never appear in exports or AGENTS.md.

## Domain packs

`packs = ["engineering"]` in `project.toml` (default; `base` is always on). Built in: `engineering` (parts, model files, load cases, materials; Abaqus/Slurm error signatures), `software` (repos, services, APIs, dependencies, incidents; Python tracebacks, pytest, GitLab CI), `research` (papers, claims, datasets, experiments). A pack is a folder with `pack.toml`: `entity_types` (aliases, `key_attrs`, evidence, ephemeral), `kinds`, `signatures` entry points, `checks`, `tool_pattern`, `export_presets`, `agent_profiles`. Project-specific packs go in `.agent-memory/packs/<name>/pack.toml`. Conflicting packs are refused at load; the error shows in `fieldbook doctor`, and only `base` loads.

## Importing existing memory

`fieldbook import <source>` turns memory you already have into **proposals to review**; nothing is accepted automatically.

| source | reads |
|---|---|
| `claude-memory` | Claude Code's auto-memory for this project (`~/.claude/projects/<path>/memory/`: `MEMORY.md` and its topic files). Notes of type `user` (about a person, not the project) are skipped. |
| `claude-md` | `CLAUDE.md`, `.claude/CLAUDE.md`, `.claude/rules/*.md` |
| `agents-md` | `AGENTS.md`, except the block FieldBook writes there itself |
| `cursor-rules` | `.cursorrules`, `.cursor/rules/*.md(c)` |

Each bullet or paragraph becomes one proposal: the kind (practice, decision or lesson) is guessed from the wording, the source line is quoted as evidence with its file and line, and secrets are redacted. Items already in memory or already proposed are not proposed again. Without `--apply` it only previews. `--from PATH` reads another file or folder.

Re-running is safe: `.agent-memory/imports.json` remembers what was proposed, so only new text is proposed, and lines that changed or disappeared since the last import are listed for review. Agents can do the same with `memory_import(source, apply)` or `/import-memory`.

## Savings report

`fieldbook savings [--days 30] [--json]` (or `memory_savings`, `/memory-savings`) shows, from local data only:

- packs served, and how many held no entries (nothing relevant in memory);
- the average pack size against the whole vault, and the context avoided in total;
- how often injected notes were then used by the agent, overall and per agent;
- the most-used notes, and notes older than 90 days that were never used (candidates to archive or improve).

Every pack the daemon or `memory_context` serves is logged with its size only (no query or pack text) in `.agent-memory/.cache/usage.jsonl`, kept 30 days. Figures use about four characters per token. "Avoided" compares each pack with pasting every accepted entry; it is not billed cost. Nothing is sent anywhere.

## Time

Entries carry `valid_from`, `valid_until` and `applies_to_revision` (pinned on write from the linked entities' key attributes, such as part revision and solver version). Superseding or deprecating an entry sets `valid_until`. `memory_search(as_of=…)`, `memory_ask(as_of=…)` and history questions read the past. `memory_timeline(entity)` lists an entity's history. Entries pinned to a revision that has since changed are flagged `⚠ revision changed`, never deprecated automatically.

## Confidence, entity pages, consolidation

- **Confidence** = sigmoid(log1p(quotes + runs + docs) − 1.5·contradictions − 0.5·years without support). It is computed on read: `fieldbook confidence ID` explains it, and `memory_get` shows it.
- **Entity pages:** `fieldbook pages [ENTITY]` drafts a short summary of an entity's reviewed neighbourhood. The `draft` model writes it when one is configured; otherwise one bullet per entry. Every bullet must cite a 1-hop neighbour, and every number must occur in the cited entries; bullets that fail are dropped. The page arrives as an `entity_summary` proposal with a diff. Once accepted, it lives between `<!-- entity-summary:begin … -->` markers in the entity file. Packs prefer it. A changed neighbourhood makes it stale, and the weekly job proposes a refresh.
- **Consolidation** runs weekly (daemon) or via `fieldbook consolidate [--dry-run]`. It proposes:
  - `flag_conflict`: same subject, different numbers;
  - `merge`: near-duplicates; reversible with `fieldbook unmerge PR-…`;
  - `promote`: ≥ 3 lessons with the same signature or fix become a practice;
  - `deprecate`: injected ≥ 20 times, never used, older than 90 days, low confidence;
  - `archive_entity`;
  - `relink`: dangling links;
  - `link_orphan`: an entry with no links gets `applies_to` links to the entities its text names, or `related` links to the most similar entries (at most 5 per run).

  The cap is 10 per run, ranked conflicts first. A rejected suggestion is not repeated for 90 days.
- **Graph health:** `fieldbook graph-health [--json]` lists where the graph is thin or inconsistent: orphans (entries with no links; practices excluded), busy entities (≥ 5 entries) without a current page, entities with decisions or assumptions but no verification, failed verifications with no lesson, dangling links, unresolved contradictions, and superseded entries whose successor was deprecated. It only reports; consolidation and `fieldbook pages` act on it. `fieldbook report` includes a one-line summary.

## Asking memory

`memory_ask(question, as_of, max_sources=12)` / `fieldbook ask "…"` answers from reviewed entries only:

- Every sentence must end in `[ID]` citations of the sources it was given.
- Uncited sentences, sentences citing anything else, and sentences with numbers that are not in the cited entries are removed (and counted).
- `gaps` lists what memory does not say.
- Without a model, the answer is extractive.
- The `ask` classification cap applies.

## Trust: classification, redaction, guard, forget, provenance

- **Levels:** `[classification] levels = ["public", "internal", "restricted"]` (the default; add your own, least to most sensitive). Set `default`, `repo_max` (the most a commit may contain), and `max_level_for` per use (`agents_md`, `export`, `ask`, `global_vault`, `observer`). An entry's `level` is in its front matter. Agent profiles may set `max_level`.
- **Secret redaction:** API keys, tokens, passwords, private keys and credentials in URLs are replaced with `[REDACTED]` on every write: entries, proposals, observer transcripts, team promotions and merged files. A redacted entry gets the tag `redacted`, and `/remember` refuses text that contains a secret. The rules match known token formats and `key = value` assignments whose value looks like a secret, so ordinary prose is left alone. `fieldbook scan-secrets [--fix]` checks the vault and AGENTS.md; `doctor` reports what it finds. Turn redaction of entry writes off with `[security] redact = false`.
- **Guard:** `fieldbook guard --install` adds a pre-commit hook. `guard --staged` blocks a commit that stages an entry or proposal above `repo_max`, a memory file or AGENTS.md containing a secret, or any text file quoting a restricted entry's ID. It checks the staged blob, not the working copy.
- **Observer:** a candidate that touches a restricted entity is proposed at that level and never auto-accepted.
- **Forget:** `fieldbook forget ID | --entity E | --session S [--yes]` deletes the entry, the links to it, its usage counts and the proposals about it. For a session, it also deletes the captured messages and journals. It writes a hash-only tombstone, so the observer drops look-alike candidates and never captures that session again. It lists the committed paths to purge from git history.
- **Retention:** `[retention] inbox_days`, `journal_days`, `rejected_days`, applied hourly by the daemon.
- **Provenance:** `origin` (`manual`, `observer:<session>`, `extract:<doc>#<page>`, `consolidation`, `promoted:<project>/<id>`) and `origin_model` are written on accept and shown by `memory_get`.

## Team vaults

```toml
shared = [{ path = "~/vaults/eng", namespace = "ENG", level_max = "internal", writable = false, sync = "auto" }]
```

A shared vault is a git checkout holding `decisions/`, `practices/`, …, plus a `vault.toml` (`namespace`, `merge_request = true`, `[reviewers] "*" = ["alice"], decision = ["bob"]`).

- **Reading:** its entries appear as `ENG:P-0012` in search, packs and ask. They are never written in place unless `writable = true`.
- **Promotion:** `memory_promote(id, vault)` / `fieldbook promote ID` commits the entry under the vault's next ID on a `promote/<id>-<date>` branch, in a temporary worktree. It then pushes, and on GitLab opens a merge request assigned to the reviewers for that kind. The merge request is the review.
- **Sync:** `fieldbook vaults sync` fetches and fast-forwards; `sync = "auto"` vaults sync hourly from the daemon.
- **Conflicts:** `fieldbook resolve FILE` merges a conflicted memory file:
  - links, tags, evidence and signatures are combined;
  - the more final status wins;
  - differing text is kept under a heading for you to edit;
  - in JSON counters, the larger value wins.
