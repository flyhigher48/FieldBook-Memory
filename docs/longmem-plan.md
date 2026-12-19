# Plan: benchmarking FieldBook on LongMemEval and LoCoMo

Status: **L0–L3 built** (`fieldbook bench longmem`; usage and results in [bench/longmem](../bench/longmem/README.md)). L4–L6 are still a plan. This document says what we measure, how, and what the results can and cannot claim.

## Why bother, and what not to claim

FieldBook is a memory for coding agents. It keeps reviewed project knowledge (decisions, constraints, lessons, entities) in a Markdown vault and hands the agent a small, relevant pack. The two public benchmarks test something else: **recalling facts from long personal chats** between a user and an assistant, or between two people.

So:

- These benchmarks measure only the bottom layer of FieldBook: storage, search and packing over a large, noisy history. They do not measure the review loop, trust levels, conflict warnings or team vaults, which is where FieldBook differs from chat-memory systems.
- A low score would show that our retrieval misses facts phrased as chat. That is still worth knowing, because agent sessions are also chat.
- A high score would not show that FieldBook is a good coding memory. [bench/knowledge](../bench/knowledge/README.md) stays the main benchmark.
- We report **retrieval** numbers (did the pack contain the evidence?) as the headline. End-to-end QA accuracy also depends on the answering model, so it comes second, and we always name the model and the judge.

## The two datasets

### LongMemEval

