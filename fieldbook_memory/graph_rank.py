"""Personalized PageRank over the memory graph (plain dicts, no dependencies).

Start from the search hits (the personalization vector) and let score flow
along weighted links. Unlike the breadth-first expansion, which keeps the best
single path, PageRank adds up every path: a note linked to several hits ranks
above a note linked to one.

    [retrieval]
    graph = "bfs"     # default: best single path (seed · w(rel) · 0.6^depth)
    graph = "ppr"     # PageRank score replaces the path score
    graph = "both"    # max(path score, PPR_WEIGHT · PageRank score)

Only the part of the graph within RADIUS links of a seed is walked, so the cost
does not grow with the vault.
"""
from __future__ import annotations

from collections import deque
from typing import Callable, Iterable

ALPHA = 0.3        # restart probability: higher keeps the score near the seeds
ITERS = 30
RADIUS = 3
PPR_WEIGHT = 1.2   # "both": a PageRank score may lift a candidate somewhat above its path score (tuned on dev)


def local_nodes(seeds: Iterable[str], neighbours: Callable[[str], list[tuple[str, float]]],
                radius: int = RADIUS) -> set[str]:
    seen = set(seeds)
    q = deque((s, 0) for s in seen)
    while q:
        n, d = q.popleft()
        if d >= radius:
            continue
        for nb, _w in neighbours(n):
            if nb not in seen:
                seen.add(nb)
                q.append((nb, d + 1))
    return seen


def ppr(seeds: dict[str, float], neighbours: Callable[[str], list[tuple[str, float]]],
        alpha: float = ALPHA, iters: int = ITERS, radius: int = RADIUS) -> dict[str, float]:
    """seeds: {node: weight > 0}. neighbours(node) -> [(node, edge weight > 0)].
    Returns {node: score}, normalised so the best node scores 1.0."""
    seeds = {k: v for k, v in seeds.items() if v > 0}
    if not seeds:
        return {}
    total = sum(seeds.values())
    restart = {k: v / total for k, v in seeds.items()}
    nodes = local_nodes(restart, neighbours, radius)
    out: dict[str, list[tuple[str, float]]] = {}
    for n in nodes:
        nbs = [(m, w) for m, w in neighbours(n) if m in nodes and w > 0]
        s = sum(w for _m, w in nbs)
        out[n] = [(m, w / s) for m, w in nbs] if s else []
    r = dict(restart)
    for _ in range(iters):
        nxt = {k: alpha * v for k, v in restart.items()}
        dangling = 0.0
        for n, mass in r.items():
            if not mass:
                continue
            if not out.get(n):
                dangling += mass
                continue
            spread = (1 - alpha) * mass
            for m, p in out[n]:
                nxt[m] = nxt.get(m, 0.0) + spread * p
        if dangling:                     # mass at dead ends goes back to the seeds
            for k, v in restart.items():
                nxt[k] = nxt.get(k, 0.0) + (1 - alpha) * dangling * v
        r = nxt
    top = max(r.values(), default=0.0)
    return {k: v / top for k, v in r.items()} if top else {}
