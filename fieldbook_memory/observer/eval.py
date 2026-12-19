"""Offline evaluation of an observer model on labelled transcripts.

A fixture is a pair:
  name.jsonl   one message per line: {"mid", "role", "text", "tools": [...]}
               (the same shape the plugin sends to observe_append)
  name.toml    labels:
                 [[expect]]  kind = "decision", match = ["C3D10", "fillet"]
                 [[forbid]]  match = ["Chroma"]          # must never be proposed
                 trigger = "compaction"                  # optional, default compaction
                 [mock] candidates = '''{"candidates": [...]}'''   # tests only

`fieldbook eval --model llama3.1:8b` runs every fixture in a scratch vault and
prints per-fixture and total precision / recall plus forbidden hits, so a
small local model can be compared with a bigger one before switching.
"""
from __future__ import annotations

import json
import tempfile
import time
import tomllib
from pathlib import Path


def load(fixture_dir: Path) -> list[dict]:
    out = []
    for jl in sorted(Path(fixture_dir).glob("*.jsonl")):
        msgs = [json.loads(ln) for ln in jl.read_text(encoding="utf-8").splitlines() if ln.strip()]
        lab = jl.with_suffix(".toml")
        labels = tomllib.loads(lab.read_text(encoding="utf-8")) if lab.exists() else {}
        out.append({"name": jl.stem, "messages": msgs, "labels": labels})
    return out


def _matches(p, keys) -> bool:
    text = f"{p.title} {p.statement} {p.fix} {p.cause}".lower()
    return all(str(k).lower() in text for k in keys)


def score(proposals: list, labels: dict) -> dict:
    expects = labels.get("expect") or []
    forbids = labels.get("forbid") or []
    used, hit = set(), 0
    for ex in expects:
        for i, p in enumerate(proposals):
            if i in used or (ex.get("kind") and p.kind != ex["kind"]):
                continue
            if _matches(p, ex.get("match") or []):
                used.add(i)
                hit += 1
                break
    forbidden = [p.title for p in proposals if any(_matches(p, f.get("match") or []) for f in forbids)]
    n = len(proposals)
    return {"proposed": n, "expected": len(expects), "matched": hit, "forbidden": forbidden,
            "precision": round(hit / n, 2) if n else (1.0 if not expects else 0.0),
            "recall": round(hit / len(expects), 2) if expects else 1.0}


def run_fixture(fx: dict, obs_llm, judge_llm=None, workdir: Path | None = None) -> dict:
    from ..core import Memory
    from .pipeline import process_session
    with tempfile.TemporaryDirectory(dir=workdir) as td:
        root = Path(td)
        (root / ".agent-memory").mkdir()
        m = Memory(root)
        m.inbox.append("eval", fx["messages"], "", "eval")
        t0 = time.perf_counter()
        stats = process_session(m, "eval", fx["labels"].get("trigger", "compaction"), obs_llm,
                                judge_llm or obs_llm)
        props = m.proposals.list("open")
        r = score(props, fx["labels"])
        r.update(name=fx["name"], seconds=round(time.perf_counter() - t0, 2),
                 dropped=stats.get("dropped", {}),
                 titles=[f"{p.kind}: {p.title}" for p in props])
        return r


def run(fixture_dir: Path, obs_llm, judge_llm=None) -> dict:
    rows = [run_fixture(fx, obs_llm, judge_llm) for fx in load(fixture_dir)]
    tp = sum(r["matched"] for r in rows)
    n = sum(r["proposed"] for r in rows)
    ex = sum(r["expected"] for r in rows)
    return {"fixtures": rows, "precision": round(tp / n, 2) if n else None,
            "recall": round(tp / ex, 2) if ex else None,
            "forbidden": sum(len(r["forbidden"]) for r in rows),
            "usage": dict(getattr(obs_llm, "usage", {}) or {})}


def render(res: dict) -> str:
    lines = [f"{'fixture':32} prop  exp  hit  prec  rec  forbidden  dropped-by-check"]
    for r in res["fixtures"]:
        lines.append(f"{r['name'][:32]:32} {r['proposed']:4} {r['expected']:4} {r['matched']:4}  "
                     f"{r['precision']:.2f}  {r['recall']:.2f}  {len(r['forbidden']):9}  "
                     + (", ".join(f"{k} {v}" for k, v in r["dropped"].items()) or "-"))
        for t in r["titles"]:
            lines.append(f"    · {t}")
        for t in r["forbidden"]:
            lines.append(f"    ✗ forbidden: {t}")
    p = "n/a" if res["precision"] is None else f"{res['precision']:.2f}"
    rc = "n/a" if res["recall"] is None else f"{res['recall']:.2f}"
    lines.append(f"TOTAL precision {p}, recall {rc}, forbidden {res['forbidden']}")
    u = res.get("usage") or {}
    if u.get("calls"):
        lines.append(f"model calls {u['calls']}, tokens in {u.get('prompt_tokens', 0)} / "
                     f"out {u.get('completion_tokens', 0)}, {u.get('seconds', 0):.1f}s")
    return "\n".join(lines)
