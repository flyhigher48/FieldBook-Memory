# The vault

```
.agent-memory/                      # commit this; open it in Obsidian
  project.toml                      # constants, entity types, budgets, hashing policy
  decisions/D-0012-use-c3d10m-for-bracket-fillets.md
  practices/P-0001-….md
  assumptions/A-0003-bolt-holes-fully-fixed.md
  verifications/V-0004-mesh-convergence-at-fillet.md
  lessons/L-0007-contact-chatter-at-bolt-head-stalls-step-2.md
  entities/part/part-bracket-rev-c.md
  entities/model_file/model_file-bracket-static-inp.md
  journal/2026/12/2026-12-08-3f9a1c.md   # J-20261208-3f9a1c: one per root session per day
  proposals/open/PR-20261208-001.md # awaiting review (also rejected/, archived/)
  metrics.json, observer/negatives.jsonl # acceptance metrics; last rejections
  .inbox/                           # gitignored: raw captured messages (pruned after 14 days)
  .cache/                           # gitignored: index.sqlite (embeddings), last solver error
~/.agent-memory-global/practices/GP-0001-….md   # cross-project practices
AGENTS.md                           # your text + a managed block
```

| Kind | ID | Body sections |
|---|---|---|
| decision | `D-0001` | Context / Decision / Rationale / Alternatives considered / Consequences |
| practice | `P-0001`, `GP-0001` | Rule / Why / Example |
| assumption | `A-0001` | Statement / Applies to / Validity range / Basis |
| verification | `V-0001` | Objective / Method / Results / Conclusion, plus `quantities` |
| lesson | `L-0001` | Symptom / Cause / Fix / How to detect early, plus `signatures` |
| entity | `<type>-<slug>` (the file stem) | Description, plus `aliases`, `attrs` |
| journal | `J-20261208-3f9a1c` | Goal / Work done / Runs & results / Files & parts touched / Open questions / Not proposed |

Front matter is one JSON value per line, which is also valid YAML:

```yaml
---
id: "L-0007"
kind: "lesson"
title: "Contact chatter at bolt head stalls Step-2"
status: "accepted"
tags: ["contact", "abaqus-2024"]
links: [{"rel": "applies_to", "to": "model_file-bracket-static-inp"}, {"rel": "fixed_by", "to": "D-0012"}]
evidence: [{"path": "models/bracket_static.inp", "sha256": "…", "size": 1849302, "mode": "full", "recorded": "…"}]
signatures: ["too many attempts made for this increment"]
---
```

- **Statuses:** `proposed` → `accepted` → `superseded` / `deprecated`. Only accepted entries are injected or reach AGENTS.md.
- **Relations:** `applies_to, depends_on, verified_by, supersedes, caused_by, fixed_by, derived_from, contradicts, related`. Front-matter `links` are typed. A `[[wikilink]]` in the body counts as `related`.
- **Link resolution:** a link resolves by exact id, then by leading id, then by file stem, so renaming a title never breaks it. Slugs are fixed at creation.
- **Proposed links:** a link is `proposed` while either end is not accepted. Accepting an entry also accepts its proposed links to accepted entries.
- **Generated Links section:** each file ends with a `## Links` list of `[[file-stem|ID]]` wikilinks, generated from `links`, so Obsidian's graph view shows the edges. Edit the front matter, not that list. Text you add below it is kept.
- **Entities never duplicate:** `memory_entity_upsert` fuzzy-matches name and aliases (token Jaccard ≥ 0.6, or a substring of an alias) and returns the existing entity.
- **v0.1 compatibility:** v0.1 vaults load unchanged. Missing fields get defaults, and re-saving a v0.1 entry adds no empty keys. After upgrading, `check` reports AGENTS.md as stale once, because the block hash now covers links and evidence.

## project.toml

Every key is optional. `fieldbook init` writes a commented template covering packs, constants, injection,
retrieval, agent profiles, classification, retention, team vaults, consolidation, the observer and per-task
models. A minimal engineering project:

```toml
packs = ["engineering"]          # base is always on; also: software, research

[constants]                      # first line of every pack, top of the AGENTS.md block
units = "N, mm, s, tonne, MPa"
solver = "Abaqus 2024"

[injection]
budget_tokens = 1500
# tool_pattern = "abaqus|solidworks"   # default: the packs' patterns

[security]
redact = true                  # replace secrets with [REDACTED] on every write

[evidence]
hash_max_mb = 200                # above this: sha256 of first + last 8 MB + size
skip_ext = [".odb", ".sim"]      # path and size only

[models.observer]                # optional: any OpenAI-compatible server
model = "llama3.1-8b"
base_url = "http://localhost:8001/v1"
api_key = "env:LOCAL_LLM_API_KEY"   # read from the environment, never stored
```

## Obsidian

Open `.agent-memory/` as a vault, and add `.obsidian/` to `.gitignore`. Editing in Obsidian is safe:

- the daemon and the MCP server re-read only files whose mtime changed;
- the property editor's YAML (block lists, list-of-maps) is read back;
- `lint` catches broken links.

Example Dataview queries:

```dataview
TABLE status, file.link FROM "assumptions" WHERE contains(links.to, "part-bracket-rev-c")
```
```dataview
TABLE quantities.value AS value, quantities.unit AS unit, status FROM "verifications" SORT file.name
```
```dataview
LIST FROM "lessons" WHERE status = "accepted" AND contains(tags, "abaqus-2024")
```