Paper: Wu et al., *LongMemEval: Benchmarking Chat Assistants on Long-Term Interactive Memory*, ICLR 2025 ([arXiv 2410.10813](https://arxiv.org/abs/2410.10813v2)). Code: [github.com/xiaowu0162/LongMemEval](https://github.com/xiaowu0162/LongMemEval). Data: Hugging Face `xiaowu0162/longmemeval-cleaned`.

- **Questions:** 500 instances. Each tests one of five abilities: information extraction, multi-session reasoning, temporal reasoning, knowledge updates and abstention.
- **`question_type` values:** `single-session-user`, `single-session-assistant`, `single-session-preference`, `multi-session`, `temporal-reasoning` and `knowledge-update`.
- **Abstention:** an abstention question has a `question_id` ending in `_abs`. There are 30 of them, and the official retrieval metrics skip them.
- **Variants:**

  | Variant | History per question |
  |---|---|
  | `longmemeval_oracle.json` | only the evidence sessions |
  | `longmemeval_s_cleaned.json` | about 40 sessions, about 115k tokens |
  | `longmemeval_m_cleaned.json` | about 500 sessions |

- **Fields:** `question`, `answer`, `question_date`, `haystack_sessions` (lists of `{role, content}` turns), `haystack_session_ids`, `haystack_dates` and `answer_session_ids`. Evidence turns are flagged `has_answer: true`, which allows turn-level recall.
- **Official QA evaluation:** `src/evaluation/evaluate_qa.py` scores a JSONL file of `{question_id, hypothesis}` lines with an LLM judge (GPT-4o in the README). `print_qa_metrics.py` aggregates the results, and `print_retrieval_metrics.py` gives retrieval metrics.
- **License:** MIT, for both the dataset card of `xiaowu0162/longmemeval-cleaned` and the GitHub repository. We still download it at run time and never commit it.

### LoCoMo

Paper: Maharana et al., *Evaluating Very Long-Term Conversational Memory of LLM Agents*, ACL 2024. Code and data: [github.com/snap-research/locomo](https://github.com/snap-research/locomo), file `data/locomo10.json`.

- **Conversations:** 10 long conversations between two speakers, each with up to about 35 sessions and roughly 300 turns. Each session has a date (`session_N_date_time`).
- **Turns:** each turn has `speaker`, `dia_id` (for example `D1:3`) and `text`. Image turns carry only a caption.
- **QA:** about 2,000 items in total (1,986 is the commonly cited figure). Each item has `question`, `answer`, `category` and `evidence`, a list of `dia_id`s.
- **Categories:** the README gives no names for the numeric categories. Other work groups them as single-hop, multi-hop, temporal, open-domain and adversarial (unanswerable), but the mapping from number to name varies between papers. **We derive it from the data and the paper, and print it in our results.**
- **Generated fields:** observations, session summaries and event summaries. We do not use them, because they would hand the system pre-digested memory.
- **License:** CC BY-NC 4.0 (`LICENSE.txt`: "Attribution-NonCommercial 4.0 International"). Non-commercial use only. **We never ship or commit the data**; the harness downloads it into a gitignored cache.
- **Known issue:** third-party audits report errors in a share of the answer key, and a lenient LLM judge. This is another reason to lead with evidence recall, which does not depend on the judge.

## How chat history becomes FieldBook

FieldBook never stores raw chat. Its entries are reviewed notes. There are three ways to load a conversation, and we run all three because they answer different questions.

| Mode | What goes into the vault | What it tests | Needs an LLM to build? |
|---|---|---|---|
| **A. Turn notes** | One entry per user/assistant turn pair (LongMemEval) or per turn (LoCoMo), stored as a plain note dated to its session. A side file maps each entry to its session and turn ids. | Pure retrieval: BM25, local embeddings and graph ranking over the raw history. | No |
| **B. Session journals** | One journal entry per session, built with the deterministic path of `observer/journal.py` (no LLM). | Whether coarser, dated units help temporal and multi-session questions. | No |
| **C. Observer** | The sessions are fed through the real observer pipeline: preprocess → extract → dedupe → judge → proposals. Every proposal is auto-accepted, and accepted entries are linked back to the turns they quote. | The full write path: what survives extraction, and what the review loop would keep. | Yes |

**Mode C is the honest end-to-end test**, but extraction costs about one model call per batch. On LongMemEval-S that is roughly 500 questions × 40 sessions, so we run it on a stratified sample first (see milestones).

**Scoping.** In LongMemEval every question has its own history, so each question gets its own throw-away vault, built and cached once by a hash of the history. In LoCoMo the 10 conversations give 10 vaults.

**Time.** We set the planner's "today" to `question_date` (LongMemEval) or to the last session date (LoCoMo), so that history and as-of questions resolve correctly.

## What we measure

### 1. Retrieval: the headline, no judge

We call `context_pack(question)` with a fixed budget. We report 1,000 and 2,000 tokens, plus a top-k list for comparison with published retrievers.

- **Evidence recall@pack:** the share of evidence sessions (LongMemEval `answer_session_ids`) or evidence turns (`has_answer`, LoCoMo `evidence`) that appear in the pack. In mode C, an entry counts when its provenance quote comes from an evidence turn.
- **Recall@5 / @10 and NDCG@10** on the ranked list. These match the metrics in LongMemEval's own retrieval scripts, so the numbers are comparable.
- **Tokens in the pack, compared with the full history.** This is the same token-saving measure as `fieldbook savings` and `bench knowledge`.
- **Abstention:** for `_abs` and adversarial questions, the share where the pack is empty or carries no matching evidence. Our own benchmark shows this is weak today (about 0.4), so we expect it to be low here too.
- **Breakdown** by question type or category, and by history length.

### 2. QA: second, always with the models named

An answering model gets the pack and the question. We compare three settings:

- **No memory:** the question only.
- **Full history in context:** for LongMemEval-S and LoCoMo only. This is the upper baseline the papers use.
- **FieldBook pack:** one entry per arm (below).

`memory_ask` (an answer that cites its sources) is a fourth variant: it shows whether forcing citations costs accuracy.

**Judging.** For LongMemEval we use the official `evaluate_qa.py` prompts, so the numbers line up with published results. For LoCoMo we report F1 against the gold answer, as in the paper, alongside an LLM-judge score using a published judge prompt.

- **Judge choice:** we run the judge both as the official model (GPT-4o) and as a Claude model. We publish both and agreement between them, so no result depends on a single judge.
- **Reproducibility:** we pin model ids and temperature 0, cache every call, and store raw answers in the run directory.

### Arms

These match `bench knowledge`, so the numbers can be compared:

| Arm | Setup |
|---|---|
| `bm25` | the default |
| `local` | Snowflake arctic-embed-s hybrid |
| `local+ppr` | local hybrid plus personalized PageRank |
| `local+rerank` | local hybrid plus the optional reranker |
| `oracle-pack` | only the evidence sessions, packed by us; this measures the answering model's ceiling |

## Harness

- **Location:** `bench/longmem/`, with `README.md`, an ingest module per dataset, and a runner. Code goes in `fieldbook_memory/bench_longmem.py`, following `bench_knowledge.py`.
- **CLI:** `fieldbook bench longmem --dataset longmemeval-s|longmemeval-m|locomo --mode turns|journal|observer --arms … --sample N --qa --judge MODEL --save`.
- **Data:** `fieldbook bench longmem fetch` downloads into `~/.cache/fieldbook/bench/` (overridable). It checks a pinned SHA-256 per file, prints the license, and writes nothing into the repo. Vaults are built under the same cache, never in `bench/`.
- **Results:** `bench/longmem/RESULTS.md` and `history.jsonl`. These hold only aggregate numbers and question ids, never question or answer text. This keeps us inside CC BY-NC for LoCoMo, and it is our working rule for LongMemEval until its license is confirmed.
- **Tests:** a tiny hand-made fixture with the same shape (two sessions, three questions) covers ingest, scoring and abstention. Tests and CI never download.
- **Cost guard:** `--qa` and `--mode observer` print an estimated number of model calls and tokens, and need `--yes` above a threshold.

## Milestones

| # | Step | Output | Effort |
|---|---|---|---|
| L0 | Fetch + loaders for both datasets, pinned hashes, fixture tests | `bench longmem fetch`, loaders | 0.5 day |
| L1 | Mode A (turn notes) + retrieval metrics, all arms, LongMemEval-S and LoCoMo | first retrieval table | 1 day |
| L2 | Mode B (journals) + per-type breakdown, compare with A | table + short write-up | 0.5 day |
| L3 | QA layer: answerer, official LongMemEval judge, LoCoMo F1 + judge, baselines | QA table on a 100-question stratified sample | 1–1.5 days |
| L4 | Mode C (observer) on the same sample | how much evidence survives extraction | 1 day + model cost |
| L5 | Full runs (500 LongMemEval-S questions, all of LoCoMo); LongMemEval-M retrieval only | final RESULTS.md, README Status line | 0.5 day + cost |
| L6 | Fix what the results show (likely: abstention, temporal phrasing, multi-session joins) and re-run | before/after | open |

Steps L0–L2 need no LLM and cost nothing to run locally. Everything from L3 on needs API access and a budget.

## Risks and open questions

- **Licensing:** LongMemEval is MIT. LoCoMo is non-commercial: fine for research numbers, but never bundled.
- **Answer-key noise (LoCoMo):** report evidence recall first, and list known bad items if we exclude any.
- **Session ids vs our ids:** mode C entries need reliable provenance back to turns. The observer already stores quotes, so we match quotes to turns by exact substring, with a fuzzy fallback.
- **Preference questions** (LongMemEval `single-session-preference`) have no single right answer. They depend most on the judge, so we report them separately.
- **Scale:** LongMemEval-M has about 500 sessions per question, roughly 1.5M tokens and up to 20k turn notes. Per [bench scale](../bench/retrieval/RESULTS.md), 20k notes cold-start in about 1.8 s, and embedding needs a one-off warm-up. Per-question vaults are built once and cached.
