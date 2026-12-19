"""Operations: doctor, rebuild, backup, report.

  fieldbook doctor     configuration, packs, schema, models, hooks, vaults, latency
  fieldbook rebuild    drop derived caches (embeddings, search) and recount usage
  fieldbook backup     zip the vault (without caches and captured sessions)
  fieldbook report     a Markdown dashboard: memory, confidence, usage, observer,
                       proposals, retrieval benchmark history
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

from . import __version__

OK, WARN, FAIL = "✓", "⚠", "✗"
LATENCY_TARGET_MS = 200


# ---- doctor ---------------------------------------------------------------------------------
def doctor(mem) -> tuple[str, int]:
    rows: list[tuple[str, str, str]] = []
    add = lambda st, what, msg="": rows.append((st, what, msg))
    add(OK if sys.version_info >= (3, 11) else FAIL, "python", sys.version.split()[0])
    add(OK, "fieldbook", f"{__version__} (daemon protocol 2)")
    cfg = mem.cfg
    if cfg.path is None:
        add(WARN, "project.toml", "missing — `fieldbook init` writes a commented template")
    else:
        add(OK, "project.toml", str(cfg.path))
    if cfg.error:
        add(FAIL, "packs", cfg.error)
    else:
        add(OK, "packs", ", ".join(mem.packs.names))
    entries = mem.store.all()
    from .store import SCHEMA
    old = sum(1 for e in entries if e.schema < SCHEMA and not e.vault)
    newer = [e.id for e in entries if e.schema > SCHEMA]
    if newer:
        add(FAIL, "schema", f"{len(newer)} entries are newer than schema {SCHEMA}: upgrade FieldBook")
    elif old:
        add(WARN, "schema", f"{old} entries predate schema {SCHEMA}: `fieldbook migrate` (dry run first)")
    else:
        add(OK, "schema", f"{len(entries)} entries at schema {SCHEMA}")
    lint = mem.lint()
    n_err = sum(1 for i in lint if i.startswith("ERROR"))
    add(FAIL if n_err else (WARN if lint else OK), "lint",
        f"{n_err} error(s), {len(lint) - n_err} warning(s)" + (" — `fieldbook lint`" if lint else ""))
    from . import models
    from . import embed_local
    which, detail = embed_local.status(cfg, models.resolve("embed", cfg.models) is not None)
    want_local = embed_local.provider(cfg) == "local"
    add(OK if which != "none" else (FAIL if want_local else WARN), "embeddings",
        f"{which}: {detail}" if which != "none" else detail + " — keyword search only")
    fs = mem.facts_state()
    add(OK if not fs["enabled"] or fs["model"] else WARN, "facts",
        ("on" if fs["enabled"] else "off") + f" ({fs['active']} active)"
        + ("" if not fs["enabled"] or fs["model"] else " — needs an observer model")
        + f"; `fieldbook facts {'off' if fs['enabled'] else 'on'}` to change")
    for task in ("observer", "verify", "draft", "embed", "rerank"):
        ep = models.resolve(task, cfg.models)
        need = (task == "rerank" and cfg.retrieval.reranker == "llm") or task == "observer"
        if ep:
            add(OK, f"model {task}", f"{ep.model} @ {ep.base_url or 'default'}")
        else:
            add(WARN if need else OK, f"model {task}", "not configured" + (
                " (observer proposals are off)" if task == "observer" else ""))
    if cfg.retrieval.reranker == "onnx":
        try:
            import onnxruntime  # noqa: F401
            import tokenizers  # noqa: F401
            add(OK, "reranker", f"onnx {cfg.retrieval.onnx_model}")
        except ImportError:
            add(FAIL, "reranker", "onnx needs `pip install onnxruntime tokenizers`")
    git = shutil.which("git")
    add(OK if git else WARN, "git", git or "not found (guard, team vaults and promotion need it)")
    hook = mem.root / ".git" / "hooks" / "pre-commit"
    guarded = hook.exists() and "fieldbook guard" in hook.read_text(encoding="utf-8", errors="replace")
    restricted = [e.id for e in entries if cfg.classification.rank(e.level) > cfg.classification.rank(
        cfg.classification.repo_max) and not e.vault]
    if restricted and not guarded:
        add(FAIL, "guard", f"{len(restricted)} entries above repo_max and no pre-commit guard: "
                           "`fieldbook guard --install`")
    else:
        add(OK if guarded else WARN, "guard", "pre-commit hook installed" if guarded else
            "no pre-commit hook (`fieldbook guard --install`)")
    from . import redact
    leaks = redact.scan(mem.store.mem_dir, extra=[mem.root / "AGENTS.md"])
    add(FAIL if leaks else OK, "secrets", f"{len(leaks)} files hold what looks like a secret: "
        "`fieldbook scan-secrets --fix`" if leaks else
        ("none found" + ("" if cfg.redact else " (redaction on write is OFF: [security] redact = false)")))
    gi = mem.store.mem_dir / ".gitignore"
    gtext = gi.read_text(encoding="utf-8") if gi.exists() else ""
    add(OK if ".cache" in gtext and ".inbox" in gtext else WARN, ".gitignore",
        "caches and captured sessions ignored" if ".cache" in gtext else "missing .cache/.inbox entries")
    for sv in mem.store.shared:
        if not sv.path.is_dir():
            add(FAIL, f"vault {sv.ns}", f"{sv.path} does not exist")
        else:
            n = sum(1 for e in entries if e.vault == sv.ns)
            add(OK, f"vault {sv.ns}", f"{n} entries, {'writable' if sv.writable else 'read-only'}, sync {sv.sync}")
    st = mem.observer_status() if hasattr(mem, "observer_status") else {}
    if st:
        add(OK, "observer", f"inbox {st.get('inbox_depth', 0)} message(s), "
                           f"{len(mem.proposals.list('open'))} open proposal(s)")
    from . import consolidate
    add(OK, "consolidation", "due" if consolidate.due(mem) else f"last run {consolidate.state(mem).get('last_run', '—')[:10]}")
    # latency: warm context call on a representative query
    q = next((e.title for e in entries if e.kind in ("decision", "lesson")), "project memory")
    mem.context_pack(q)
    t0 = time.perf_counter()
    for _ in range(3):
        mem.context_pack(q)
    ms = (time.perf_counter() - t0) * 1000 / 3
    add(OK if ms < LATENCY_TARGET_MS else WARN, "context latency",
        f"{ms:.1f} ms warm over {len(entries)} entries (target < {LATENCY_TARGET_MS} ms)")
    width = max(len(w) for _, w, _ in rows)
    text = "\n".join(f"{s} {w.ljust(width)}  {m}" for s, w, m in rows)
    fails = sum(1 for s, _, _ in rows if s == FAIL)
    warns = sum(1 for s, _, _ in rows if s == WARN)
    return text + f"\n\n{fails} problem(s), {warns} warning(s).", (1 if fails else 0)


# ---- rebuild / backup -----------------------------------------------------------------------
def rebuild(mem) -> str:
    cache = mem.store.mem_dir / ".cache"
    dropped = []
    from . import vectors
    for name in ("embeddings.json", "agents_md.json"):
        p = cache / name
        if p.exists():
            p.unlink()
            dropped.append(name)
    if vectors.drop(cache / "index.sqlite"):
        dropped.append("index.sqlite")
    mem.store._cache.clear()
    mem.store.version += 1
    mem.graphs._graph = None
    mem.graphs._sig = None
    g = mem.graph
    usage = mem.usage.rebuild()
    emb = ""
    try:
        from . import embed_local
        if mem._embed_index() is not None:
            emb = " " + embed_local.warm(mem)
    except Exception as exc:                 # rebuild must not fail because of the model
        emb = f" Embeddings not rebuilt: {exc}."
    return (f"Re-read {len(g.nodes)} entries; dropped {', '.join(dropped) or 'no'} cache file(s); "
            f"usage recounted for {usage.get('ids', 0)} id(s).{emb}")


BACKUP_SKIP = (".cache", ".inbox", ".lock")


def backup(mem, dest=None) -> str:
    src = mem.store.mem_dir
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = Path(dest).expanduser() if dest else Path(os.environ.get(
        "FIELDBOOK_BACKUP_DIR", Path.home() / ".fieldbook" / "backups"))
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / f"{mem.root.name}-{stamp}.zip"
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(src.rglob("*")):
            rel = p.relative_to(src)
            if not p.is_file() or any(part in BACKUP_SKIP or part.endswith(".lock") for part in rel.parts):
                continue
            z.write(p, (Path(".agent-memory") / rel).as_posix())
            n += 1
    return f"Backed up {n} file(s) to {out}."


# ---- report ---------------------------------------------------------------------------------
def _bar(n: int, total: int, width: int = 20) -> str:
    k = round(width * n / total) if total else 0
    return "█" * k + "·" * (width - k)


def report(mem, bench_history: Path | None = None) -> str:
    from . import confidence
    g = mem.graph
    entries = [e for e in g.nodes.values() if e.kind not in ("journal", "fact")]
    out = [f"# Memory report — {mem.root.name}", "", f"{dt.datetime.now().astimezone().isoformat(timespec='minutes')}"
           f" · FieldBook {__version__} · packs {', '.join(mem.packs.names)}", "", "## Entries", "",
           "| kind | accepted | proposed | superseded | deprecated |", "|---|---|---|---|---|"]
    kinds = sorted({e.kind for e in entries})
    for k in kinds:
        c = lambda s: sum(1 for e in entries if e.kind == k and e.status == s)
        out.append(f"| {k} | {c('accepted')} | {c('proposed')} | {c('superseded')} | {c('deprecated')} |")
    acc = [e for e in entries if e.status == "accepted" and e.kind != "entity"]
    buckets = {"●○○": 0, "●●○": 0, "●●●": 0}
    for e in acc:
        buckets[confidence.dots(confidence.score(e, g))] += 1
    out += ["", "## Confidence", ""] + [f"- {k} {_bar(v, len(acc))} {v}" for k, v in buckets.items()]
    stale = mem.stale_entries() if hasattr(mem, "stale_entries") else []
    out.append(f"- evidence changed or revision moved: {len(stale)}")
    top_used, never = mem.usage.top(8)
    out += ["", "## Usage", "", f"Base rate (used / injected): {mem.usage.base_rate():.2f}", ""]
    if top_used:
        out += ["Most used:"] + [f"- {i}: used {c.get('used', 0)} / injected {c.get('injected', 0)}"
                                 for i, c in top_used if c.get("used")]
    never = [(i, c) for i, c in never if int(c.get("injected", 0)) >= 5]
    if never:
        out += ["", "Injected often, never used (deprecation candidates):"] + [
            f"- {i}: injected {c.get('injected', 0)}" for i, c in never]
    if not top_used and not never:
        out.append("No usage recorded yet.")
    out += ["", "## Observer and review", "", mem.proposals.metrics.render()]
    from .observer.proposals import order_key
    ps = sorted(mem.proposals.list("open"), key=order_key)
    out += ["", f"Open proposals: {len(ps)}"] + [f"- {p.id} {p.action} {p.kind}: {p.title}" for p in ps[:15]]
    from . import bench, consolidate
    out += ["", "## Consolidation", "", f"Last run: {consolidate.state(mem).get('last_run', 'never')[:10]}"
            + (" (due)" if consolidate.due(mem) else "")]
    from . import graph_health
    out += ["", "## Graph health", "", graph_health.summary_line(graph_health.check(mem)) + ". "
            "Details: `fieldbook graph-health`."]
    hist = bench.history(bench_history) if bench_history else []
    if hist:
        out += ["", "## Retrieval benchmark", "", "| when | label | recall | precision | MRR | empty-correct | p50 ms |",
                "|---|---|---|---|---|---|---|"]
        for h in hist[-10:]:
            out.append(f"| {h['when'][:16]} | {h.get('label', '')} | {h['recall']:.2f} | {h['precision']:.2f} | "
                       f"{h['mrr']:.2f} | {h['empty_correct']:.2f} | {h['latency_p50_ms']} |")
    return "\n".join(out) + "\n"
