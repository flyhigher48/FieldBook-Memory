# Chat-memory benchmarks: LongMemEval and LoCoMo

The plan and its caveats are in [docs/longmem-plan.md](../../docs/longmem-plan.md). In short:
- these benchmarks test recall from long personal chats, not project knowledge;
- the headline numbers are deterministic retrieval scores;
- answer accuracy is reported second, always with the answering and judging models named.

## Data

```bash
fieldbook bench longmem fetch                     # all three files, about 295 MB
fieldbook bench longmem fetch --dataset locomo    # one file
```

The files go to `~/.cache/fieldbook/bench/`, or to `FIELDBOOK_BENCH_DIR` if set. Each file is checked against a pinned SHA-256. None of it is ever committed here.

| Dataset | Source | License |
|---|---|---|
| `longmemeval-s` | `xiaowu0162/longmemeval-cleaned` (Hugging Face): 500 questions, about 48 sessions each | MIT |
| `longmemeval-oracle` | same; only the evidence sessions | MIT |
| `locomo` | `snap-research/locomo`, `data/locomo10.json`: 10 conversations, 1,986 questions | CC BY-NC 4.0: non-commercial only, do not redistribute |

## Retrieval (no LLM, free, deterministic)

```bash
fieldbook bench longmem run --dataset locomo --sample 0 --arms bm25,local
fieldbook bench longmem run --dataset longmemeval-s --sample 120 --arms bm25,local --mode turns
fieldbook bench longmem run --dataset longmemeval-s --sample 120 --mode journal
```

- **`--mode turns`:** one note per user+assistant exchange (LongMemEval) or per turn (LoCoMo).
- **`--mode journal`:** one session journal per session, as the observer writes without an LLM.
- **`--links session|entities|both`:** links each note to the next one in its session, and/or recurring names to `topic` entities. This gives graph ranking (`ppr`, `bm25+ppr`) something to work with.
- **`bm25+dec`, `local+dec` arms:** questions are split by `--plan-model`, which defaults to `--model`. Free models run one call at a time; paid models run 8 in parallel.
- **Vaults:** cached under the bench directory, one per LongMemEval question and one per LoCoMo conversation.
- **The clock:** each question is asked with "today" set to its date.

Metrics:

| Metric | What it measures |
|---|---|
| session recall (all / any) | all, or at least one, of the evidence sessions are in the pack |
| any@5, all@5, NDCG@10 | the same, over the first sessions in pack order (LongMemEval's metrics) |
| turn recall | share of the evidence turns covered by the pack |
| abstain empty | unanswerable questions (LongMemEval `_abs`, LoCoMo adversarial) that get an empty pack |
| pack tokens / history tokens | what the agent sees, against pasting the whole history |

## Question answering and facts (need a model)

These modes call a chat model through any OpenAI-compatible endpoint: your local server, or a hosted one. No endpoint or model is built in.

| Setting | Flag | Environment | Fallback |
|---|---|---|---|
| endpoint (including `/v1`) | `--base-url` | `FIELDBOOK_BENCH_BASE_URL` | `MEMORY_LLM_BASE_URL` |
| model | `--model` (`--judge-model`, `--plan-model`) | `FIELDBOOK_BENCH_MODEL` | `MEMORY_LLM_MODEL` |
| key (optional) | — | `FIELDBOOK_BENCH_API_KEY` | `MEMORY_LLM_API_KEY` |
| extra request fields (JSON) | — | `FIELDBOOK_BENCH_EXTRA_BODY` | — |

If FieldBook's observer already points at your server, no extra setup is needed. For reasoning models, give them room or lower their effort through `FIELDBOOK_BENCH_EXTRA_BODY`, if the server supports it. Otherwise replies can come back empty.

```bash
# answers and judging, 40 questions: about 240 calls
fieldbook bench longmem run --dataset longmemeval-s --sample 40 --qa --qa-arms no-memory,bm25,bm25+dec --max-calls 300
# observer fact extraction over every LoCoMo session, then retrieval over the facts: one call per session (272)
fieldbook bench longmem run --dataset locomo --mode facts --sample 0
```

**Cost before you run.** Each call sends a whole conversation session or a set of notes, usually 2,000–5,000 tokens. A reasoning model can add as much again in output. Fact mode on all of LoCoMo is about 272 calls, roughly 1–2M tokens. Start with `--sample` and a low `--max-calls`. Every reply is cached, so a re-run costs nothing.

How answers are graded:
- **Retrieval arms:** the answer model gets the selected notes in full, capped by `--qa-tokens`. `no-memory` gets nothing; `full-history` gets everything.
- **Judging:** a yes/no judge uses the official LongMemEval prompts (MIT, from `src/evaluation/evaluate_qa.py`). LoCoMo also reports token F1.
- **Comparability:** the judge is whatever model you choose, so scores compare with published ones only if you use the same judge.
- **Throughput:** `--workers` sets parallel calls (default 4). Use `--workers 1 --min-interval 3.5` for rate-limited endpoints.

### What is sent

- **Content:** only dataset text and fixed prompts.
- **Client:** `urllib` with `Content-Type`, `User-Agent: fieldbook-bench` and, only when a key is set, `Authorization`.
- **Privacy check:** every request body is checked against your user name, host name, home directory and git `user.name`/`user.email`. A match blocks the call and counts it as "blocked". Add more strings with `FIELDBOOK_PRIVACY_DENY=a,b`.
- **What is kept, and where:**
  - **This folder:** only aggregates (`RESULTS.md`, `history.jsonl`).
  - **`~/.cache/fieldbook/bench/runs/`:** per-question rows with model answers.

### Keeping a key out of your history (Linux, bash)

If your endpoint needs a key, type it at a hidden prompt so it never lands in your shell history or in the repository:

```bash
mkdir -p ~/.config/FieldBook
( umask 077; read -rsp "API key: " k; echo; printf 'export FIELDBOOK_BENCH_API_KEY=%q\n' "$k" > ~/.config/fieldbook/bench.env )
. ~/.config/fieldbook/bench.env
```
