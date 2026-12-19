# How retrieval works

```
plan   = entities named in the query (token trie over names, aliases, ids; longest match),
         ids, file paths, time (as of / previously / before rev C), intent
         (why | how | error | status | history), off-topic requests (a haiku, a joke)
         [retrieval] llm_planner = true lets the `plan` model refine intent within 300 ms
seeds  = BM25 (+ embeddings, RRF) top 20 ([retrieval] max_seeds)
       + named entities (score 1.0, or 0.6 when search also found entries) and named ids
       + entries whose evidence path matches files in the tool input or the query
expand = BFS depth ≤ 2 over valid entries, both directions
score  = seed · w(rel) · 0.6^depth
         w: fixed_by/verified_by/caused_by .9, applies_to .8, depends_on .7,
            derived_from/related .5, contradicts 1.0
rank   = score · entity focus · intent · confidence · recency · usage
         entity focus 0.4 for entries not within 2 hops of an entity the query names;
         intent 0.5 for kinds the intent does not ask for (why → decisions/assumptions,
         error → lessons, status → verifications, how → practices/lessons);
         confidence 0.75…1.25; recency 0.85…1.0; usage 0.5…1.5
rerank = optional: none | llm | onnx | http ([retrieval] reranker)
pack   = constants, warnings, entity pages, then entries by rank until budget_tokens;
         entries below 45 % of the best entry's rank are left out
```

