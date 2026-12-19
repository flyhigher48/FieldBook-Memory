"""Scale benchmark: how do cold start, pack latency and the embedding cache grow
with vault size?

    fieldbook bench scale [--sizes 1000,5000,20000] [--keep DIR] [--json]

Each size is generated as a synthetic vault (notes written straight to disk,
deterministic) and measured in a fresh subprocess, so import time and memory
are not shared between sizes:

    cold ms        new Memory + first graph build (parse every file)
    stat ms        the change check run before every call (a stat walk)
    pack p50/p95   context_pack latency, warm, including that stat walk
    embed load ms  loading a JSON embedding cache of N × 384 floats
    rss MB         peak resident memory of the measuring process

The gate for a persistent graph index (SQLite snapshot) is a 20k-note vault with
cold > 2000 ms or pack p95 > 300 ms.
"""
from __future__ import annotations

import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GATE_COLD_MS = 2000.0
GATE_P95_MS = 300.0
DIM = 384

_ADJ = ["front", "rear", "upper", "lower", "main", "aux", "inner", "outer", "left", "right", "primary",
        "secondary", "cooling", "drive", "support", "mounting", "pressure", "thermal", "service", "control"]
_NOUN = ["bracket", "housing", "shaft", "plate", "rib", "clamp", "flange", "cover", "valve", "pump", "beam",
         "spar", "gear", "bearing", "seal", "duct", "frame", "panel", "hinge", "manifold", "api", "worker",
         "queue", "cache", "gateway", "scheduler", "parser", "exporter", "importer", "index"]
_TOPIC = ["mesh", "contact", "material", "boundary condition", "load case", "timeout", "retry", "schema",
          "migration", "convergence", "preload", "torque", "fatigue", "buckling", "thermal expansion",
          "rate limit", "auth", "logging", "deployment", "solver", "element type", "seed size", "damping",
          "friction", "gasket", "weld", "bolt", "tolerance", "stiffness", "creep"]
_VERB = ["use", "avoid", "prefer", "check", "fix", "replace", "limit", "increase", "reduce", "pin"]
_KINDS = [("decision", "D", "decisions", ("Decision", "Rationale")),
          ("practice", "P", "practices", ("Rule", "Why")),
          ("assumption", "A", "assumptions", ("Statement", "Basis")),
          ("verification", "V", "verifications", ("Objective", "Conclusion")),
          ("lesson", "L", "lessons", ("Symptom", "Fix"))]


def _sentence(r: random.Random, n: int) -> str:
    words = []
    for _ in range(n):
        words.append(r.choice([r.choice(_ADJ), r.choice(_NOUN), r.choice(_TOPIC), r.choice(_VERB),
                               f"{r.randint(1, 900)} mm", "the", "with", "for", "because"]))
    s = " ".join(words)
    return s[0].upper() + s[1:] + "."


