"""CLI: `python -m fieldbook_memory` starts the MCP server; `daemon` starts the
JSON-lines service for the OpenCode plugin; other subcommands are for
scripts, git hooks, CI and report skills."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def _csv(v: str) -> list[str]:
    return [x.strip() for x in v.split(",") if x.strip()] if v else []


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="fieldbook")
    p.add_argument("--root", help="project root (default: nearest dir with .git or .agent-memory)")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="run the MCP server on stdio (default)")
    sub.add_parser("daemon", help="JSON-lines service on stdio for the OpenCode plugin")
    sub.add_parser("init", help="create .agent-memory/project.toml from the template")
    c = sub.add_parser("check", help="AGENTS.md state, lint counts, stale evidence, solver-version watch")
    c.add_argument("--fail-if-stale", action="store_true", help="exit 1 if AGENTS.md create/sync is recommended")
    s = sub.add_parser("sync", help="create/refresh AGENTS.md")
    s.add_argument("--full", action="store_true", help="also draft the overview with the LLM")
    s.add_argument("--dry-run", action="store_true")
    q = sub.add_parser("search")
    q.add_argument("query")
    ls = sub.add_parser("list")
    ls.add_argument("--kind", default="any")
    ls.add_argument("--status", default="accepted")
    g = sub.add_parser("get")
    g.add_argument("id")
    ctx = sub.add_parser("context", help="print the memory pack for a query")
    ctx.add_argument("query")
    ctx.add_argument("--budget", type=int, default=None)
    ctx.add_argument("--focus", default="", help="comma-separated file paths")
    ctx.add_argument("--agent", default="", help="agent profile (plan, build, …)")
    ctx.add_argument("--explain", action="store_true", help="also print the query plan and scores")
    wy = sub.add_parser("why", help="why an entry is, or is not, in the pack for a query")
    wy.add_argument("id")
    wy.add_argument("query")
    wy.add_argument("--agent", default="")
    wy.add_argument("--focus", default="", help="comma-separated file paths")
    sub.add_parser("doctor", help="check configuration, packs, schema, models, hooks, vaults, latency")
    mg = sub.add_parser("migrate", help="upgrade vault files to the current schema (dry run by default)")
    mg.add_argument("--write", action="store_true", help="rewrite files (a backup is made first)")
    sub.add_parser("rebuild", help="drop derived caches and recount usage")
    bk = sub.add_parser("backup", help="zip .agent-memory (without caches and captured sessions)")
    bk.add_argument("--to", default="", help="directory (default ~/.fieldbook/backups)")
    rp = sub.add_parser("report", help="Markdown dashboard: memory, confidence, usage, observer, benchmark")
    rp.add_argument("--out", default="", help="write to a file instead of stdout")
    pm = sub.add_parser("promote", help="propose an entry to a shared team vault (branch + merge request)")
    pm.add_argument("id")
    pm.add_argument("--vault", default="")
    pm.add_argument("--no-push", action="store_true")
    vs = sub.add_parser("vaults", help="shared vaults: status | sync")
    vs.add_argument("action", nargs="?", default="status", choices=["status", "sync"])
    vs.add_argument("--vault", default="")
    rs = sub.add_parser("resolve", help="merge a memory file with git conflict markers")
    rs.add_argument("file", nargs="+")
    fg = sub.add_parser("forget", help="delete an entry, an entity (and what is only about it) or a session")
    fg.add_argument("id", nargs="?", default="")
    fg.add_argument("--entity", default="")
    fg.add_argument("--session", default="")
    fg.add_argument("--reason", default="")
    fg.add_argument("--yes", action="store_true", help="do it (default: show what would be forgotten)")
    im = sub.add_parser("import", help="propose entries from claude-memory | claude-md | agents-md | cursor-rules")
    im.add_argument("source", choices=["claude-memory", "claude-md", "agents-md", "cursor-rules"])
    im.add_argument("--apply", action="store_true", help="create the proposals (default: preview only)")
    im.add_argument("--from", dest="src", default="", help="a different file or folder to read")
    mo = sub.add_parser("models", help="local models: list | pull embed [--model NAME]")
    mo.add_argument("action", choices=["list", "pull"])
    mo.add_argument("task", nargs="?", default="embed", choices=["embed"])
    mo.add_argument("--model", default="", help="local model name (default: [models.embed] local_model)")
    ss = sub.add_parser("scan-secrets", help="find API keys, tokens and passwords in the vault and AGENTS.md")
    ss.add_argument("--fix", action="store_true", help="replace them with [REDACTED] in place")
    gd = sub.add_parser("guard", help="block commits of memory above the repository's classification")
    gd.add_argument("--staged", action="store_true", help="check staged files (pre-commit)")
    gd.add_argument("--install", action="store_true", help="install the pre-commit hook")
    ak = sub.add_parser("ask", help="answer from reviewed memory, with citations")
    ak.add_argument("question")
    ak.add_argument("--as-of", default="")
    ak.add_argument("--max-sources", type=int, default=12)
    ak.add_argument("--json", action="store_true")
    co = sub.add_parser("consolidate", help="propose merges, conflicts, promotions, deprecations (weekly)")
    co.add_argument("--dry-run", action="store_true")
    co.add_argument("--max", type=int, default=None)
    um = sub.add_parser("unmerge", help="undo an accepted merge proposal")
    um.add_argument("proposal")
    fc = sub.add_parser("facts", help="fact extraction from sessions: status, on or off")
    fc.add_argument("action", nargs="?", default="status", choices=["status", "on", "off", "list"])
    sv = sub.add_parser("savings", help="context saved by memory packs, and which notes are used (local only)")
    sv.add_argument("--days", type=int, default=30)
    sv.add_argument("--json", action="store_true")
    gh = sub.add_parser("graph-health", help="orphans, busy entities without pages, unverified claims, conflicts")
    gh.add_argument("--json", action="store_true")
    pg = sub.add_parser("pages", help="propose entity pages (reviewed summaries)")
    pg.add_argument("entity", nargs="?", default="", help="one entity (default: refresh missing/stale pages)")
    pg.add_argument("--force", action="store_true")
    pg.add_argument("--limit", type=int, default=5)
    cf = sub.add_parser("confidence", help="explain an entry's confidence")
    cf.add_argument("id")
    tl = sub.add_parser("timeline", help="chronological history of an entity")
    tl.add_argument("entity")
    bn = sub.add_parser("bench", help="benchmarks")
    bsub = bn.add_subparsers(dest="bench")
    br = bsub.add_parser("retrieval", help="recall/precision/MRR/empty-correct/latency of context packs")
    br.add_argument("--vault", default="", help="project root holding the vault (default: bench/retrieval/vault, "
                                               "generated if missing)")
    br.add_argument("--questions", default="", help="questions.toml (default: next to make_vault.py)")
    br.add_argument("--reranker", default=None, choices=["none", "llm", "onnx", "http"])
    br.add_argument("--budget", type=int, default=None)
    br.add_argument("--label", default="")
    br.add_argument("--save", action="store_true", help="append to history.jsonl and RESULTS.md")
    br.add_argument("--json", action="store_true")
    bk = bsub.add_parser("knowledge", help="project-knowledge benchmark: arms compared on 3 synthetic projects")
    bk.add_argument("--arms", default="no-memory,full-vault,bm25", help="comma-separated arms")
    bk.add_argument("--split", default="all", choices=["all", "dev", "test"])
    bk.add_argument("--project", default="", help="comma-separated project names (default: all)")
    bk.add_argument("--label", default="")
    bk.add_argument("--save", action="store_true", help="append to bench/knowledge/RESULTS.md and history.jsonl")
    bk.add_argument("--json", action="store_true")
    bs = bsub.add_parser("scale", help="cold start, pack latency and cache size at growing vault sizes")
    bs.add_argument("--sizes", default="1000,5000,20000", help="comma-separated note counts")
    bs.add_argument("--keep", default="", help="keep the generated vaults in this directory (reused next run)")
    bs.add_argument("--save", action="store_true", help="append the table to bench/retrieval/RESULTS.md")
    bs.add_argument("--json", action="store_true")
    bl = bsub.add_parser("longmem", help="chat-memory benchmarks: LongMemEval and LoCoMo (docs/longmem-plan.md)")
    bl.add_argument("action", choices=["fetch", "run"])
    bl.add_argument("--dataset", default="",
                    help="longmemeval-s (run default), longmemeval-oracle or locomo; fetch: comma-separated, "
                         "default all")
    bl.add_argument("--mode", default="turns", choices=["turns", "journal", "facts"],
                    help="facts: run observer fact extraction over every session (one model call each)")
    bl.add_argument("--arms", default="bm25", help="retrieval arms: bm25, ppr, bm25+ppr, local, local+ppr")
    bl.add_argument("--links", default="none", choices=["none", "session", "entities", "both"],
                    help="links written between chat notes (session neighbours, recurring names)")
    bl.add_argument("--sample", type=int, default=50, help="questions, stratified by type (0 = all)")
    bl.add_argument("--seed", type=int, default=7)
    bl.add_argument("--budget", type=int, default=2000, help="pack budget in tokens")
    bl.add_argument("--qa", action="store_true", help="also answer and judge with a chat model (needs an endpoint)")
    bl.add_argument("--base-url", default="", help="OpenAI-compatible endpoint incl. /v1 (default: "
                                                    "FIELDBOOK_BENCH_BASE_URL, else MEMORY_LLM_BASE_URL)")
    bl.add_argument("--workers", type=int, default=4, help="model calls in parallel (1 for rate-limited endpoints)")
    bl.add_argument("--min-interval", type=float, default=0.0, help="seconds between model calls (rate limits)")
    bl.add_argument("--qa-arms", default="no-memory,bm25", help="arms answered: retrieval arms, no-memory, "
                                                                 "full-history")
    bl.add_argument("--model", default="", help="answer model (default: FIELDBOOK_BENCH_MODEL, else MEMORY_LLM_MODEL)")
    bl.add_argument("--judge-model", default="", help="judge model (default: the answer model)")
    bl.add_argument("--max-calls", type=int, default=50, help="hard cap on QA API calls per run")
    bl.add_argument("--plan-calls", type=int, default=400, help="hard cap on decomposition calls (*+dec arms)")
    bl.add_argument("--plan-model", default="", help="model that splits questions (*+dec arms; default: --model)")
    bl.add_argument("--qa-tokens", type=int, default=4000, help="cap on note text given to the answer model")
    bl.add_argument("--label", default="")
    bl.add_argument("--save", action="store_true", help="append aggregates to bench/longmem/RESULTS.md")
    bl.add_argument("--json", action="store_true")
    ln = sub.add_parser("lint", help="check links, relations, cycles, units, evidence")
    ln.add_argument("--fail", action="store_true", help="exit 1 if there are errors")
    ln.add_argument("--strict", action="store_true", help="with --fail, warnings fail too")
    sub.add_parser("stale", help="entries whose evidence changed")
    me = sub.add_parser("match-error", help="match a solver log against recorded lessons")
    me.add_argument("file", help="log file, or - for stdin")
    ex = sub.add_parser("export", help="traceable tables for reports and slides")
    ex.add_argument("--kinds", default="", help="e.g. assumption,verification")
    ex.add_argument("--preset", default="", help="assumptions | verification | decisions")
    ex.add_argument("--fmt", default="md", choices=["md", "csv", "json"])
    ex.add_argument("--entity", default="")
    ex.add_argument("--tags", default="")
    ex.add_argument("--include-proposed", action="store_true")
    x = sub.add_parser("extract", help="extract candidates from a text/markdown file (or - for stdin)")
    x.add_argument("file")
    x.add_argument("--save", action="store_true", help="create proposals (default: preview)")
    x.add_argument("--doc", default="", help="source document name (adds derived_from links)")
    x.add_argument("--page", default="")
    rv = sub.add_parser("review", help="go through open proposals interactively")
    rv.add_argument("--limit", type=int, default=50)
    rv.add_argument("--list", action="store_true", help="print them and exit")
    sub.add_parser("stats", help="observer metrics: acceptance, drops by check, runs")
    ob = sub.add_parser("observe", help="run the observer now on captured sessions")
    ob.add_argument("--catch-up", action="store_true", help="process every session with unprocessed messages")
    ob.add_argument("--session", default="", help="process one session id")
    ob.add_argument("--status", action="store_true")
    ev = sub.add_parser("eval", help="score an observer model on labelled transcripts")
    ev.add_argument("--model", default="", help="observer model (default: the configured one)")
    ev.add_argument("--base-url", default="")
    ev.add_argument("--judge-model", default="")
    ev.add_argument("--fixtures", default="", help="directory of *.jsonl + *.toml (default: tests/fixtures/observer)")
    ev.add_argument("--json", action="store_true")
    a = p.parse_args(argv)

    if a.cmd in (None, "serve"):
        from .server import run
        run()
        return 0
    root = Path(a.root).resolve() if a.root else None
    if a.cmd == "daemon":
        from .daemon import run as run_daemon
        run_daemon(root)
        return 0
    if a.cmd == "bench":
        return _bench(a)
    for s_ in (sys.stdout, sys.stderr):   # Windows consoles: don't die on ⚠ / ↳
        try:
            s_.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    from .core import Memory
    m = Memory(root)
    if a.cmd == "init":
        from .config import TEMPLATE
        path = m.store.mem_dir / "project.toml"
        if path.exists():
            print(f"{path} already exists.")
            return 0
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(TEMPLATE, encoding="utf-8", newline="\n")
        print(f"Wrote {path}.")
        return 0
    if a.cmd == "check":
        r = m.check_report()
        print(r["agents_md_text"])
        print(f"Lint: {r['lint_errors']} error(s), {r['lint_warnings']} warning(s).")
        if r["stale"]:
            print("Evidence changed: " + ", ".join(r["stale"]))
        for line in r["version_watch"]:
            print(line)
        return 1 if a.fail_if_stale and r["agents_md"]["recommendation"] in ("create", "sync") else 0
    if a.cmd == "lint":
        issues = m.lint()
        print("\n".join(issues) if issues else "Memory graph is clean.")
        n_err = sum(1 for i in issues if i.startswith("ERROR"))
        if a.fail and (n_err or (a.strict and issues)):
            return 1
        return 0
    if a.cmd == "sync":
        print(m.agents_update("full" if a.full else "block", write=not a.dry_run))
    elif a.cmd == "search":
        print(m.search(a.query))
    elif a.cmd == "list":
        print(m.list(a.kind, a.status))
    elif a.cmd == "get":
        print(m.get(a.id))
    elif a.cmd == "context":
        pack = m.context_pack(a.query, a.budget, _csv(a.focus), agent=a.agent)
        print(pack.text or f"(no relevant memory: {pack.reason})")
        if a.explain:
            from . import retrieval
            if pack.plan is not None:
                print("\nplan: " + json.dumps(pack.plan.as_dict()))
            print(f"select: {pack.reason}\n")
            print(retrieval.explain_text(pack))
            left = sorted((sc for sc in pack.selected.values() if sc.id not in pack.ids), key=lambda s: -s.rank)
            if left:
                print("\nCandidates left out (`fieldbook why ID QUERY` for the reason):")
                for sc in left[:15]:
                    print(f"  {sc.id:<28} rank {sc.rank:.2f}  via {retrieval.chain(pack.selected, sc.id)}")
    elif a.cmd == "why":
        print(m.why(a.id, a.query, a.agent, _csv(a.focus)))
    elif a.cmd == "doctor":
        from . import ops
        text, code = ops.doctor(m)
        print(text)
        return code
    elif a.cmd == "migrate":
        from . import migrate
        print(migrate.run(m, a.write))
    elif a.cmd == "rebuild":
        from . import ops
        print(ops.rebuild(m))
    elif a.cmd == "backup":
        from . import ops
        print(ops.backup(m, a.to or None))
    elif a.cmd == "report":
        from . import ops
        hist = Path(__file__).resolve().parent.parent / "bench" / "retrieval" / "history.jsonl"
        text = ops.report(m, hist if hist.exists() else None)
        if a.out:
            Path(a.out).write_text(text, encoding="utf-8")
            print(f"Wrote {a.out}.")
        else:
            print(text)
    elif a.cmd == "promote":
        from . import team
        msg = team.promote(m, a.id, a.vault, push=not a.no_push)
        print(msg)
        return 0 if msg.startswith("Promoted") else 1
    elif a.cmd == "vaults":
        from . import team
        print(team.status(m) if a.action == "status" else "\n".join(team.sync(m, a.vault)))
    elif a.cmd == "resolve":
        from . import team
        for f in a.file:
            print(team.resolve_file(Path(f)))
    elif a.cmd == "forget":
        return _forget(m, a)
    elif a.cmd == "import":
        from . import importer
        print(importer.run(m, a.source, a.apply, Path(a.src) if a.src else None))
    elif a.cmd == "models":
        from . import embed_local as el
        if a.action == "list":
            for name, s in el.MODELS.items():
                state = "downloaded" if el.downloaded(name) else "not downloaded"
                print(f"{name:<16} {s['repo']} ({s['publisher']}, {s['license']}, {s['dim']} dims) — {state}")
            which, detail = el.status(m.cfg, m.llm.can_embed)
            print(f"\nIn use: {which} — {detail}")
            return 0
        name = a.model or el.local_model_name(m.cfg)
        try:
            print(el.pull(name))
        except Exception as exc:
            print(f"Download failed: {exc}")
            return 1
        miss = el.deps_ok()
        if miss:
            print(f"Note: install {miss} to use it: pip install \"fieldbook-memory[onnx]\"")
        elif (m.store.mem_dir).is_dir():
            print(el.warm(m))
        return 0
    elif a.cmd == "scan-secrets":
        from . import redact
        lines = redact.scan(m.store.mem_dir, a.fix, [m.root / "AGENTS.md"])
        print("\n".join(lines) if lines else "No secrets found.")
        return 1 if lines and not a.fix else 0
    elif a.cmd == "guard":
        from . import guard
        if a.install:
            print(guard.install(m.root))
            return 0
        if a.staged:
            return guard.run_staged(m)
        print("usage: fieldbook guard --staged | --install")
        return 2
    elif a.cmd == "ask":
        r = m.ask(a.question, a.as_of, a.max_sources, as_dict=a.json)
        print(json.dumps(r, indent=1, ensure_ascii=False) if a.json else r)
    elif a.cmd == "consolidate":
        from . import consolidate
        out = consolidate.run(m, a.max, a.dry_run)
        print("\n".join(out) if out else "Nothing to consolidate.")
    elif a.cmd == "unmerge":
        from . import consolidate
        print(consolidate.unmerge(m, a.proposal))
    elif a.cmd == "facts":
        if a.action == "list":
            fs = sorted((e for e in m.graph.nodes.values() if e.kind == "fact"), key=lambda e: e.id)
            for e in fs:
                print(f"{e.id} [{e.status}] {e.valid_from} {e.title}")
            print(f"{len(fs)} fact(s)." if fs else "No facts yet.")
        else:
            print(m.facts_control(a.action))
    elif a.cmd == "savings":
        from . import savings
        s = savings.compute(m, a.days)
        print(json.dumps(s, indent=1) if a.json else savings.render(s))
    elif a.cmd == "graph-health":
        from . import graph_health
        h = graph_health.check(m)
        print(json.dumps(h, indent=1) if a.json else graph_health.render(h))
    elif a.cmd == "pages":
        from . import entity_pages
        if a.entity:
            print(entity_pages.propose(m, a.entity, force=a.force))
        else:
            out = entity_pages.refresh(m, a.limit)
            print("\n".join(out) if out else "All entity pages are up to date.")
    elif a.cmd == "confidence":
        from . import confidence
        e = m.store.get(a.id)
        print(confidence.explain(e, m.graph) if e else f"No entry {a.id}.")
    elif a.cmd == "timeline":
        from . import temporal
        print(temporal.render_timeline(m, a.entity))
    elif a.cmd == "stale":
        rows = m.stale_entries()
        print(m.stale_report())
        return 1 if rows else 0
    elif a.cmd == "match-error":
        text = sys.stdin.read() if a.file == "-" else ""
        print(m.match_error_text(text, "" if a.file == "-" else a.file))
    elif a.cmd == "export":
        print(m.export(_csv(a.kinds), a.fmt, a.entity or None, _csv(a.tags), a.preset, a.include_proposed))
    elif a.cmd == "extract":
        text = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
        source = {"doc": a.doc, **({"page": a.page} if a.page else {})} if a.doc else None
        print(m.extract(text, a.save, source))
    elif a.cmd == "review":
        return _review(m, a.limit, a.list)
    elif a.cmd == "stats":
        print(m.observer_status_text())
    elif a.cmd == "observe":
        return _observe(m, a)
    elif a.cmd == "eval":
        return _eval(m, a)
    return 0


def _forget(m, a) -> int:
    from . import forget
    if sum(bool(x) for x in (a.id, a.entity, a.session)) != 1:
        print("usage: fieldbook forget ID | --entity E | --session S [--yes]")
        return 2
    if not a.yes:
        if a.session:
            print(f"Would delete captured messages, journals, proposals and usage of session {a.session}.")
        else:
            target = a.entity or a.id
            e = m.store.get(target) if not a.entity else m.store.get(m.graph.resolve(target) or target)
            if e is None:
                print(f"No entry {target}.")
                return 1
            extra = ""
            if a.entity:
                g = m.graph
                only = [n.id for n in g.nodes.values() if n.kind != "entity" and
                        {g.resolve(ln.get("to", "")) for ln in n.links if ln.get("rel") == "applies_to"} == {e.id}]
                extra = f" and {', '.join(only)}" if only else ""
            print(f"Would forget {e.id} ({e.title}){extra}.")
        print("Run again with --yes to do it.")
        return 0
    if a.session:
        r = forget.forget_session(m, a.session, a.reason)
    elif a.entity:
        r = forget.forget_entity(m, a.entity, a.reason)
    else:
        r = forget.forget_entry(m, a.id, a.reason)
    print(forget.render(r))
    return 1 if r.get("error") else 0


def _bench(a) -> int:
    import subprocess
    from . import bench
    here = Path(__file__).resolve().parent.parent / "bench" / "retrieval"
    if a.bench == "knowledge":
        from . import bench_knowledge as bk
        res = bk.run(_csv(a.arms), a.split, _csv(a.project) or None)
        if a.json:
            print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1))
        else:
            print(bk.render(res))
        if a.save:
            bk.save(res, a.label)
        return 0
    if a.bench == "longmem":
        from . import bench_longmem as bl
        if a.action == "fetch":
            names = _csv(a.dataset) or list(bl.DATASETS)
            for n in names:
                bl.fetch(n)
            return 0
        model = a.model
        res = bl.run(a.dataset or "longmemeval-s", a.mode, _csv(a.arms), a.sample, a.budget, a.qa, _csv(a.qa_arms), model,
                     a.judge_model, a.max_calls, a.qa_tokens, a.seed, log=lambda s: print(s, file=sys.stderr),
                     links=a.links, plan_calls=a.plan_calls, plan_model=a.plan_model, base_url=a.base_url,
                     workers=a.workers, min_interval=a.min_interval)
        if a.json:
            print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1))
        else:
            print(bl.render(res))
        if a.save:
            print(f"Saved; per-question rows in {bl.save(res, a.label)}", file=sys.stderr)
        return 0
    if a.bench == "scale":
        from . import bench_scale
        rows = bench_scale.run([int(x) for x in _csv(a.sizes)], Path(a.keep) if a.keep else None)
        if a.json:
            print(json.dumps(rows, indent=1))
        else:
            print(bench_scale.render(rows))
        if a.save:
            import datetime as _dt
            with open(here / "RESULTS.md", "a", encoding="utf-8", newline="\n") as fh:
                fh.write(f"\n### Scale benchmark — {_dt.date.today().isoformat()}\n\n"
                         + bench_scale.render(rows) + "\n")
        return 0
    if a.bench != "retrieval":
        print("usage: fieldbook bench retrieval|scale …")
        return 2
    vault = Path(a.vault) if a.vault else here / "vault"
    if not a.vault and not (vault / ".agent-memory").exists():
        subprocess.run([sys.executable, str(here / "make_vault.py")], check=True)
    qpath = Path(a.questions) if a.questions else (vault / "questions.toml" if (vault / "questions.toml").exists()
                                                   else here / "questions.toml")
    from .core import Memory
    m = Memory(vault)
    res = bench.run(m, bench.load_questions(qpath), a.reranker, a.budget)
    if a.json:
        print(json.dumps(res, indent=1, default=str))
    else:
        print(bench.render(res, a.label))
        prev = bench.history(here / "history.jsonl")
        if prev:
            p = prev[-1]
            print(f"vs last saved ({p.get('label') or p['when']}): recall {res['recall'] - p['recall']:+.2f}, "
                  f"precision {res['precision'] - p['precision']:+.2f}, MRR {res['mrr'] - p['mrr']:+.2f}, "
                  f"empty-correct {res['empty_correct'] - p['empty_correct']:+.2f}")
    if a.save:
        bench.append_history(res, here / "history.jsonl", a.label)
        with open(here / "RESULTS.md", "a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n" + bench.render(res, a.label) + "\n")
    return 0


def _review(m, limit: int, list_only: bool) -> int:
    from .observer.metrics import REJECT_REASONS
    from .observer.proposals import review_text
    if list_only or not sys.stdin.isatty():
        print(review_text(m, limit))
        return 0
    from .observer.proposals import order_key
    m.proposals.expire()
    ps = sorted(m.proposals.list("open"), key=order_key)[:limit]
    if not ps:
        print("No open proposals.")
        return 0
    for i, p in enumerate(ps, 1):
        text = review_text_one(m, p)
        print(f"\n[{i}/{len(ps)}] {text}")
        while True:
            ans = input("[a]ccept / [r]eject / [e]dit title+statement / [s]kip / [q]uit > ").strip().lower()
            if ans in ("a", "accept"):
                print(m.review_decide(p.id, "accept"))
            elif ans in ("r", "reject"):
                for j, r in enumerate(REJECT_REASONS, 1):
                    print(f"  {j}. {r}")
                k = input("reason [1-6] > ").strip()
                reason = REJECT_REASONS[int(k) - 1] if k.isdigit() and 1 <= int(k) <= 6 else "other"
                print(m.review_decide(p.id, "reject", reason))
            elif ans in ("e", "edit"):
                t = input(f"title [{p.title}] > ").strip() or p.title
                st = input("statement [keep] > ").strip() or p.statement
                print(m.review_decide(p.id, "edit_accept", edits={"title": t, "statement": st}))
            elif ans in ("s", "skip", ""):
                pass
            elif ans in ("q", "quit"):
                return 0
            else:
                continue
            break
    return 0


def review_text_one(m, p) -> str:
    from .observer.proposals import HANDLERS, render_evidence
    h = HANDLERS.get(p.action)
    if h is not None and h.get("render"):
        return "\n".join([f"{p.id} · {p.action} {p.kind} · score {p.score:.2f}"] + h["render"](m, p))
    lines = [f"{p.id} · {p.action} {p.kind} · score {p.score:.2f}", f"{p.title}: {p.statement}"]
    if p.rationale:
        lines.append(f"Rationale: {p.rationale}")
    if p.target:
        t = m.store.get(p.target)
        if t:
            lines.append(f"Target {t.id}: {t.title} — {t.summary()}")
    if p.note:
        lines.append(f"Note: {p.note}")
    lines.append(render_evidence(p.evidence))
    return "\n".join(lines)


def _observe(m, a) -> int:
    from .observer.worker import Worker
    if a.status:
        print(m.observer_status_text())
        return 0
    sessions = [a.session] if a.session else (m.inbox.pending() if a.catch_up else [])
    if not sessions:
        print("Nothing to process (use --catch-up or --session ID).")
        return 0
    w = Worker(m, backoff=1.0)
    for s_ in sessions:
        w.submit(s_, "catch-up" if a.catch_up else "manual")
    for r in w.drain():
        print(json.dumps(r, ensure_ascii=False, default=str))
    return 0


def _eval(m, a) -> int:
    import os
    from .llm import LLM
    from .observer import eval as ev
    if a.model:
        os.environ["MEMORY_OBSERVER_MODEL"] = a.model
    if a.base_url:
        os.environ["MEMORY_OBSERVER_BASE_URL"] = a.base_url
    if a.judge_model:
        os.environ["MEMORY_VERIFY_MODEL"] = a.judge_model
    obs = LLM.for_task("observer", m.cfg.models)
    judge = LLM.for_task("verify", m.cfg.models)
    if not obs.can_chat:
        print("No observer model: pass --model (and --base-url) or configure [models.observer].")
        return 2
    fx = Path(a.fixtures) if a.fixtures else Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "observer"
    if not fx.is_dir():
        print(f"No fixtures in {fx}.")
        return 2
    res = ev.run(fx, obs, judge)
    print(json.dumps(res, indent=1, default=str) if a.json else ev.render(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
