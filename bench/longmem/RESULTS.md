# LongMemEval and LoCoMo results

How to read these (see [README](README.md) and [the plan](../../docs/longmem-plan.md)):

- **Retrieval columns are deterministic:** fieldbook search alone, with no LLM involved.
- **QA columns depend on the models named:** the free models used here are not the GPT-4o judge of the paper, so they do not compare with published numbers.
- **The QA sample is small** (20 questions, 2 per type), so treat it as a smoke test, not a score.
- **PageRank is not shown:** chat turns carry no links, so it gives the same results as BM25.
- **"Abstain empty" is near 0:** in long chats some note always shares words with the question, so the pack is rarely empty. Abstention is left to the answering model.

### LongMemEval-S QA sample (nemotron-3.5-super free) — 2026-12-19

**longmemeval-s**, turns mode, 20 questions (seed 7), pack budget 2000 tokens — 2026-12-19T13:16:18-05:00

| arm | session recall (all) | (any) | any@5 | all@5 | NDCG@10 | turn recall | abstain empty | pack tokens | history tokens | p50 ms | QA acc | F1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.75 | 1.00 | 1.00 | 0.75 | 0.83 | 0.82 | 0.00 | 277 | 122516 | 74.50 | 0.75 | — |
| no-memory | — | — | — | — | — | — | — | 0 | 122516 | — | 0.40 | — |

| arm | knowledge-update (n=2) | knowledge-update/abs (n=2) | multi-session (n=2) | multi-session/abs (n=2) | single-session-assistant (n=2) | single-session-preference (n=2) | single-session-user (n=2) | single-session-user/abs (n=2) | temporal-reasoning (n=2) | temporal-reasoning/abs (n=2) |
|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.50 / QA 1.00 | — / QA 1.00 | 0.00 / QA 0.00 | — / QA 0.50 | 1.00 / QA 1.00 | 1.00 / QA 0.00 | 1.00 / QA 1.00 | — / QA 1.00 | 1.00 / QA 1.00 | — / QA 1.00 |
| no-memory | — / QA 0.00 | — / QA 1.00 | — / QA 0.00 | — / QA 1.00 | — / QA 0.00 | — / QA 0.00 | — / QA 0.00 | — / QA 1.00 | — / QA 0.00 | — / QA 1.00 |

Cells: session recall (all evidence sessions in the pack) / QA accuracy.

QA: answer model `nvidia/nemotron-3.5-super-vl:free`, judge `nvidia/nemotron-3.5-super-vl:free`, 64 API calls (16 cached, 0 blocked by the privacy check), notes capped at 4000 tokens.

### LoCoMo retrieval, turns — 2026-12-19

**locomo**, turns mode, 1986 questions (seed 7), pack budget 2000 tokens — 2026-12-19T13:17:22-05:00

| arm | session recall (all) | (any) | any@5 | all@5 | NDCG@10 | turn recall | abstain empty | pack tokens | history tokens | p50 ms | QA acc | F1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.68 | 0.82 | 0.81 | 0.68 | 0.66 | 0.48 | 0.02 | 211 | 21097 | 5.40 | — | — |
| local | 0.71 | 0.84 | 0.83 | 0.70 | 0.65 | 0.55 | 0.02 | 251 | 21097 | 14.80 | — | — |

| arm | adversarial (n=446) | multi-hop (n=282) | open-domain (n=96) | single-hop (n=841) | temporal (n=321) |
|---|---|---|---|---|---|
| bm25 | — | 0.16 | 0.38 | 0.86 | 0.76 |
| local | — | 0.27 | 0.45 | 0.85 | 0.81 |

Cells: session recall (all evidence sessions in the pack).

### LoCoMo retrieval, journals — 2026-12-19

**locomo**, journal mode, 1986 questions (seed 7), pack budget 2000 tokens — 2026-12-19T13:17:23-05:00

| arm | session recall (all) | (any) | any@5 | all@5 | NDCG@10 | turn recall | abstain empty | pack tokens | history tokens | p50 ms | QA acc | F1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.18 | 0.23 | 0.23 | 0.18 | 0.19 | 0.20 | 0.36 | 40 | 21097 | 0.50 | — | — |

| arm | adversarial (n=446) | multi-hop (n=282) | open-domain (n=96) | single-hop (n=841) | temporal (n=321) |
|---|---|---|---|---|---|
| bm25 | — | 0.01 | 0.08 | 0.25 | 0.17 |

Cells: session recall (all evidence sessions in the pack).

### LongMemEval-S retrieval, turns — 2026-12-19

**longmemeval-s**, turns mode, 120 questions (seed 7), pack budget 2000 tokens — 2026-12-19T13:17:44-05:00

| arm | session recall (all) | (any) | any@5 | all@5 | NDCG@10 | turn recall | abstain empty | pack tokens | history tokens | p50 ms | QA acc | F1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.72 | 0.88 | 0.87 | 0.71 | 0.79 | 0.74 | 0.00 | 268 | 122589 | 52.80 | — | — |
| local | 0.74 | 0.91 | 0.90 | 0.73 | 0.81 | 0.76 | 0.00 | 278 | 122589 | 45.30 | — | — |

| arm | knowledge-update (n=15) | knowledge-update/abs (n=6) | multi-session (n=15) | multi-session/abs (n=12) | single-session-assistant (n=15) | single-session-preference (n=15) | single-session-user (n=15) | single-session-user/abs (n=6) | temporal-reasoning (n=15) | temporal-reasoning/abs (n=6) |
|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.73 | — | 0.47 | — | 0.93 | 0.67 | 0.80 | — | 0.73 | — |
| local | 0.73 | — | 0.40 | — | 0.93 | 0.80 | 0.87 | — | 0.73 | — |

