"""Adjacency index over memory entries, built from front-matter `links`,
body [[wikilinks]] and `supersedes`. Plain dicts: a few thousand nodes build
in milliseconds. Cached on a stat signature of the vault, so hand edits made
in Obsidian are picked up on the next call."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field

from .search import BM25Index, doc_text
from .store import ID_RE, RELATIONS, Entry, Store


@dataclass(frozen=True)
class Edge:
    src: str
    rel: str
    dst: str
    proposed: bool = False
    note: str = ""
    origin: str = "links"        # links | wikilink | supersedes


@dataclass
class Graph:
    nodes: dict[str, Entry] = field(default_factory=dict)
    out: dict[str, list[Edge]] = field(default_factory=dict)
    inc: dict[str, list[Edge]] = field(default_factory=dict)
    dangling: list[tuple[str, str, str]] = field(default_factory=list)   # (src, rel, raw target)
    unknown_rel: list[tuple[str, str, str]] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    _upper: dict[str, str] = field(default_factory=dict)
    _stems: dict[str, str] = field(default_factory=dict)
    _search: tuple | None = None

    def search_index(self) -> tuple[list[Entry], BM25Index, list[set[str]]]:
        """(accepted entries, BM25 index over them, token set per entry), built once."""
        if self._search is None:
            acc = [e for e in self.nodes.values() if e.status == "accepted"]
            idx = BM25Index([doc_text(e) for e in acc])
            self._search = (acc, idx, idx.token_sets)
        return self._search

    # ---- construction --------------------------------------------------
    @classmethod
    def build(cls, entries: list[Entry]) -> "Graph":
        g = cls()
        for e in entries:
            if e.id in g.nodes:
                # a project entry shadows a global one with the same id
                g.duplicates.append(e.id)
                if e.scope == "global":
                    continue
            g.nodes[e.id] = e
            g._upper[e.id.upper()] = e.id
            g._stems[e.stem] = e.id
        for e in g.nodes.values():
            seen: set[tuple[str, str]] = set()
            for ln in e.links:
                rel = str(ln.get("rel") or "related")
                if rel not in RELATIONS:
                    g.unknown_rel.append((e.id, rel, str(ln.get("to"))))
                    rel = "related"
                g._add(e.id, rel, str(ln.get("to", "")), seen,
                       proposed=ln.get("status") == "proposed", note=str(ln.get("note") or ""))
            if e.supersedes:
                g._add(e.id, "supersedes", e.supersedes, seen, origin="supersedes")
            for target, _label in e.body_wikilinks():
                g._add(e.id, "related", target, seen, origin="wikilink")
        return g

    def _add(self, src, rel, raw, seen, proposed=False, note="", origin="links"):
        dst = self.resolve(raw)
        if dst is None:
            self.dangling.append((src, rel, raw))
            return
        if dst == src or (rel, dst) in seen:
            return
        # an explicit typed link wins over the generic `related` from a wikilink
        if rel == "related" and any(d == dst for _, d in seen):
            return
        seen.add((rel, dst))
        edge = Edge(src, rel, dst, proposed, note, origin)
        self.out.setdefault(src, []).append(edge)
        self.inc.setdefault(dst, []).append(edge)

    def resolve(self, raw: str) -> str | None:
        """Resolve a link target by exact id, by leading id (so renamed titles
        never break a link), or by file stem."""
        t = str(raw).strip().strip("[]").split("|")[0].split("#")[0].strip()
        if not t:
            return None
        if t.upper() in self._upper:
            return self._upper[t.upper()]
        m = ID_RE.match(t)
        if m and m.group(1).upper() in self._upper:
            return self._upper[m.group(1).upper()]
        return self._stems.get(t)

    # ---- queries ---------------------------------------------------------
    def latest(self, node: str) -> str:
        """Follow supersedes to the newest successor (cycle-safe)."""
        seen = {node}
        cur = node
        while True:
            e = self.nodes.get(cur)
            nxt = None
            if e and e.superseded_by and self.resolve(e.superseded_by):
                nxt = self.resolve(e.superseded_by)
            else:
                for edge in self.inc.get(cur, []):
                    if edge.rel == "supersedes" and not edge.proposed:
                        nxt = edge.src
                        break
            if not nxt or nxt in seen:
                return cur
            seen.add(nxt)
            cur = nxt

    def edges(self, node: str):
        """(edge, neighbour, direction) for both directions; direction is
        'out' for node→neighbour and 'in' for neighbour→node."""
        for e in self.out.get(node, []):
            yield e, e.dst, "out"
        for e in self.inc.get(node, []):
            yield e, e.src, "in"

    def neighbors(self, node: str, rels=None, depth: int = 1,
                  include_inactive: bool = True) -> list[dict]:
        node = self.resolve(node) or node
        if node not in self.nodes:
            return []
        want = set(rels or [])
        out, seen = [], {node}
        q = deque([(node, 0)])
        while q:
            cur, d = q.popleft()
            if d >= depth:
                continue
            for edge, nb, direction in self.edges(cur):
                if want and edge.rel not in want:
                    continue
                if nb in seen:
                    continue
                e = self.nodes.get(nb)
                if e is None or (not include_inactive and e.status not in ("accepted", "proposed")):
                    continue
                seen.add(nb)
                out.append({"id": nb, "rel": edge.rel, "direction": direction, "via": cur,
                            "depth": d + 1, "proposed": edge.proposed, "note": edge.note})
                q.append((nb, d + 1))
        return out

    # ---- lint -------------------------------------------------------------
    def lint(self, entity_types=None, stale=None) -> list[str]:
        """Problems as human-readable lines, most severe first."""
        errs, warns = [], []
        for src, rel, raw in self.dangling:
            errs.append(f"ERROR {src}: dangling link {rel} → {raw!r}")
        for src, rel, raw in self.unknown_rel:
            errs.append(f"ERROR {src}: unknown relation {rel!r} (→ {raw}); allowed: {', '.join(RELATIONS)}")
        for d in sorted(set(self.duplicates)):
            errs.append(f"ERROR duplicate id {d}")
        # supersedes cycles
        for start in self.nodes:
            cur, path = start, [start]
            while True:
                nxt = next((e.dst for e in self.out.get(cur, []) if e.rel == "supersedes"), None)
                if not nxt:
                    break
                if nxt == start:
                    if start == min(path):
                        errs.append(f"ERROR supersedes cycle: {' → '.join(path + [start])}")
                    break
                if nxt in path:
                    break
                path.append(nxt)
                cur = nxt
        for e in self.nodes.values():
            if e.status == "accepted":
                for edge in self.out.get(e.id, []):
                    if edge.rel in ("supersedes", "contradicts"):
                        continue
                    t = self.nodes[edge.dst]
                    if t.status in ("deprecated", "superseded"):
                        hint = f" (use {self.latest(t.id)})" if t.status == "superseded" else ""
                        warns.append(f"WARN {e.id}: accepted entry links {edge.rel} → {t.status} {t.id}{hint}")
            if e.kind == "entity":
                if entity_types and e.entity_type not in entity_types:
                    warns.append(f"WARN {e.id}: entity type {e.entity_type!r} not in project.toml allowed list")
                if not self.out.get(e.id) and not self.inc.get(e.id):
                    warns.append(f"WARN {e.id}: orphan entity (nothing links to it)")
            if e.kind == "verification":
                for q in e.quantities:
                    if not str(q.get("unit", "")).strip():
                        warns.append(f"WARN {e.id}: quantity {q.get('name', '?')!r} has no unit")
            if e.kind == "lesson" and e.status == "accepted" and not e.signatures:
                warns.append(f"WARN {e.id}: lesson has no error signatures (match_error can only use BM25)")
            if stale is not None and e.status == "accepted":
                flag = stale.flag(e)
                if flag:
                    warns.append(f"WARN {e.id}: {flag.lstrip('⚠ ')}")
        return errs + warns


class GraphCache:
    """Rebuild only when a file in the vault changed.

    ttl > 0 (the daemon) skips the stat walk for that many seconds after the
    last one; writes made through the same Store invalidate immediately, so
    only edits from other processes (Obsidian, the MCP server) wait up to ttl."""

    def __init__(self, store: Store, ttl: float = 0.0):
        self.store = store
        self.ttl = ttl
        self._sig = None
        self._version = -1
        self._checked = 0.0
        self._graph: Graph | None = None

    def get(self) -> Graph:
        now = time.monotonic()
        if (self._graph is not None and self.ttl > 0 and self._version == self.store.version
                and now - self._checked < self.ttl):
            return self._graph
        sig = self.store.signature()
        self._checked = now
        if self._graph is None or sig != self._sig:
            self._graph = Graph.build(self.store.all())
            self._sig = sig
        self._version = self.store.version
        return self._graph
