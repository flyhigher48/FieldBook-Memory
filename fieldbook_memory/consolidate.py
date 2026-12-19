"""Consolidation: a weekly pass that proposes tidy-ups. Nothing changes until a
reviewer accepts the proposal.

  flag_conflict    two reviewed entries about the same thing state different numbers
                   → accept adds a `contradicts` link (both then warn in packs)
  merge            near-duplicate entries of one kind (or lessons with the same
                   signature and fix) → accept folds them into the oldest one; the
                   others become superseded. Reversible: `fieldbook unmerge PR-…`
  promote          ≥3 lessons with the same signature or fix → a practice that
                   derives from them
  deprecate        injected ≥20 times, never used, older than 90 days, low confidence
  archive_entity   an entity with no reviewed links for 60 days
  relink           a dangling link whose target now exists under a close name
  link_orphan      an entry with no links at all → links to the entities its text
                   names, or to similar entries (graph_health.py)

At most `[consolidation] max_proposals` (10) per run, ranked conflicts > merges >
promotions > deprecations > archives > relinks. A rejected suggestion is not made
again for 90 days.
"""
from __future__ import annotations

import datetime as dt
import difflib
import json
import re
from pathlib import Path

from . import confidence, lessons, temporal
from .observer.metrics import atomic_write
from .observer.proposals import Proposal, register_action
from .search import title_overlap
from .store import now

RANK = {"flag_conflict": 0, "merge": 1, "promote": 2, "deprecate": 3, "archive_entity": 4, "relink": 5,
        "link_orphan": 6}
MERGE_OVERLAP = 0.7
CONFLICT_OVERLAP = 0.4
PROMOTE_MIN = 3
DEPRECATE_INJECTED = 20
DEPRECATE_AGE_DAYS = 90
DEPRECATE_CONF = 0.4
ARCHIVE_DAYS = 60
REJECT_MEMORY_DAYS = 90
NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")
CONTENT_KINDS = ("decision", "assumption", "practice", "lesson", "verification")


def _dir(mem) -> Path:
    return mem.store.mem_dir / "consolidation"


def _state_path(mem) -> Path:
    return _dir(mem) / "state.json"


