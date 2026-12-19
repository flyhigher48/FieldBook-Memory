# Retrieval benchmark results

Synthetic vault from `make_vault.py`. Each run appends to `history.jsonl`.

### Retrieval benchmark — v0.3 baseline (before R1–R3)

2026-12-08T15:27:49-05:00 · 48 entries · 64 questions (56 answerable, 8 no-answer) · reranker `none`

| recall@pack | precision@pack | MRR | empty-correct | p50 ms | p95 ms |
|---|---|---|---|---|---|
| 0.95 | 0.24 | 0.94 | 0.75 | 0.6 | 0.7 |

| intent | n | recall | precision |
|---|---|---|---|
| error | 16 | 1.00 | 0.17 |
| history | 3 | 0.00 | 0.00 |
| how | 5 | 1.00 | 1.00 |
| status | 8 | 1.00 | 0.20 |
| why | 24 | 1.00 | 0.17 |


### Retrieval benchmark — R3: planner, intent, cutoff, pack v2

2026-12-08T15:44:56-05:00 · 48 entries · 64 questions (56 answerable, 8 no-answer) · reranker `none`

| recall@pack | precision@pack | MRR | empty-correct | p50 ms | p95 ms |
|---|---|---|---|---|---|
| 1.00 | 0.65 | 0.97 | 1.00 | 0.9 | 1.1 |

| intent | n | recall | precision |
|---|---|---|---|
| error | 16 | 1.00 | 1.00 |
| history | 3 | 1.00 | 0.19 |
| how | 5 | 1.00 | 1.00 |
| status | 8 | 1.00 | 1.00 |
| why | 24 | 1.00 | 0.29 |


### Retrieval benchmark — v0.4: + entity focus, confidence, usage (R3–R9)

2026-12-08T16:02:17-05:00 · 48 entries · 64 questions (56 answerable, 8 no-answer) · reranker `none`

| recall@pack | precision@pack | MRR | empty-correct | p50 ms | p95 ms |
|---|---|---|---|---|---|
| 1.00 | 0.67 | 0.97 | 1.00 | 0.9 | 1.3 |

| intent | n | recall | precision |
|---|---|---|---|
| error | 16 | 1.00 | 1.00 |
| history | 3 | 1.00 | 0.23 |
| how | 5 | 1.00 | 1.00 |
| status | 8 | 1.00 | 1.00 |
| why | 24 | 1.00 | 0.32 |


### Scale benchmark — 2026-12-19

| notes | cold ms | stat ms | pack p50 ms | pack p95 ms | embed cache MB | embed load ms | rss MB |
|---|---|---|---|---|---|---|---|
| 1000 | 119.7 | 7.1 | 9.6 | 11.9 | 4.0 | 40.9 | 61.7 |
| 5000 | 470.9 | 38.2 | 44.6 | 46.2 | 20.1 | 194.9 | 194.4 |
| 20000 | 1778.4 | 149.3 | 170.0 | 175.3 | 80.5 | 787.1 | 692.1 |

At 20000 notes: cold 1778 ms (gate 2000), pack p95 175 ms (gate 300) → persistent graph index not needed.

Reading: a SQLite graph snapshot is not needed at 20k notes. Most of the pack time
is the stat walk that checks for changed files (the daemon skips it with a TTL),
and the JSON embedding cache is the part that does not scale (80 MB, 0.8 s to
load), so v0.5 moves the embedding cache to SQLite.