def generate(root: Path, n: int, seed: int = 7) -> list[str]:
    """Write a vault of about n notes (plus n/10 entities). Returns sample queries."""
    from .store import Entry, SCHEMA, entity_id, slugify
    r = random.Random(seed)
    mem = root / ".agent-memory"
    (root / ".git").mkdir(parents=True, exist_ok=True)
    mem.mkdir(parents=True, exist_ok=True)
    (mem / "project.toml").write_text('[constants]\nunits = "N, mm, s"\n', encoding="utf-8")
    ts = "2026-01-01T00:00:00Z"
    ents = []
    used = set()
    for i in range(max(10, n // 10)):
        name = f"{r.choice(_ADJ)} {r.choice(_NOUN)} {i}"
        eid = entity_id("component", name)
        if eid in used:
            continue
        used.add(eid)
        d = mem / "entities" / "component"
        d.mkdir(parents=True, exist_ok=True)
        e = Entry(id=eid, kind="entity", title=name, created=ts, updated=ts, entity_type="component",
                  body="## Description\n\n" + _sentence(r, 10), schema=SCHEMA)
        (d / f"{eid}.md").write_text(e.to_markdown(), encoding="utf-8", newline="\n")
        ents.append(eid)
    ids: list[str] = []
    counters = {k[1]: 0 for k in _KINDS}
    queries = []
    for i in range(n):
        kind, pre, folder, secs = _KINDS[i % len(_KINDS)]
        counters[pre] += 1
        eid = f"{pre}-{counters[pre]:04d}"
        topic, part = r.choice(_TOPIC), r.choice(ents)
        title = f"{r.choice(_VERB).capitalize()} {topic} on the {part.split('-', 1)[1].replace('-', ' ')}"
        links = [{"rel": "applies_to", "to": part}]
        if ids and r.random() < 0.3:
            links.append({"rel": r.choice(["related", "depends_on", "fixed_by", "verified_by"]),
                          "to": r.choice(ids[-200:])})
        body = "\n\n".join(f"## {s}\n\n{_sentence(r, 18)}" for s in secs)
        e = Entry(id=eid, kind=kind, title=title, created=ts, updated=ts, valid_from="2026-01-01",
                  body=body, links=links, schema=SCHEMA)
        d = mem / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{eid}-{slugify(title)}.md").write_text(e.to_markdown(), encoding="utf-8", newline="\n")
        ids.append(eid)
        if i % max(1, n // 40) == 0:
            queries.append(f"why do we {title.lower()}?")
    return queries[:40]


def write_embed_cache(path: Path, n: int, seed: int = 3) -> None:
    r = random.Random(seed)
    cache = {f"project:X-{i:05d}:{i:012x}": [round(r.uniform(-1, 1), 6) for _ in range(DIM)] for i in range(n)}
    path.write_text(json.dumps(cache), encoding="utf-8")


def measure(root: Path, queries: list[str]) -> dict:
    """Run inside a fresh process."""
    os.environ["MEMORY_GLOBAL_DIR"] = ""
    t0 = time.perf_counter()
    from .core import Memory
    m = Memory(root)
    g = m.graph
    cold = (time.perf_counter() - t0) * 1000
    notes = sum(1 for e in g.nodes.values() if e.kind != "entity")
    t0 = time.perf_counter()
    for _ in range(3):
        m.store.signature()
    stat = (time.perf_counter() - t0) * 1000 / 3
    m.context_pack("warm up the index")
    lat = []
    for q in queries:
        t0 = time.perf_counter()
        m.context_pack(q)
        lat.append((time.perf_counter() - t0) * 1000)
    lat.sort()
    cache = root / "embed.json"
    write_embed_cache(cache, notes)
    t0 = time.perf_counter()
    json.loads(cache.read_text(encoding="utf-8"))
    eload = (time.perf_counter() - t0) * 1000
    rss = None
    try:
        import resource
        rss_raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        rss = round(rss_raw / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)
    except ImportError:
        pass
    return {"notes": notes, "files": len(g.nodes), "cold_ms": round(cold, 1), "stat_ms": round(stat, 1),
            "pack_p50_ms": round(statistics.median(lat), 1) if lat else 0,
            "pack_p95_ms": round(lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))], 1) if lat else 0,
            "embed_cache_mb": round(cache.stat().st_size / 1e6, 1), "embed_load_ms": round(eload, 1),
            "rss_mb": rss}


def run(sizes: list[int], keep: Path | None = None) -> list[dict]:
    out = []
    base = keep or Path(tempfile.mkdtemp(prefix="ocm-scale-"))
    for n in sizes:
        root = base / f"v{n}"
        if not (root / ".agent-memory").exists():
            queries = generate(root, n)
            (root / "queries.json").write_text(json.dumps(queries), encoding="utf-8")
        env = dict(os.environ, MEMORY_GLOBAL_DIR="", FIELDBOOK_EMBED="none", PYTHONPATH=str(Path(__file__).resolve().parents[1])
                   + os.pathsep + os.environ.get("PYTHONPATH", ""))
        p = subprocess.run([sys.executable, "-m", "fieldbook_memory.bench_scale", "--measure", str(root)],
                           capture_output=True, text=True, env=env)
        if p.returncode != 0:
            raise RuntimeError(f"measuring {n} notes failed:\n{p.stderr[-2000:]}")
        row = json.loads(p.stdout.strip().splitlines()[-1])
        row["size"] = n
        out.append(row)
    if keep is None:
        import shutil
        shutil.rmtree(base, ignore_errors=True)
    return out


def verdict(rows: list[dict]) -> str:
    big = [r for r in rows if r["size"] >= 20000]
    if not big:
        return "Gate not evaluated (no size ≥ 20000)."
    r = big[0]
    slow = r["cold_ms"] > GATE_COLD_MS or r["pack_p95_ms"] > GATE_P95_MS
    return (f"At {r['size']} notes: cold {r['cold_ms']:.0f} ms (gate {GATE_COLD_MS:.0f}), pack p95 "
            f"{r['pack_p95_ms']:.0f} ms (gate {GATE_P95_MS:.0f}) → "
            + ("persistent graph index NEEDED." if slow else "persistent graph index not needed."))


def render(rows: list[dict]) -> str:
    out = ["| notes | cold ms | stat ms | pack p50 ms | pack p95 ms | embed cache MB | embed load ms | rss MB |",
           "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['notes']} | {r['cold_ms']} | {r['stat_ms']} | {r['pack_p50_ms']} | {r['pack_p95_ms']} "
                   f"| {r['embed_cache_mb']} | {r['embed_load_ms']} | {r['rss_mb'] if r['rss_mb'] else 'n/a'} |")
    return "\n".join(out) + "\n\n" + verdict(rows)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--measure":
        root = Path(sys.argv[2])
        qs = json.loads((root / "queries.json").read_text(encoding="utf-8"))
        print(json.dumps(measure(root, qs)))