- **Relevance floor:** if nothing clears it, the pack holds only the constants line. The floor needs BM25 ≥ 1.5, or cosine ≥ the model's floor (0.35 for API models, 0.60 for the local model; `[injection] cosine_floor` overrides), or one entry containing ≥ 60 % of the distinct query terms.
- **Embeddings:** `[models.embed] provider = "auto"` (default) uses an API embedding endpoint if one is configured, else the local model if it is installed, else keyword search only. The local model is Snowflake's arctic-embed-s (Apache 2.0, 384 dimensions, ~130 MB, CPU via ONNX Runtime): `pip install ".[onnx]"` then `fieldbook models pull embed`, which downloads it once to `~/.cache/fieldbook/models/` (Windows: `%LOCALAPPDATA%\FieldBook\models`), checks its SHA-256 and embeds the vault. Nothing is downloaded otherwise. Vectors are cached in `.agent-memory/.cache/index.sqlite`, keyed by model and content hash; delete it any time. When many notes lack vectors (a new model, a big import), they are embedded in the background and search stays keyword-only until it finishes. On the knowledge benchmark the local model raised recall from 0.66 to 0.80 on the dev split (0.71 → 0.75 on test), mostly on questions worded differently from the note, at about 10 ms per pack.
- **Time:** superseded entries are replaced by their newest successor, and entries past `valid_until` are left out. *History* questions ("what did we use previously", "as of 2026-03", "before rev C") search superseded entries too and walk `supersedes` edges.
- **Proposed** entries and links are never injected.
- **Agent profiles:** OpenCode passes the agent name (`plan`, `build`, …). `[agent_profiles]` (or a pack's defaults) sets the kinds, `budget` and `max_level` for each agent.
- **Usage feedback:** the plugin reports which IDs were injected and which the agent then cited or opened (`memory_get`). Entries that are injected but never used sink; entries that are used rise.
- **Graph ranking (opt-in):** `[retrieval] graph = "both"` adds personalized PageRank from the search hits, so a note linked to several hits can rise above one linked to a single hit. `"ppr"` uses the PageRank score alone. The default, `"bfs"`, keeps the best single path. On the knowledge benchmark (v0.5) `both` gained about 0.02 recall on the dev split but nothing on the test split, so it stays off by default; try it on your own vault with `fieldbook bench knowledge --arms bm25,bm25+ppr`.
- **Reranker:** the `llm` reranker runs only when there are more than 12 candidates and the scores are flat (top1/top5 < 1.3). It times out after 1.5 s, drops invented IDs and caches results. On any failure the fused order stands.


### Embeddings through an API (OpenAI or compatible)

Any server with an OpenAI-style `/v1/embeddings` endpoint works: OpenAI itself, or a local one such as llama.cpp, vLLM, Ollama or text-embeddings-inference. Set it in `.agent-memory/project.toml`:

```toml
[models.embed]
provider = "api"                         # use the API, not the local model
base_url = "https://api.openai.com/v1"   # or your own server, including /v1
model = "text-embedding-3-small"         # the name the server expects
api_key = "env:OPENAI_API_KEY"           # read from the environment, never stored here
```

- **Set `base_url` explicitly.** Without it, embeddings go to `MEMORY_LLM_BASE_URL`, which is often your local chat server.
- **Environment instead of `project.toml`:** `MEMORY_EMBED_MODEL`, `MEMORY_EMBED_BASE_URL` and `MEMORY_EMBED_API_KEY` override the file.
- **Check it:** `fieldbook doctor` shows `embeddings  api` and the model and address in use.
- **Switching models is safe.** Vectors are cached per model, so a new model re-embeds the entries once, in the background for large vaults, with keyword search in the meantime.
- **What is sent:** the title and text of each entry, and each search query. A hosted service sees your project memory. Secrets are redacted before entries are written, but use a local model or `provider = "local"` if the content must stay on the machine.
- **Cost:** each entry is embedded once (again only when it changes or you switch models), and each query is one short call. Check your provider's current price per token.

```
<project_memory>
Constants: units N, mm, s, tonne, MPa | solver Abaqus 2024
Warnings:
- ⚠ A-0007 contradicts A-0003 — resolve before relying on either
Entity pages:
- part-bracket-rev-c: Fillets meshed with C3D10M [D-0012]; converged at 0.5 mm, 1.5 % change [V-0004]; …
- D-0012 ●●● Use C3D10M for bracket fillets — Mesh the fillet region with C3D10M modified tets.
  ↳ verified_by V-0004 ●●● Mesh convergence at bracket fillet — peak von Mises @ fillet: 412.3 MPa (criterion delta < 2%)
  ↳ applies_to part-bracket-rev-c (part) Bracket Rev C — material=Al 7075-T6
  ↳ ←fixed_by L-0007 ●●○ Contact chatter at bolt head stalls Step-2 — fix: Add *CONTACT STABILIZATION with factor 1e-4…
Cite memory IDs you rely on. Use memory_get <ID> for details. If your plan contradicts an entry, say so before acting.
</project_memory>
```

The dots (●○○ / ●●○ / ●●●) show confidence. `[superseded 2026-05-02 → D-0013]` and `[valid until …]` show validity. `←rel` means the arrow points the other way.

Try it from a shell: `python -m fieldbook_memory context "refine the fillet mesh"`.

## Why is this here?

Every pack can explain itself. `--explain` lists, for each entry, how it got in: a direct search hit, or the chain of links from a hit, plus the ranking factors that moved it (confidence, recency, usage, intent, entity focus). It also lists the candidates that were left out.

```
$ fieldbook context "refine the fillet mesh" --explain
Why these entries:
- D-0001: direct (search) · rank 1.12 (confidence ×1.12)
- part-bracket-rev-c: D-0001 (search) —applies_to→ part-bracket-rev-c · rank 0.48

Candidates left out (`fieldbook why ID QUERY` for the reason):
  L-0001   rank 0.23  via D-0001 (search) —applies_to→ model_file-bracket-static-inp ←applies_to— L-0001
```

`fieldbook why ID "query"` answers for a single entry, including why it is *not* in the pack: below the relevance cutoff (with the numbers), its parent was left out, the budget ran out, superseded (and by what), filtered by the agent profile, or never found by search. Agents get the same through `memory_context(..., explain=true)` and the `memory_why` tool. Explanations are never added to the injected pack itself, so they cost no tokens.

## Question splitting (opt-in)

`[retrieval] decompose = true` lets the `plan` model split a question into up to 3 short searches, one for each fact it needs. Typical cases are "how many days between X and Y" or "how many dinner parties this month".
- **Merging:** the original question and each sub-query are searched separately. Their selections are merged after each is scaled to its own best hit, so every part keeps its top entries.
- **Cost:** one model call per prompt.
- **Failure:** if the model is missing, slow or fails, the question is searched as one query.
- **Measured on LongMemEval-S:** session recall rose from 0.81 to 0.87, and multi-session recall from 0.53 to 0.73 ([bench/longmem](../bench/longmem/RESULTS.md)).