def state(mem) -> dict:
    try:
        return json.loads(_state_path(mem).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def due(mem) -> bool:
    c = mem.cfg.consolidation
    if not c.enabled:
        return False
    last = state(mem).get("last_run", "")
    try:
        return (dt.date.today() - dt.date.fromisoformat(last[:10])).days >= c.every_days
    except ValueError:
        return True


def _age_days(stamp: str) -> int:
    try:
        return (dt.date.today() - dt.date.fromisoformat((stamp or "")[:10])).days
    except ValueError:
        return 0


def _key(action: str, ids) -> str:
    return f"{action}:{','.join(sorted(ids))}"


def _known_keys(mem) -> set[str]:
    keys = {(p.source or {}).get("key", "") for p in mem.proposals.list("open")}
    for p in mem.proposals.list("rejected"):
        if _age_days(p.decided or p.created) < REJECT_MEMORY_DAYS:
            keys.add((p.source or {}).get("key", ""))
    return keys


def _targets(e, rel="applies_to") -> set[str]:
    return {ln.get("to", "") for ln in e.links if ln.get("rel") == rel and ln.get("status") != "proposed"}


def _linked(g, a: str, b: str) -> bool:
    return any(nb == b for _e, nb, _d in g.edges(a))


def _nums(text: str) -> set[str]:
    return set(NUM.findall(text))


# ---- candidate finders --------------------------------------------------------------------
def find(mem) -> list[dict]:
    g = mem.graph
    acc = [e for e in g.nodes.values() if e.status == "accepted" and e.kind in CONTENT_KINDS and not e.vault]
    out: list[dict] = []
    merged_pairs: set[frozenset] = set()

    # merges: same kind, near-identical titles (or lessons sharing a signature and fix)
    by_kind: dict[str, list] = {}
    for e in acc:
        by_kind.setdefault(e.kind, []).append(e)
    groups: dict[str, set[str]] = {}
    for kind, es in by_kind.items():
        es = sorted(es, key=lambda e: (e.created, e.id))
        for i, a in enumerate(es):
            for b in es[i + 1:]:
                same = title_overlap(a.title, b.title) >= MERGE_OVERLAP
                na, nb = _nums(a.title + " " + a.summary(400)), _nums(b.title + " " + b.summary(400))
                if same and na and nb and na != nb:
                    same = False                  # same subject, different numbers: a conflict, not a copy
                if kind == "lesson" and not same:
                    shared = {lessons.normalize(s) for s in a.signatures} & {lessons.normalize(s) for s in b.signatures}
                    same = bool(shared) and title_overlap(a.section("Fix"), b.section("Fix")) >= 0.5
                if same and not _linked(g, a.id, b.id):
                    keep = next((k for k, v in groups.items() if a.id in v or a.id == k), a.id)
                    groups.setdefault(keep, set()).add(b.id)
                    merged_pairs.add(frozenset((a.id, b.id)))
    for keep, others in groups.items():
        others.discard(keep)
        if others:
            ids = sorted(others)
            out.append({"action": "merge", "target": keep, "ids": ids, "kind": g.nodes[keep].kind,
                        "title": f"Merge {', '.join(ids)} into {keep}",
                        "statement": f"{keep} “{g.nodes[keep].title}” absorbs "
                                     + "; ".join(f"{i} “{g.nodes[i].title}”" for i in ids),
                        "score": 0.8})

    # conflicts: same kind, same subject entity, related titles, different numbers
    for kind in ("decision", "assumption", "practice"):
        es = by_kind.get(kind, [])
        for i, a in enumerate(es):
            for b in es[i + 1:]:
                if frozenset((a.id, b.id)) in merged_pairs or _linked(g, a.id, b.id):
                    continue
                if not (_targets(a) & _targets(b)):
                    continue
                if title_overlap(a.title, b.title) < CONFLICT_OVERLAP:
                    continue
                na, nb = _nums(a.summary(400)), _nums(b.summary(400))
                if na and nb and na != nb:
                    out.append({"action": "flag_conflict", "target": a.id, "ids": [b.id], "kind": kind,
                                "title": f"{a.id} and {b.id} disagree",
                                "statement": f"{a.id}: {a.summary(200)}\n{b.id}: {b.summary(200)}",
                                "score": 0.9})

    # promotions: ≥3 lessons with the same signature (or the same fix)
    practices_from = {ln.get("to") for p in g.nodes.values() if p.kind == "practice" and p.status == "accepted"
                      for ln in p.links if ln.get("rel") == "derived_from"}
    by_sig: dict[str, set[str]] = {}
    for e in by_kind.get("lesson", []):
        for s in e.signatures:
            by_sig.setdefault(lessons.normalize(s) or s, set()).add(e.id)
    fixes = [(e.id, " ".join(e.section("Fix").split())) for e in by_kind.get("lesson", []) if e.section("Fix")]
    for i, (eid, fx) in enumerate(fixes):
        grp = {eid} | {o for o, ofx in fixes if o != eid and title_overlap(fx, ofx) >= 0.6}
        if len(grp) >= PROMOTE_MIN:
            by_sig.setdefault("fix: " + fx[:80], set()).update(grp)
    seen_groups: set[frozenset] = set()
    for sig, ids in sorted(by_sig.items(), key=lambda kv: -len(kv[1])):
        fs = frozenset(ids)
        if len(ids) < PROMOTE_MIN or fs in seen_groups or ids <= practices_from:
            continue
        seen_groups.add(fs)
        ls = [g.nodes[i] for i in sorted(ids)]
        fix_counts: dict[str, int] = {}
        for le in ls:
            f = " ".join(le.section("Fix").split())
            if f:
                fix_counts[f] = fix_counts.get(f, 0) + 1
        fix = max(fix_counts, key=fix_counts.get) if fix_counts else ""
        what = sig[5:] if sig.startswith("fix: ") else sig
        rule = (f"When {what} appears: {fix}" if fix else f"Check for {what} before submitting.")
        out.append({"action": "promote", "target": "", "ids": sorted(ids), "kind": "practice",
                    "title": f"Practice: {what[:70]}", "statement": rule,
                    "rationale": f"Learned {len(ids)} times: {', '.join(sorted(ids))}.", "score": 0.7})

    # deprecations: injected a lot, never used, old, low confidence
    summary = mem.usage.summary()["ids"]
    for e in acc:
        c = summary.get(e.id) or {}
        if int(c.get("injected", 0)) >= DEPRECATE_INJECTED and int(c.get("used", 0)) == 0 \
                and _age_days(e.created) > DEPRECATE_AGE_DAYS:
            conf = confidence.score(e, g)
            if conf < DEPRECATE_CONF:
                out.append({"action": "deprecate", "target": e.id, "ids": [], "kind": e.kind,
                            "title": f"Deprecate {e.id}",
                            "statement": f"{e.id} “{e.title}” was injected {c.get('injected')} times and never "
                                         f"used; confidence {conf:.2f}.", "score": 0.5})

    # archive entities: nothing reviewed links to them for 60 days
    for e in g.nodes.values():
        if e.kind != "entity" or e.status != "accepted" or e.vault:
            continue
        live = any(not ed.proposed and g.nodes.get(nb) is not None and g.nodes[nb].status == "accepted"
                   and g.nodes[nb].kind != "entity" for ed, nb, _d in g.edges(e.id))
        if not live and _age_days(e.updated or e.created) > ARCHIVE_DAYS:
            out.append({"action": "archive_entity", "target": e.id, "ids": [], "kind": "entity",
                        "title": f"Archive {e.id}", "statement": f"No reviewed entry has linked to {e.id} "
                                                                 f"for {ARCHIVE_DAYS}+ days.", "score": 0.4})

    # relinks: dangling links with a close match
    names = {}
    for n in g.nodes.values():
        if n.status != "proposed":
            names[n.id.lower()] = n.id
            names[n.title.lower()] = n.id
            if n.path:
                names[n.path.stem.lower()] = n.id
    for src, rel, raw in g.dangling:
        m = difflib.get_close_matches(raw.lower().strip("[] "), list(names), n=1, cutoff=0.8)
        if m and names[m[0]] != src:
            to = names[m[0]]
            out.append({"action": "relink", "target": src, "ids": [to], "kind": "link",
                        "title": f"Relink {src} {rel} → {to}", "statement": f"{src}: {rel} {raw!r} → {to}",
                        "from": raw, "rel": rel, "score": 0.3})

    # orphans: entries with no links at all
    from . import graph_health
    n = 0
    for eid in graph_health.check(mem)["orphans"]:
        if n >= graph_health.ORPHAN_PROPOSALS:
            break
        sug = graph_health.suggest_links(mem, eid)
        if not sug:
            continue
        n += 1
        out.append({"action": "link_orphan", "target": eid, "ids": [s["to"] for s in sug], "kind": "link",
                    "title": f"Link {eid} to {', '.join(s['to'] for s in sug)}",
                    "statement": f"{eid} “{g.nodes[eid].title}” has no links. Add:\n"
                                 + "\n".join(f"- {s['rel']} {s['to']} ({s['why']})" for s in sug),
                    "links_to_add": sug, "score": 0.25})
    return out


def run(mem, max_n: int | None = None, dry_run: bool = False) -> list[str]:
    cap = mem.cfg.consolidation.max_proposals if max_n is None else max_n
    known = _known_keys(mem)
    cands = []
    for c in find(mem):
        ids = [c["target"], *c["ids"]] if c["target"] else c["ids"]
        c["key"] = _key(c["action"], [i for i in ids if i])
        if c["key"] not in known:
            known.add(c["key"])
            cands.append(c)
    cands.sort(key=lambda c: (RANK[c["action"]], -c["score"], c["key"]))
    out = []
    for c in cands[:cap]:
        if dry_run:
            out.append(f"would propose {c['action']}: {c['title']}")
            continue
        src = {"key": c["key"], "ids": c["ids"], "origin": "consolidation"}
        if c["action"] == "relink":
            src.update({"from": c["from"], "rel": c["rel"]})
        if c["action"] == "link_orphan":
            src["links"] = [{"rel": s["rel"], "to": s["to"]} for s in c["links_to_add"]]
        p = Proposal(id="", action=c["action"], kind=c["kind"], target=c["target"], title=c["title"],
                     statement=c["statement"], rationale=c.get("rationale", ""), score=c["score"], source=src,
                     links=[{"rel": "derived_from", "to": i} for i in c["ids"]] if c["action"] == "promote" else [])
        p = mem.proposals.create(p, ttl_days=30)
        out.append(f"{p.id} {c['action']}: {c['title']}")
    if not dry_run:
        _dir(mem).mkdir(parents=True, exist_ok=True)
        atomic_write(_state_path(mem), json.dumps({"last_run": now(), "proposed": len(out)}, indent=1))
    return out


# ---- accept handlers ----------------------------------------------------------------------
def _snapshot(mem, pid: str, ids: list[str]) -> None:
    files = {}
    for i in ids:
        e = mem.store.get(i)
        if e and e.path:
            files[e.path.relative_to(mem.store.mem_dir).as_posix()] = e.path.read_text(encoding="utf-8")
    d = _dir(mem) / "snapshots"
    d.mkdir(parents=True, exist_ok=True)
    atomic_write(d / f"{pid}.json", json.dumps({"pid": pid, "when": now(), "files": files}, indent=1))


def unmerge(mem, pid: str) -> str:
    path = _dir(mem) / "snapshots" / f"{pid.strip().upper()}.json"
    try:
        snap = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return f"No merge snapshot for {pid}."
    for rel, text in snap["files"].items():
        atomic_write(mem.store.mem_dir / rel, text)
    path.rename(path.with_suffix(".undone.json"))
    return f"Restored {len(snap['files'])} file(s) from before {pid}."


def _accept_merge(mem, p: Proposal) -> str:
    keep = mem.store.get(p.target)
    others = [mem.store.get(i) for i in (p.source or {}).get("ids", [])]
    others = [o for o in others if o is not None and o.status == "accepted"]
    if keep is None or not others:
        return "Not accepted: the entries to merge changed since the proposal."
    _snapshot(mem, p.id, [keep.id] + [o.id for o in others])
    have = {(ln.get("rel"), ln.get("to")) for ln in keep.links}
    for o in others:
        keep.body = keep.body.rstrip() + f"\n\n## Merged from {o.id}\n\n" + re.sub(
            r"^## ", "### ", o.body.strip(), flags=re.M)
        for ln in o.links:
            k = (ln.get("rel"), ln.get("to"))
            if k not in have and ln.get("to") != keep.id and ln.get("rel") != "supersedes":
                keep.links.append(dict(ln))
                have.add(k)
        keep.signatures = list(dict.fromkeys(keep.signatures + o.signatures))
        keep.evidence = keep.evidence + [x for x in o.evidence if x not in keep.evidence]
        keep.tags = list(dict.fromkeys(keep.tags + o.tags))
    mem.store.save(keep)
    for o in others:
        mem.set_status(o.id, "superseded", superseded_by=keep.id)
    return (f"Merged {', '.join(o.id for o in others)} into {keep.id}. "
            f"Undo with `fieldbook unmerge {p.id}`.")


def _accept_conflict(mem, p: Proposal) -> str:
    other = ((p.source or {}).get("ids") or [""])[0]
    msg = mem.link(p.target, "contradicts", other, note="flagged by consolidation")
    return msg if msg.startswith("Linked") else f"Not accepted: {msg}"


def _accept_promote(mem, p: Proposal) -> str:
    links, errs = mem._build_links("accepted", p.links)
    if errs:
        return "Not accepted: " + "; ".join(errs)
    msg = mem._record("practice", p.title.removeprefix("Practice: ").strip() or p.title,
                      [("Rule", p.statement), ("Why", p.rationale)], ["consolidated"], "accepted", "", True,
                      links, origin="consolidation")
    return msg if msg.startswith("Saved") else f"Not accepted: {msg}"


def _accept_deprecate(mem, p: Proposal) -> str:
    return mem.set_status(p.target, "deprecated")


def _accept_archive(mem, p: Proposal) -> str:
    return mem.set_status(p.target, "deprecated").replace("deprecated", "archived (deprecated)")


def _accept_relink(mem, p: Proposal) -> str:
    e = mem.store.get(p.target)
    s = p.source or {}
    to = (s.get("ids") or [""])[0]
    if e is None or not to:
        return "Not accepted: entry or target missing."
    n = 0
    for ln in e.links:
        if ln.get("to") == s.get("from") and ln.get("rel") == s.get("rel"):
            ln["to"] = to
            n += 1
    if not n:
        return "Not accepted: the dangling link is gone."
    mem.store.save(e)
    return f"Relinked {e.id} {s.get('rel')} → {to}."


def _accept_link_orphan(mem, p: Proposal) -> str:
    e = mem.store.get(p.target)
    if e is None:
        return "Not accepted: the entry no longer exists."
    done = []
    for ln in (p.source or {}).get("links") or []:
        r = mem.link(e.id, ln["rel"], ln["to"])
        if r.startswith("Linked"):
            done.append(f"{ln['rel']} {ln['to']}")
    return f"Linked {e.id}: {', '.join(done)}." if done else "Not accepted: no link could be added."


def _render(mem, p: Proposal) -> list[str]:
    out = [f"**{p.title}**", p.statement]
    if p.rationale:
        out.append(p.rationale)
    if p.action == "merge":
        out.append(f"Reversible: `fieldbook unmerge {p.id}` after accepting.")
    return out


register_action("flag_conflict", _accept_conflict, _render, order=0)
register_action("merge", _accept_merge, _render, order=1)
register_action("promote", _accept_promote, _render, order=3)
register_action("deprecate", _accept_deprecate, _render, order=5)
register_action("archive_entity", _accept_archive, _render, order=8)
register_action("relink", _accept_relink, _render, order=8)
register_action("link_orphan", _accept_link_orphan, _render, order=9)
