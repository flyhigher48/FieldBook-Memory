# Changelog

All notable changes to this project are documented here. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [semantic versioning](https://semver.org/) (0.x: minor versions may break things).

## [Unreleased]

### Changed
- Renamed to FieldBook-Memory: package `fieldbook-memory`, module `fieldbook_memory`, command `fieldbook`, environment variables `FIELDBOOK_*`, caches under `~/.cache/fieldbook`. The vault folder `.agent-memory/`, the `memory_*` tools and the `MEMORY_LLM_*` variables are unchanged.
- Docs: how to use OpenAI or any OpenAI-compatible `/v1/embeddings` server for embeddings (docs/retrieval.md).
- The sample vault is now a test fixture (`tests/fixtures/sample-project`); a new project's memory starts empty.

### Fixed
- OpenCode and pi: project memory no longer changes the system prompt. It is added to the user message in the outgoing request only, and earlier messages are re-sent unchanged, also after a restart. Before, each new prompt invalidated the provider's prompt cache and changed session ids derived from a hash of the conversation. OpenCode's tool notes now go to the tool result they belong to.
- `!nomem` now means "no new memory for this turn"; memory attached to earlier messages stays.

## [0.5.0] - 2026-12-19

### Added
- Fact extraction (on by default when an observer model is configured). The observer saves short dated `fact` entries, each with a verbatim quote. A newer fact about the same subject supersedes the older one. Facts never reach AGENTS.md, exports or team vaults. Switch with `fieldbook facts on|off`, `/facts`, `memory_facts`, `[observer] facts` or `FIELDBOOK_FACTS`.
- `opencode/local`: `setup.sh` adds FieldBook to your project and `run.sh` starts OpenCode against any OpenAI-compatible endpoint, local or hosted, with telemetry, sharing, updates and Claude Code file loading turned off.
- Apache 2.0 license, contributor and security guides, and a CI workflow for GitHub Actions (Linux, Windows and macOS).
- Documentation split into `docs/`.
- Scale benchmark (`bench scale`): cold start, pack latency and cache size at 1k, 5k and 20k notes.
- Secret redaction on every write, `scan-secrets [--fix]`, a `doctor` check, and secret blocking in `guard`.
- Explanations: `context --explain`, `why ID QUERY` and MCP `memory_why` show why each entry is in a pack.
- Knowledge benchmark (`bench knowledge`): three synthetic projects, 109 answerable and 114 abstain questions, with arms, baselines and a dev/test split.
- Optional personalized PageRank ranking (`[retrieval] graph = bfs|ppr|both`). The default stays `bfs`, because it gave no gain on the test split.
- Local embeddings with Snowflake arctic-embed-s (Apache-2.0, ONNX, downloaded with a pinned hash by `models pull embed`), and a SQLite vector cache in `.cache/index.sqlite`. Large vaults are embedded in the background.
- `import claude-memory|claude-md|agents-md|cursor-rules`: turns existing memory files into proposals to review.
- `graph-health`: orphans, hubs without pages, dangling links, unverified and failed entries. Consolidation now proposes links for orphans.
- `savings` and MCP `memory_savings`: tokens served in packs compared with the whole vault.
- `bench longmem fetch|run`: LongMemEval and LoCoMo retrieval benchmarks (deterministic), plus optional question answering through any OpenAI-compatible endpoint. The QA client sends only dataset text, with three headers, and a privacy check blocks any request containing the local user name, host name, home directory or git identity ([plan](docs/longmem-plan.md), [usage](bench/longmem/README.md)).

### Changed
- No provider, endpoint, model or key is built in anywhere. The benchmark's QA client takes `--base-url`/`--model` or `FIELDBOOK_BENCH_*` and falls back to the observer's `MEMORY_LLM_*`.
- Question splitting waits at most `[retrieval] decompose_timeout_s` (3 s) in live use, then searches the question as one query.
- Retrieval keeps up to 20 search hits (was 6). This is configurable as `[retrieval] max_seeds`, and `rel_cutoff` is configurable too. On LongMemEval-S, session recall rises from 0.72 to 0.81 and on LoCoMo from 0.68 to 0.76. Project-knowledge test recall with local embeddings rises from 0.75 to 0.79, and precision falls slightly.
- Opt-in question splitting (`[retrieval] decompose = true`): the `plan` model splits a multi-part question into up to 3 searches, and the results are merged. On LongMemEval-S, session recall rises from 0.81 to 0.87, and multi-session recall from 0.53 to 0.73. It costs one model call per prompt.
- Questions that ask *why* or about *history* get decisions and assumptions even under an agent profile that hides them (OpenCode's `build`).
- Local embeddings come before the API when no embedding API is configured (`[models.embed] provider = auto|local|api|none`).
- Model names in the examples are now western models (Llama, mixedbread).

## [0.4.0] - 2026-12-08

### Added
- Retrieval v2: a query planner (entities, paths, dates, intent), entity focus, relevance cutoffs, an optional reranker, and a pack format with warnings and entity pages.
- Ranking by confidence and observed usage.
- `memory_ask`: answers built only from reviewed entries, with a citation on every sentence.
- Time: `as_of` search, `memory_timeline`, history questions.
- Entity pages, weekly consolidation (merge, conflict, promotion and deprecation proposals) and `unmerge`.
- Trust: classification levels, a pre-commit `guard`, `forget` with tombstones, retention, provenance.
- Team vaults: shared git vaults, `memory_promote`, `vaults`, `resolve`.
- Ops: `doctor`, `migrate` (vault schema 4), `rebuild`, `backup`, `report`, `bench`.
- An adapter for the pi coding agent, and a generic daemon adapter guide.
- OpenCode commands `/ask-memory` and `/promote`.
- Optional `onnx` extra for local embeddings.

### Changed
- The daemon protocol is now version 2 and carries the agent name.
- The daemon's maintenance runs consolidation, retention and vault sync.

## [0.3.0] - 2026-12-08

### Added
- A background observer: per-session journals, preprocessing, extraction, deduplication, a judge, ranking and an inbox of proposals backed by quotes.
- Safety checks that reject injected instructions and unsupported numbers.
- Per-task model configuration (`models.py`).
- An observer evaluation harness and metrics.
- OpenCode command `/observer`.

## [0.2.0] - 2026-12-07

### Added
- Initial release: a Markdown vault of entries and entities, typed links, a knowledge graph and BM25 search.
- The MCP server, the context-injection daemon and the OpenCode v2 plugin, with Windows support.
- Evidence records, lessons from failures, a repository scan, export, and AGENTS.md sync.
- OpenCode commands `/remember`, `/lesson`, `/review-memory`, `/stale` and `/sync-agents`.
