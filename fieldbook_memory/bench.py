"""Retrieval benchmark: does the injected pack hold the right entries, and stay
empty when nothing is relevant?

questions.toml:
    [[q]]
    q = "why do we use C3D10M for the bracket?"
    expect = ["D-0002"]          # [] = the pack should hold no entries
    intent = "why"               # optional, for per-intent breakdowns

Metrics (entities are context, not counted):
    recall@pack     share of expected IDs present in the pack (answerable questions)
    precision@pack  share of pack entries that were expected (answerable questions)
    MRR             1 / rank of the first expected ID in pack order
    empty-correct   no-answer questions whose pack holds no entries
    latency         p50 / p95 ms per context call
"""
from __future__ import annotations

import datetime as dt
import json
import statistics
import time
import tomllib
from pathlib import Path


def load_questions(path: Path) -> list[dict]:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    out = []
    for q in data.get("q") or []:
        if isinstance(q, dict) and q.get("q"):
            out.append({"q": str(q["q"]), "expect": [str(x) for x in q.get("expect") or []],
                        "intent": str(q.get("intent") or ""), "agent": str(q.get("agent") or "")})
    return out


def _entries(mem, ids: list[str]) -> list[str]:
    g = mem.graph
    return [i for i in ids if i in g.nodes and g.nodes[i].kind != "entity"]


def run(mem, questions: list[dict], reranker: str | None = None, budget: int | None = None) -> dict:
    if reranker is not None:
        mem.cfg.reranker = reranker
    mem.context_pack("warm up the index")          # build caches outside the timing
    rows, lat = [], []
    for q in questions:
        t0 = time.perf_counter()
        pack = mem.context_pack(q["q"], budget, agent=q.get("agent", ""))
        ms = (time.perf_counter() - t0) * 1000
        lat.append(ms)
        got = _entries(mem, pack.ids)
        exp = q["expect"]
        hit = [i for i in exp if i in got]
        rank = next((k + 1 for k, i in enumerate(got) if i in exp), None)
        rows.append({"q": q["q"], "intent": q["intent"], "expect": exp, "got": got,
                     "recall": len(hit) / len(exp) if exp else None,
                     "precision": len(hit) / len(got) if (exp and got) else (0.0 if exp else None),
                     "rr": (1.0 / rank) if rank else 0.0, "empty_ok": (not got) if not exp else None,
                     "ms": round(ms, 1)})
    ans = [r for r in rows if r["expect"]]
    none = [r for r in rows if not r["expect"]]
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None
    lat_sorted = sorted(lat)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(round(0.95 * (len(lat_sorted) - 1))))] if lat_sorted else 0
    by_intent: dict[str, dict] = {}
    for r in ans:
        b = by_intent.setdefault(r["intent"] or "-", {"n": 0, "recall": [], "precision": []})
        b["n"] += 1
        b["recall"].append(r["recall"])
        b["precision"].append(r["precision"])
    return {
        "when": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "reranker": getattr(mem.cfg, "reranker", "none"), "packs": list(getattr(mem.cfg, "packs", ())),
        "entries": sum(1 for e in mem.graph.nodes.values() if e.kind != "entity"),
        "questions": len(rows), "answerable": len(ans), "no_answer": len(none),
        "recall": mean([r["recall"] for r in ans]), "precision": mean([r["precision"] for r in ans]),
        "mrr": mean([r["rr"] for r in ans]), "empty_correct": mean([1.0 if r["empty_ok"] else 0.0 for r in none]),
        "latency_p50_ms": round(statistics.median(lat), 1) if lat else 0, "latency_p95_ms": round(p95, 1),
        "by_intent": {k: {"n": v["n"], "recall": mean(v["recall"]), "precision": mean(v["precision"])}
                      for k, v in sorted(by_intent.items())},
        "rows": rows,
    }


def render(res: dict, label: str = "", misses: bool = True) -> str:
    f = lambda v: "n/a" if v is None else f"{v:.2f}"
    out = [f"### Retrieval benchmark{(' — ' + label) if label else ''}", "",
           f"{res['when']} · {res['entries']} entries · {res['questions']} questions "
           f"({res['answerable']} answerable, {res['no_answer']} no-answer) · reranker `{res['reranker']}`", "",
           "| recall@pack | precision@pack | MRR | empty-correct | p50 ms | p95 ms |",
           "|---|---|---|---|---|---|",
           f"| {f(res['recall'])} | {f(res['precision'])} | {f(res['mrr'])} | {f(res['empty_correct'])} "
           f"| {res['latency_p50_ms']} | {res['latency_p95_ms']} |", ""]
    if res["by_intent"]:
        out += ["| intent | n | recall | precision |", "|---|---|---|---|"]
        out += [f"| {k} | {v['n']} | {f(v['recall'])} | {f(v['precision'])} |" for k, v in res["by_intent"].items()]
        out.append("")
    if misses:
        bad = [r for r in res["rows"] if (r["expect"] and r["recall"] < 1) or (not r["expect"] and r["got"])]
        if bad:
            out += ["<details><summary>misses</summary>", ""]
            for r in bad[:40]:
                out.append(f"- `{r['q']}` expected {r['expect'] or '∅'} got {r['got'] or '∅'}")
            out += ["", "</details>", ""]
    return "\n".join(out)


def append_history(res: dict, path: Path, label: str = "") -> None:
    row = {k: res[k] for k in ("when", "reranker", "packs", "entries", "questions", "recall", "precision",
                               "mrr", "empty_correct", "latency_p50_ms", "latency_p95_ms")}
    row["label"] = label
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row) + "\n")


def history(path: Path) -> list[dict]:
    try:
        return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError):
        return []
