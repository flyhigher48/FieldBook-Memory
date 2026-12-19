# Project-knowledge benchmark

`fieldbook bench knowledge` measures what FieldBook is for: putting the right **project knowledge** (decisions, practices, assumptions, verifications, lessons) in front of a coding agent, and injecting nothing when the request is not about the project.

Chat-memory benchmarks such as LongMemEval and LoCoMo measure recall of facts from long conversations. That is a different job; see [docs/longmem-plan.md](../../docs/longmem-plan.md) for how FieldBook is evaluated on those.

## The data

Three synthetic projects in [projects/](projects/), each built into its own vault:

| project | pack | domain |
|---|---|---|
| `fea` | engineering | FEA of aerospace brackets: elements, contact, loads, HPC |
| `payments` | software | a payments web service: idempotency, database, queues, deploys |
| `research` | research | sleep staging from EEG: data splits, models, evaluation |

Each project has about 40 hand-written notes, linked to entities and to each other, with superseded decisions and contradictions, plus 150 generated distractor notes that reuse the project's own vocabulary and entities.

Questions are written as an engineer would ask them, mostly **in different words from the note** (the "low overlap" column counts those). Types:

| type | success means |
|---|---|
| fact, why | the note is in the pack |
| current | the current note is in the pack, the superseded one is not ("stale leak" otherwise) |
| history | the superseded note is in the pack |
| conflict | both sides of a contradiction are in, and the pack warns |
| mistake | a task with a known pitfall ("I'll apply the full torque in one step"): the lesson or practice is in the pack |
| abstain | questions from the *other* projects and off-topic requests: the pack holds no entries |

Questions are split into **dev** (80 %) and **test** (20 %) by a hash of their text. Tune on `--split dev`; report `--split test`.

## Arms

Every arm answers the same questions.

| arm | what it is |
|---|---|
| `no-memory` | nothing injected: the floor |
| `full-vault` | every accepted note pasted in: recall 1 at the maximum token cost |
| `bm25` | keyword search plus graph expansion, embeddings off |

Later arms (graph ranking, local embeddings, reranker) are added to `ARMS` in `fieldbook_memory/bench_knowledge.py`.

## Running

```bash
fieldbook bench knowledge                               # no-memory, full-vault, bm25 on all questions
fieldbook bench knowledge --arms bm25,ppr --split dev   # compare arms while tuning
fieldbook bench knowledge --split test --save --label "v0.5"
```

Vaults are cached in `bench/knowledge/.vaults/` and rebuilt when a project file changes. `--save` appends to [RESULTS.md](RESULTS.md) and `history.jsonl`.

## Reading the numbers honestly

- The data is synthetic and was written by the same people who tune the retrieval. The test split and the low-overlap column exist to limit that bias, but they do not remove it. Real, anonymised cases are the most useful contribution you can make.
- This measures retrieval (what reaches the pack), not whether the agent then acts correctly. `bench/tasks/` is the template for task-level runs.
- Token counts use about four characters per token.
