"""Entity pages: a short, reviewed summary of what memory says about an entity.

The page lives in the entity's own file, between markers:

    <!-- entity-summary:begin hash=3f2a9c01d4e5 generated=2026-12-08 model=llama3.1-8b level=internal -->
    - Meshed with C3D10M in the fillet region [D-0002]
    - Mesh converged: peak von Mises change 1.5 % (criterion <2%) [V-0001]
    <!-- entity-summary:end -->

Rules:
  * every bullet cites at least one accepted 1-hop neighbour by [ID], and only those;
  * every number in a bullet occurs in the entries it cites;
  * bullets that fail are dropped (and listed in the proposal note);
  * a page is never written directly: it is an `entity_summary` proposal, reviewed
    like any other, with a diff against the current page;
  * hash = digest of the neighbours' ids and update times: a changed neighbourhood
    makes the page stale and the refresh job proposes a new one;
  * level = the strictest classification among the cited entries.

Drafting uses the `draft` model when one is configured, else a deterministic
one-bullet-per-entry page.
"""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import re

from .observer.proposals import Proposal, register_action
from .store import Entry

BEGIN = re.compile(r"<!-- entity-summary:begin([^>]*)-->\n?(.*?)\n?<!-- entity-summary:end -->", re.S)
CITE = re.compile(r"\[((?:[A-Z]{2,8}:)?G?[A-Z]{1,2}-\d{3,})\]")
NUM = re.compile(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?(?![\w])")
KIND_ORDER = ("decision", "assumption", "verification", "lesson", "practice")
MIN_NEIGHBOURS = 2
MAX_BULLETS = 12
PACK_BULLETS = 3


# ---- reading ------------------------------------------------------------------------------
def parse(e: Entry) -> tuple[dict, list[str]] | None:
    """(attrs, bullets) of the entity's page, or None."""
    m = BEGIN.search(e.body or "")
    if not m:
        return None
    attrs = dict(re.findall(r"(\w+)=(\S+)", m.group(1)))
    bullets = [ln.strip() for ln in m.group(2).splitlines() if ln.strip().startswith("- ")]
    return attrs, bullets


def pack_text(e: Entry) -> str:
    """One compact line for context packs; "" without a page."""
    got = parse(e)
    if not got:
        return ""
    _, bullets = got
    parts = [b[2:].strip() for b in bullets[:PACK_BULLETS]]
    text = "; ".join(parts)
    if len(text) > 320:
        text = text[:319] + "…"
    more = f" (+{len(bullets) - PACK_BULLETS} more: memory_get {e.id})" if len(bullets) > PACK_BULLETS else ""
    return f"- {e.id}: {text}{more}"


def neighbours(graph, eid: str) -> list[Entry]:
    out: dict[str, Entry] = {}
    for edge, nb, _d in graph.edges(eid):
        if edge.proposed or edge.rel == "supersedes":
            continue
        nb = graph.latest(nb)
        n = graph.nodes.get(nb)
        if n is None or n.status != "accepted" or n.kind in ("entity", "journal", "fact"):
            continue
        out[nb] = n
    return sorted(out.values(), key=lambda n: (KIND_ORDER.index(n.kind) if n.kind in KIND_ORDER else 9, n.id))


def digest(nbs: list[Entry]) -> str:
    h = hashlib.sha1("\n".join(f"{n.id}:{n.updated or n.created}" for n in nbs).encode())
    return h.hexdigest()[:12]


def stale(graph, e: Entry) -> bool:
    got = parse(e)
    return bool(got) and got[0].get("hash") != digest(neighbours(graph, e.id))


# ---- drafting -----------------------------------------------------------------------------
def _source_text(n: Entry) -> str:
    q = " ".join(f"{x.get('name', '')} {x.get('value', '')} {x.get('unit', '')} {x.get('criterion', '')}"
                 for x in n.quantities if isinstance(x, dict))
    return f"{n.title}\n{n.body}\n{q}"


def _line(n: Entry) -> str:
    s = n.summary(140)
    if n.kind == "verification" and n.quantities:
        q = n.quantities[0]
        s = f"{q.get('name', '')}: {q.get('value', '')} {q.get('unit', '')}".strip() + (
            f" (criterion {q['criterion']})" if q.get("criterion") else "") + (
            " FAILED" if q.get("passed") is False else "")
    elif n.kind == "lesson" and n.section("Fix"):
        s = "fix: " + " ".join(n.section("Fix").split())[:140]
    text = n.title if not s or s == n.title else f"{n.title} — {s}"
    return f"- {n.kind.capitalize()}: {text} [{n.id}]"


DRAFT_SYSTEM = (
    "You write a short reference page about one engineering or software entity from reviewed memory "
    "entries. Write 3-10 markdown bullets ('- '), most important first: what was decided, assumed, "
    "verified and learned about it. Each bullet states one fact from the entries and ends with the [ID] "
    "of every entry it uses, e.g. [D-0002]. Use only the entries given; copy numbers exactly; no "
    "introduction, no headings.")


def draft(mem, entity: Entry, nbs: list[Entry], llm=None) -> tuple[list[str], str]:
    """(bullets, model name or 'deterministic')."""
    if llm is not None and getattr(llm, "can_chat", False):
        src = "\n\n".join(f"[{n.id}] ({n.kind}) {n.title}\n{' '.join(_source_text(n).split())[:700]}"
                          for n in nbs[:30])
        user = (f"Entity: {entity.title} ({entity.entity_type}); aliases: {', '.join(entity.aliases) or '—'}\n\n"
                f"Entries:\n{src}")
        try:
            text = llm.chat(DRAFT_SYSTEM, user, temperature=0.1, max_tokens=900)
            bullets = [ln.strip() for ln in text.splitlines() if ln.strip().startswith(("- ", "* "))]
            bullets = ["- " + b[2:].strip() for b in bullets]
            if bullets:
                return bullets[:MAX_BULLETS], llm.model or "llm"
        except Exception:
            pass
    return [_line(n) for n in nbs[:MAX_BULLETS]], "deterministic"


def _nums(text: str) -> set[float]:
    out = set()
    for m in NUM.finditer(text):
        try:
            out.add(round(float(m.group(0).replace(",", ".")), 9))
        except ValueError:
            pass
    return out


def check(bullets: list[str], nbs: list[Entry]) -> tuple[list[str], list[str]]:
    """(kept bullets, reasons for dropped ones)."""
    by_id = {n.id: n for n in nbs}
    kept, dropped = [], []
    for b in bullets:
        cites = CITE.findall(b)
        if not cites:
            dropped.append(f"no citation: {b}")
            continue
        bad = [c for c in cites if c not in by_id]
        if bad:
            dropped.append(f"cites {', '.join(bad)}, not a reviewed neighbour: {b}")
            continue
        text = CITE.sub(" ", b)
        src = _nums(" ".join(_source_text(by_id[c]) for c in cites))
        missing = [x for x in _nums(text) if x not in src]
        if missing:
            dropped.append(f"number {missing[0]:g} not in the cited entries: {b}")
            continue
        kept.append(b)
    return kept, dropped


# ---- proposing ----------------------------------------------------------------------------
def _open_for(mem, eid: str) -> Proposal | None:
    return next((p for p in mem.proposals.list("open") if p.action == "entity_summary" and p.target == eid), None)


def propose(mem, entity_id: str, llm=None, force: bool = False) -> str:
    g = mem.graph
    eid = g.resolve(entity_id)
    e = g.nodes.get(eid) if eid else None
    if e is None or e.kind != "entity":
        return f"No entity {entity_id}."
    nbs = neighbours(g, eid)
    if len(nbs) < MIN_NEIGHBOURS:
        return f"{eid} has {len(nbs)} reviewed neighbour(s); a page needs {MIN_NEIGHBOURS}."
    h = digest(nbs)
    cur = parse(e)
    if cur and cur[0].get("hash") == h and not force:
        return f"The page for {eid} is up to date."
    if _open_for(mem, eid) and not force:
        return f"A page for {eid} is already waiting for review."
    if llm is None:
        try:
            llm = mem.llm_for("draft")
        except Exception:
            llm = None
    bullets, model = draft(mem, e, nbs, llm)
    kept, dropped = check(bullets, nbs)
    if not kept:
        return f"No bullet for {eid} passed the checks ({len(dropped)} dropped)."
    cited = {c for b in kept for c in CITE.findall(b)}
    cl = mem.cfg.classification
    level = cl.max(*[n.level for n in nbs if n.id in cited])
    p = Proposal(id="", action="entity_summary", kind="entity_page", target=eid,
                 title=f"Entity page: {e.title}", statement="\n".join(kept),
                 score=min(1.0, 0.5 + 0.05 * len(kept)),
                 source={"hash": h, "model": model, "level": level, "generated": dt.date.today().isoformat()},
                 checks={"citations": "pass", "numbers": "pass" if not dropped else f"dropped {len(dropped)}"},
                 note="; ".join(dropped)[:1500])
    old = _open_for(mem, eid)
    if old is not None:
        mem.proposals.move(old, "archived", "replaced by a newer page")
    p = mem.proposals.create(p, ttl_days=30)
    return f"Proposed {p.id}: page for {eid} ({len(kept)} bullet(s), {model})."


def refresh(mem, limit: int = 5, llm=None) -> list[str]:
    """Propose pages for entities whose page is missing or stale (≥3 neighbours)."""
    g = mem.graph
    out = []
    open_targets = {p.target for p in mem.proposals.list("open") if p.action == "entity_summary"}
    cands = []
    for e in g.nodes.values():
        if e.kind != "entity" or e.status != "accepted" or e.id in open_targets:
            continue
        nbs = neighbours(g, e.id)
        if len(nbs) < 3:
            continue
        cur = parse(e)
        if cur and cur[0].get("hash") == digest(nbs):
            continue
        cands.append((len(nbs), e.id))
    for _, eid in sorted(cands, reverse=True)[:limit]:
        out.append(propose(mem, eid, llm))
    return out


def _block(p: Proposal) -> str:
    s = p.source or {}
    attrs = " ".join(f"{k}={s[k]}" for k in ("hash", "generated", "model", "level") if s.get(k))
    return f"<!-- entity-summary:begin {attrs} -->\n{p.statement.strip()}\n<!-- entity-summary:end -->"


def accept(mem, p: Proposal) -> str:
    e = mem.store.get(p.target)
    if e is None or e.kind != "entity":
        return f"Not accepted: entity {p.target} no longer exists."
    nbs = {n.id for n in neighbours(mem.graph, e.id)}
    lines = [ln for ln in p.statement.splitlines() if ln.strip()]
    bad = [c for ln in lines for c in CITE.findall(ln) if c not in nbs]
    if bad or any(not CITE.search(ln) for ln in lines):
        return f"Not accepted: every bullet must cite a reviewed neighbour of {e.id} ({', '.join(bad) or 'uncited'})."
    block = _block(p)
    if BEGIN.search(e.body or ""):
        e.body = BEGIN.sub(lambda _m: block, e.body, count=1)
    else:
        e.body = (block + "\n\n" + (e.body or "").strip()).strip()
    mem.store.save(e)
    return f"Entity page for {e.id} saved ({len(lines)} bullet(s))."


def render(mem, p: Proposal) -> list[str]:
    e = mem.store.get(p.target)
    old = (parse(e) or ({}, []))[1] if e else []
    new = [ln for ln in p.statement.splitlines() if ln.strip()]
    s = p.source or {}
    out = [f"**{p.title}** (model {s.get('model', '?')}, level {s.get('level', '?')})"]
    if old:
        diff = list(difflib.unified_diff(old, new, "current", "proposed", lineterm="", n=0))
        out += ["```diff"] + diff[2:] + ["```"] if diff else ["(no change in wording)"]
    else:
        out += new
    if p.note:
        out.append(f"Dropped by checks: {p.note}")
    return out


register_action("entity_summary", accept, render, order=7)
