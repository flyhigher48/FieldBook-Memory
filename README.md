# FieldBook-Memory
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)

**Reviewed project memory for coding agents: decisions, lessons and facts in a plain Markdown vault, served to OpenCode or any MCP client. Runs on your own model, even air-gapped.**

FieldBook gives an agent such as [OpenCode](https://opencode.ai) or pi a memory of your project:
- what was decided, and why;
- which assumptions hold;
- what was verified, with numbers;
- which errors you have already solved.

It keeps this memory as linked Markdown files in your repository. It puts the relevant part in front of the model on every call. It never lets a language model write that memory without your review.

It started as memory for simulation engineering (Abaqus, CAD, meshing, solver errors). The core is now domain-neutral, and the vocabulary comes from domain packs. It ships packs for `engineering`, `software` and `research`.

```
<project_memory>
Constants: units N, mm, s, tonne, MPa | solver Abaqus 2024
- D-0012 ●●● Use C3D10M for bracket fillets — Mesh the fillet region with C3D10M modified tets.
  ↳ verified_by V-0004 ●●● Mesh convergence at bracket fillet — peak von Mises: 412.3 MPa (criterion < 2%)
  ↳ ←fixed_by L-0007 ●●○ Contact chatter at bolt head stalls Step-2 — fix: contact stabilization, factor 1e-4
Cite memory IDs you rely on. Use memory_get <ID> for details. If your plan contradicts an entry, say so before acting.
</project_memory>
```

## Why

Most agent memory is a pile of auto-extracted facts in a hosted database. FieldBook makes different choices:

- **Reviewed, not scraped.** A background observer proposes entries. Each proposal is backed by verbatim quotes and checked deterministically: the quotes must exist, every number must be quoted, and the user must have confirmed it. Nothing becomes memory until you accept it.
- **Plain files in git.** Entries are Markdown with typed links. You can diff them, review them in merge requests, and open them as an [Obsidian](https://obsidian.md) vault. Indexes are derived and can be rebuilt.
- **Local models only.** Every LLM feature talks to OpenAI-compatible endpoints you configure, such as llama.cpp, vLLM or Ollama. The tool works without any model, with fewer features. There is no telemetry.
- **Built for evidence.** Entries link to the files they rest on. When a file's hash changes, the entry is flagged. Verifications carry quantities with units, and solver errors map to recorded lessons.
- **Runs on Windows without admin rights.** It is pure Python ≥ 3.11 with two dependencies (`mcp`, `openai`) and opens no network ports.

## Features

- **Knowledge graph:**
  - Entry kinds: decisions, practices, assumptions, verifications and lessons.
  - Entities: parts, model files, services, papers…
  - Typed links: `applies_to`, `verified_by`, `fixed_by`, `contradicts`, `supersedes`, …
- **Context injection:** a token-budgeted `<project_memory>` pack for every prompt. Retrieval combines:
  - a query planner (named entities, paths, dates, intent);
  - BM25 with optional local embeddings, expanded over the graph;
  - optional splitting of multi-part questions into separate searches;
  - ranking by confidence, recency and observed usage;
  - an optional reranker.
- **Background observer:** per-session journals, proposals backed by quotes, and short dated facts (on by default; `fieldbook facts off` to stop).
- **Time:** validity intervals, `as_of` queries, history questions, entity timelines, revision pinning.
- **`memory_ask`:** answers built only from reviewed entries. Every sentence cites `[IDs]`, and unsupported sentences are removed.
- **Entity pages and weekly consolidation:** reviewed summaries, plus merge, conflict, promotion and deprecation proposals.
- **Trust:**
  - classification levels;
  - a pre-commit guard that blocks restricted memory from being committed;
  - `forget` with tombstones, retention, and provenance for every entry.
- **Team vaults:** shared git repositories of memory. Promotion goes through a branch and a merge request.
- **Ops:** `doctor`, `migrate`, `backup`, `report`, `graph-health`, a local `savings` report, and retrieval, scale, project-knowledge and LongMemEval/LoCoMo benchmarks.
- **Runs on your own model:** any OpenAI-compatible endpoint, including a local server on an air-gapped machine. No provider, model or key is built in ([OpenCode setup](opencode/local/README.md)).
- **AGENTS.md sync** from accepted entries, and **import** of CLAUDE.md, AGENTS.md, Cursor rules and Claude Code memory as proposals to review.

## Quick start

Requires Python ≥ 3.11 and git.

```bash
git clone <this repository> FieldBook-Memory
cd FieldBook-Memory
python -m pip install --user .          # or: uv tool install .

# set up your project
cd /path/to/your/project
fieldbook init                          # writes .agent-memory/project.toml (commented)
fieldbook doctor                        # checks configuration, models, hooks and latency
```

The memory starts empty. It fills as you work: the agent records decisions and lessons through the `memory_*` tools, and the observer proposes entries for you to review.

If the `fieldbook` script is not on your `PATH`, run `python -m fieldbook_memory` instead.

### Connect an agent

| Agent | How |
|---|---|
| **OpenCode** (v2) | MCP server + plugin + slash commands. See [docs/opencode.md](docs/opencode.md) |
| **pi** | `adapters/pi/fieldbook.ts` → `~/.pi/agent/extensions/`. See [adapters/README.md](adapters/README.md) |
| **Any MCP client** | Run `python -m fieldbook_memory` as a stdio MCP server; `memory_context` returns the pack |
| **Anything else** | The JSON-lines daemon protocol, or the CLI. See [adapters/generic/README.md](adapters/generic/README.md) |

### Optional: models

Every model is optional. Configure only the ones you want, in `project.toml` (`[models.<task>]`) or through environment variables:

| Task | Used for | Without it |
|---|---|---|
| `observer` | journals, proposals from sessions and documents | deterministic journals; no automatic proposals |
| `verify` | judging whether quotes support a claim | checks stay deterministic |
| `draft` | AGENTS.md overview, entity pages, `memory_ask` answers | deterministic pages; extractive answers |
| `embed` | semantic search: an API endpoint, or the local model (`pip install ".[onnx]"`, then `fieldbook models pull embed`; no API key) | BM25 only |
| `rerank`, `plan` | reranking and query planning (off by default) | rule-based |

Point the observer at its own server or port, so it never competes with your main agent.

## How it works

```
your agent (OpenCode / pi / MCP client)
 ├─ MCP server   python -m fieldbook_memory            ← tools: search, record, link, ask, review…
 └─ plugin/extension
        └─ python -m fieldbook_memory daemon            (JSON lines over stdio, no ports)
              ├─ context         → pack added to each user message sent to the model
              ├─ match_error     → lessons after a failed tool call
              ├─ usage_*         → which injected entries the agent actually used
              └─ observe_append  → .inbox/ → observer (journal → extract → checks → judge → dedupe → proposals/)

.agent-memory/            ← commit this; Markdown + JSON front matter
  decisions/ practices/ assumptions/ verifications/ lessons/ entities/ journal/ proposals/
```

## Documentation

| | |
|---|---|
| [docs/vault.md](docs/vault.md) | Vault layout, entry kinds, front matter, `project.toml`, Obsidian |
| [docs/retrieval.md](docs/retrieval.md) | Planner, seeds, graph expansion, ranking, reranker, pack format |
| [docs/longmem-plan.md](docs/longmem-plan.md) | Plan for LongMemEval and LoCoMo benchmarks |
| [docs/observer.md](docs/observer.md) | Capture, the pipeline, checks, review, metrics, models, evaluation |
| [docs/features.md](docs/features.md) | Evidence, solver lessons, export, packs, time, confidence, entity pages, consolidation, ask, trust, team vaults |
| [docs/opencode.md](docs/opencode.md) | OpenCode setup, plugin behaviour, slash commands |
| [docs/reference.md](docs/reference.md) | MCP tools, CLI, environment variables |
| [adapters/](adapters/README.md) | OpenCode, pi and generic adapters; the daemon protocol |
| [bench/](bench/retrieval/RESULTS.md) | Retrieval benchmark results and the task-benchmark template |
| [CHANGELOG.md](CHANGELOG.md) | Release notes |

## Status

FieldBook is at **v0.5, beta**. The vault format is versioned (`schema: 4`). `fieldbook migrate` upgrades older vaults with a dry-run diff and a backup first, and newer schemas are never overwritten. The Python core has an automated test suite, run by CI on Linux, Windows and macOS. The OpenCode plugin has been driven through OpenCode 2.6 against a local OpenAI-compatible endpoint. Please report anything that breaks in a real session.

Benchmarks (details in [bench/](bench/)):

| Benchmark | Result |
|---|---|
| Project knowledge, test split ([bench/knowledge](bench/knowledge/RESULTS.md)) | recall 0.71 with BM25, 0.79 with local embeddings; packs of about 240–310 tokens, against about 5,000 for the whole vault |
| LongMemEval-S, 120 questions ([bench/longmem](bench/longmem/RESULTS.md)) | evidence sessions in the pack: 0.81, or 0.87 with question splitting, using about 0.4 % of the history's tokens |
| LoCoMo, all 1,986 questions | 0.76 |

Weak spots: questions that should get no answer (FieldBook rarely returns an empty pack), and counting across many sessions.

Run `fieldbook bench knowledge` on your own setup before trusting these numbers.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). Please report security issues privately, as described in [SECURITY.md](SECURITY.md).

## License

Copyright 2026 flyhigher48.

Licensed under the [Apache License, Version 2.0](LICENSE). You may not use this project except in compliance with the License. Unless required by applicable law or agreed to in writing, software distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.

Abaqus, SolidWorks, OpenCode, Obsidian and other product names are trademarks of their respective owners. This project is not affiliated with or endorsed by them.