Cells: session recall (all evidence sessions in the pack).

### LongMemEval-S retrieval, journals — 2026-12-19

**longmemeval-s**, journal mode, 120 questions (seed 7), pack budget 2000 tokens — 2026-12-19T13:17:47-05:00

| arm | session recall (all) | (any) | any@5 | all@5 | NDCG@10 | turn recall | abstain empty | pack tokens | history tokens | p50 ms | QA acc | F1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.46 | 0.72 | 0.71 | 0.44 | 0.52 | 0.56 | 0.00 | 123 | 122589 | 6.50 | — | — |

| arm | knowledge-update (n=15) | knowledge-update/abs (n=6) | multi-session (n=15) | multi-session/abs (n=12) | single-session-assistant (n=15) | single-session-preference (n=15) | single-session-user (n=15) | single-session-user/abs (n=6) | temporal-reasoning (n=15) | temporal-reasoning/abs (n=6) |
|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.27 | — | 0.33 | — | 0.13 | 0.87 | 0.73 | — | 0.40 | — |

Cells: session recall (all evidence sessions in the pack).

### LongMemEval-S QA, DeepSeek V4.1 Flash (answer, judge, split) — 2026-12-19

**longmemeval-s**, turns mode, 40 questions (seed 7), pack budget 2000 tokens — 2026-12-19T14:48:47-05:00

| arm | session recall (all) | (any) | any@5 | all@5 | NDCG@10 | turn recall | abstain empty | pack tokens | history tokens | p50 ms | QA acc | F1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.88 | 1.00 | 1.00 | 0.83 | 0.91 | 0.91 | 0.00 | 443 | 122274 | 55.20 | 0.82 | — |
| bm25+dec | 1.00 | 1.00 | 1.00 | 0.96 | 0.92 | 0.95 | 0.00 | 611 | 122274 | 1226.60 | 0.82 | — |
| no-memory | — | — | — | — | — | — | — | 0 | 122274 | — | 0.40 | — |

| arm | knowledge-update (n=4) | knowledge-update/abs (n=4) | multi-session (n=4) | multi-session/abs (n=4) | single-session-assistant (n=4) | single-session-preference (n=4) | single-session-user (n=4) | single-session-user/abs (n=4) | temporal-reasoning (n=4) | temporal-reasoning/abs (n=4) |
|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 0.75 / QA 1.00 | — / QA 1.00 | 0.50 / QA 0.00 | — / QA 0.75 | 1.00 / QA 1.00 | 1.00 / QA 0.50 | 1.00 / QA 1.00 | — / QA 1.00 | 1.00 / QA 1.00 | — / QA 1.00 |
| bm25+dec | 1.00 / QA 1.00 | — / QA 1.00 | 1.00 / QA 0.00 | — / QA 0.75 | 1.00 / QA 1.00 | 1.00 / QA 0.75 | 1.00 / QA 0.75 | — / QA 1.00 | 1.00 / QA 1.00 | — / QA 1.00 |
| no-memory | — / QA 0.00 | — / QA 1.00 | — / QA 0.00 | — / QA 1.00 | — / QA 0.00 | — / QA 0.00 | — / QA 0.00 | — / QA 1.00 | — / QA 0.00 | — / QA 1.00 |

Cells: session recall (all evidence sessions in the pack) / QA accuracy.

Decomposition: `deepseek/deepseek-v4.1-flash-1214`, 40 API calls (0 cached), 1 failed (those questions were searched as one query).

QA: answer model `deepseek/deepseek-v4.1-flash-1214`, judge `deepseek/deepseek-v4.1-flash-1214`, 198 API calls (45 cached, 0 blocked by the privacy check), notes capped at 4000 tokens.

### Retrieval tuning — 2026-12-19 (LongMemEval-S, 120 questions; LoCoMo, all 1,986)

**Seed count** (BM25, cutoff 0.45). Raising `max_seeds` from 6 to 20 is now the default:

| | LoCoMo recall | LME-S recall | knowledge recall (test, local embeddings) | knowledge precision |
|---|---|---|---|---|
| 6 seeds | 0.68 | 0.72 | 0.75 | 0.24 |
| 20 seeds | 0.76 | 0.81 | 0.79 | 0.22 |

**Links between chat notes** (`--links`, BM25 vs PageRank): small and mixed effects, so they stay off by default.
- **Session links with PageRank:** turn recall rises on LoCoMo (0.55 to 0.61) and LME-S (0.84 to 0.85). Packs cost 15–30 % more tokens.
- **Entity links:** multi-session recall with BM25 rises (0.53 to 0.60). PageRank over entity links lowers LME-S recall (0.81 to 0.76).

**Question splitting** (`[retrieval] decompose`, free `nvidia/nemotron-3.5-super-vl:free`, 14 of 120 calls failed or hit the cap):

| | session recall | multi-session | knowledge-update | tokens |
|---|---|---|---|---|
| bm25 | 0.81 | 0.53 | 0.80 | 435 |
| bm25 + split | 0.87 | 0.73 | 0.93 | 552 |

**Final QA run** (above, DeepSeek V4.1 Flash for splitting, answering and judging, 40 questions):
- **Retrieval:** splitting puts every evidence session in the pack (1.00, against 0.88 for BM25 alone).
- **Accuracy is unchanged at 0.82:** the misses are on the answering side. The model counted one event instead of three, or answered "not mentioned" when it had to combine two facts, and the notes reached the 4,000-token cap.

_A fact-extraction run (LoCoMo, `--mode facts`) was discarded: the model spent its whole output allowance on reasoning, so most sessions produced no facts. Re-run it with room for reasoning before drawing conclusions._
