"""Graph health: where the knowledge graph is thin, stale or inconsistent.

    fieldbook graph-health [--json]

    orphans             accepted entries with no links at all (practices excluded: they
                        are usually project-wide rules): packs reach them only
                        by search, never through an entity. Weekly consolidation
                        proposes links (link_orphan) to the entities their text names,
                        or to the most similar entries.
    hubs without page   entities with ≥ HUB_MIN reviewed neighbours and no entity page,
                        or a stale one (entity pages are proposed by maintenance)
    unverified          entities with decisions or assumptions but no verification
                        (only for packs that have verifications)
    failed checks       verifications with a failed quantity and no lesson linked
    dangling links      links whose target does not exist
    open conflicts      `contradicts` links between two accepted entries
    dead ends           superseded entries whose newest successor is deprecated:
                        nothing current replaces them

Report only: nothing changes unless a reviewer accepts a proposal.
"""
from __future__ import annotations

from . import entity_pages, planner
from .search import BM25Index, doc_text

HUB_MIN = 5
ORPHAN_PROPOSALS = 5          # per consolidation run
SIMILAR_MIN = 3.0             # BM25 score for a `related` suggestion
CONTENT = ("decision", "practice", "assumption", "verification", "lesson")


def _live(g, eid: str):
    for edge, nb, d in g.edges(eid):
        if not edge.proposed and nb in g.nodes:
            yield edge, nb, d


def check(mem) -> dict:
    g = mem.graph
    acc = [e for e in g.nodes.values() if e.status == "accepted" and e.kind in CONTENT and not e.vault]
    orphans = [e.id for e in acc if e.kind != "practice" and not any(True for _ in _live(g, e.id))]

    hubs = []
    for e in g.nodes.values():
        if e.kind != "entity" or e.status != "accepted":
            continue
        nbs = entity_pages.neighbours(g, e.id)
        if len(nbs) >= HUB_MIN:
            page = entity_pages.parse(e)
            if page is None:
                hubs.append({"id": e.id, "neighbours": len(nbs), "page": "missing"})
            elif entity_pages.stale(g, e):
                hubs.append({"id": e.id, "neighbours": len(nbs), "page": "stale"})

    unverified = []
    if "verification" in mem.packs.kinds:
        for e in g.nodes.values():
            if e.kind != "entity" or e.status != "accepted":
                continue
            nbs = entity_pages.neighbours(g, e.id)
            claims = [n.id for n in nbs if n.kind in ("decision", "assumption")]
            if claims and not any(n.kind == "verification" for n in nbs):
                unverified.append({"id": e.id, "claims": claims})

    failed = []
    for e in acc:
        if e.kind != "verification":
            continue
        if any(isinstance(q, dict) and q.get("passed") is False for q in e.quantities):
            has_lesson = any(g.nodes[nb].kind == "lesson" for _ed, nb, _d in _live(g, e.id))
            if not has_lesson:
                failed.append(e.id)

    conflicts = []
    seen = set()
    for e in acc:
        for ed, nb, _d in _live(g, e.id):
            if ed.rel == "contradicts" and g.nodes[nb].status == "accepted":
                key = frozenset((e.id, nb))
                if key not in seen:
                    seen.add(key)
                    conflicts.append(sorted(key))

    dead = []
    for e in g.nodes.values():
        if e.status == "superseded" and e.superseded_by:
            last = g.nodes.get(g.latest(e.id))
            if last is not None and last.status == "deprecated":
                dead.append({"id": e.id, "ends_at": last.id})

    return {"entries": len(acc), "orphans": orphans, "hubs_without_page": hubs, "unverified": unverified,
            "failed_checks": failed, "dangling": [list(x) for x in g.dangling], "conflicts": conflicts,
            "dead_ends": dead}


def suggest_links(mem, eid: str, limit: int = 3) -> list[dict]:
    """Links for an orphan: entities its text names (applies_to), else similar entries (related)."""
    g = mem.graph
    e = g.nodes.get(eid)
    if e is None:
        return []
    text = doc_text(e)
    out = [{"rel": "applies_to", "to": x, "why": "its text names this entity"}
           for x in planner.matcher(g).find(text) if x != eid][:limit]
    if out:
        return out
    others = [n for n in g.nodes.values() if n.status == "accepted" and n.kind in CONTENT and n.id != eid]
    if not others:
        return []
    idx = BM25Index([doc_text(n) for n in others])
    scores = idx.scores(e.title + " " + e.summary(300))
    best = sorted(range(len(others)), key=lambda i: -scores[i])[:limit]
    return [{"rel": "related", "to": others[i].id, "why": f"similar text (BM25 {scores[i]:.1f})"}
            for i in best if scores[i] >= SIMILAR_MIN]


def render(h: dict) -> str:
    out = [f"Graph health — {h['entries']} accepted entries", ""]

    def section(title: str, rows: list[str], hint: str = ""):
        out.append(f"{title}: {len(rows)}" + (f"  ({hint})" if hint and rows else ""))
        out.extend(f"  - {r}" for r in rows[:20])
        if len(rows) > 20:
            out.append(f"  … {len(rows) - 20} more")

    section("Orphans (no links)", h["orphans"], "weekly consolidation proposes links")
    section("Busy entities without a current page",
            [f"{x['id']} ({x['neighbours']} entries, page {x['page']})" for x in h["hubs_without_page"]],
            "fieldbook pages")
    section("Entities with claims but no verification",
            [f"{x['id']}: {', '.join(x['claims'][:5])}" for x in h["unverified"]])
    section("Failed verifications with no lesson", h["failed_checks"])
    section("Dangling links", [f"{s} {r} {t!r}" for s, r, t in h["dangling"]], "fieldbook lint")
    section("Unresolved contradictions", [" ↔ ".join(c) for c in h["conflicts"]],
            "supersede or deprecate one side")
    section("Dead ends (superseded by a deprecated entry)",
            [f"{x['id']} → {x['ends_at']}" for x in h["dead_ends"]])
    return "\n".join(out)


def summary_line(h: dict) -> str:
    return (f"{len(h['orphans'])} orphan(s), {len(h['hubs_without_page'])} busy entit(ies) without a current page, "
            f"{len(h['unverified'])} unverified entit(ies), {len(h['failed_checks'])} failed check(s) without a "
            f"lesson, {len(h['dangling'])} dangling link(s), {len(h['conflicts'])} open conflict(s), "
            f"{len(h['dead_ends'])} dead end(s)")
