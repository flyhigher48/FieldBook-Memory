"""Forgetting and retention.

  fieldbook forget ID              the entry, links to it, its usage counts, open
                                   proposals about it
  fieldbook forget --entity E      the entity and the entries that are only about it
  fieldbook forget --session S     the captured messages, journals and proposals of
                                   one OpenCode session, and its usage events

Each forget writes a tombstone to .agent-memory/tombstones.jsonl: hashes only (id,
normalised title, session), never the forgotten text. The observer drops candidates
whose title matches a tombstone and never captures a forgotten session again.
Git history still holds committed files: forget tells you which paths to purge.

Retention (`[retention]`, run by the daemon's maintenance):
  inbox_days     captured messages already journaled and extracted
  journal_days   session journals are deleted after this many days
  rejected_days  rejected proposals (kept for negatives/metrics) are deleted
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import time
from pathlib import Path

from .store import _locked, now


def _h(text: str) -> str:
    return hashlib.sha1(" ".join(re.findall(r"[a-z0-9]+", text.lower())).encode()).hexdigest()[:16]


class Tombstones:
    def __init__(self, mem_dir: Path):
        self.path = mem_dir / "tombstones.jsonl"
        self._sig = None
        self._rows: list[dict] = []

    def rows(self) -> list[dict]:
        try:
            st = self.path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return []
        if sig != self._sig:
            out = []
            for ln in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    continue
            self._rows, self._sig = out, sig
        return self._rows

    def add(self, what: str, ident: str = "", title: str = "", reason: str = "") -> None:
        row = {"what": what, "id": ident, "when": now()}
        if title:
            row["title"] = _h(title)
        if reason:
            row["reason"] = reason[:200]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _locked(self.path.parent):
            with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(row) + "\n")

    def titles(self) -> set[str]:
        return {r["title"] for r in self.rows() if r.get("title")}

    def sessions(self) -> set[str]:
        return {r["id"] for r in self.rows() if r.get("what") == "session"}

    def title_forgotten(self, title: str) -> bool:
        return bool(title) and _h(title) in self.titles()

    def session_forgotten(self, session: str) -> bool:
        return bool(session) and session in self.sessions()


def _drop_embeddings(mem) -> None:
    from . import vectors
    (mem.store.mem_dir / ".cache" / "embeddings.json").unlink(missing_ok=True)      # v0.4 cache
    vectors.drop(mem.store.mem_dir / ".cache" / "index.sqlite")


def _close_proposals(mem, pred, reason: str) -> list[str]:
    out = []
    for p in mem.proposals.list("open"):
        if pred(p):
            mem.proposals.remove(p)
            out.append(p.id)
    return out


def _cites(p, ids: set[str]) -> bool:
    if p.target in ids or any(ln.get("to") in ids for ln in p.links):
        return True
    return any(i in str(e.get("quote", "")) for e in p.evidence for i in ids)


def forget_entry(mem, entry_id: str, reason: str = "", tombstone: bool = True) -> dict:
    e = mem.store.get(entry_id)
    if e is None:
        return {"error": f"No entry {entry_id}."}
    eid, paths = e.id, [str(e.path)]
    unlinked = []
    for o in mem.store.all():
        if o.id == eid or o.vault:
            continue
        changed = False
        keep = [ln for ln in o.links if (mem.graph.resolve(ln.get("to", "")) or ln.get("to")) != eid]
        if len(keep) != len(o.links):
            o.links, changed = keep, True
        if o.supersedes == eid:
            o.supersedes, changed = "", True
        if o.superseded_by == eid:
            o.superseded_by, changed = "", True
        if changed:
            mem.store.save(o)
            unlinked.append(o.id)
    mem.store.delete(e)
    mem.usage.forget({eid})
    closed = _close_proposals(mem, lambda p: _cites(p, {eid}), "forgotten")
    _drop_embeddings(mem)
    if tombstone:
        Tombstones(mem.store.mem_dir).add("entry", eid, e.title, reason)
    return {"forgotten": [eid], "unlinked": unlinked, "proposals_closed": closed, "paths": paths}


def forget_entity(mem, entity_id: str, reason: str = "") -> dict:
    g = mem.graph
    eid = g.resolve(entity_id)
    if not eid:
        from .planner import matcher
        found = matcher(g).find(entity_id)
        eid = found[0] if len(found) == 1 else ""
    e = g.nodes.get(eid) if eid else None
    if e is None or e.kind != "entity":
        return {"error": f"No entity {entity_id}."}
    only = []
    for n in g.nodes.values():
        if n.kind == "entity" or n.id == eid:
            continue
        about = {g.resolve(ln.get("to", "")) for ln in n.links if ln.get("rel") == "applies_to"}
        if about and about <= {eid}:
            only.append(n.id)
    out = {"forgotten": [], "unlinked": [], "proposals_closed": [], "paths": []}
    for i in only + [eid]:
        r = forget_entry(mem, i, reason)
        for k in out:
            out[k] += r.get(k, [])
    return out


def forget_session(mem, session: str, reason: str = "") -> dict:
    from .observer.journal import short_id
    ib = mem.inbox
    out = {"forgotten": [], "proposals_closed": [], "paths": [], "inbox": False}
    roots = {session} | {s for s, c in ib.cursors().items() if c.get("root") == session}
    for s in roots:
        p = ib.path(s)
        if p.exists():
            out["paths"].append(str(p))
            out["inbox"] = True
        ib.drop(s)
    tags = {short_id(r) for r in roots}
    for e in list(mem.store.all()):
        if e.kind == "journal" and any(e.id.endswith("-" + t) for t in tags):
            r = forget_entry(mem, e.id, reason, tombstone=False)
            out["forgotten"] += r.get("forgotten", [])
            out["paths"] += r.get("paths", [])
    sess = lambda p: (p.source or {}).get("session") in roots or any(
        ev.get("session") in roots for ev in p.evidence)
    out["proposals_closed"] = _close_proposals(mem, sess, "forgotten")
    for st in ("rejected", "archived"):
        for p in mem.proposals.list(st):
            if sess(p):
                mem.proposals.remove(p)
    for s in roots:
        mem.usage.forget(session=s)
    ts = Tombstones(mem.store.mem_dir)
    for s in roots:
        ts.add("session", s, reason=reason)
    return out


def render(r: dict) -> str:
    if r.get("error"):
        return r["error"]
    lines = []
    if r.get("forgotten"):
        lines.append("Forgotten: " + ", ".join(r["forgotten"]))
    if r.get("inbox"):
        lines.append("Captured session messages deleted.")
    if r.get("unlinked"):
        lines.append("Links removed from: " + ", ".join(r["unlinked"]))
    if r.get("proposals_closed"):
        lines.append("Proposals removed: " + ", ".join(r["proposals_closed"]))
    paths = [p for p in r.get("paths", []) if ".inbox" not in p]
    if paths:
        lines.append("If these files were committed, purge them from git history too "
                     "(e.g. git filter-repo --invert-paths --path <file>):")
        lines += [f"  {p}" for p in paths]
    return "\n".join(lines) or "Nothing to forget."


# ---- retention ------------------------------------------------------------------------------
def _age_days(stamp: str) -> float:
    try:
        t = dt.datetime.fromisoformat(stamp)
        if t.tzinfo is None:
            t = t.astimezone()
        return (dt.datetime.now().astimezone() - t).total_seconds() / 86400
    except (TypeError, ValueError):
        return 0.0


def sweep(mem) -> dict:
    r = mem.cfg.retention
    out = {"journals": 0, "rejected": 0}
    try:
        out.update(mem.inbox.sweep(r.inbox_days))
    except Exception:
        pass
    for e in list(mem.store.all()):
        if e.kind == "journal" and not e.vault and _age_days(e.updated or e.created) > r.journal_days:
            mem.store.delete(e)
            out["journals"] += 1
    for p in mem.proposals.list("rejected"):
        if _age_days(p.decided or p.created) > r.rejected_days:
            mem.proposals.remove(p)
            out["rejected"] += 1
    out["at"] = time.time()
    return out
