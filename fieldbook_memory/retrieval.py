"""Context packs: seeds → graph expansion → token-budgeted text block.

seeds  = hybrid search (BM25 [+ embeddings]) top 6
       + entities whose name/alias appears literally in the query
       + entries whose evidence path matches focus_paths
expand = BFS depth ≤ 2 over accepted nodes (both directions)
score  = max over paths: seed_score · w(rel) · 0.6^depth
pack   = constants line (always) + nodes by score until the budget is used
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from . import confidence, graph_rank, planner, rerank, temporal
from .config import ProjectConfig
from .evidence import StaleChecker, matches_focus
from .graph import Graph
from .search import BM25Index, EmbedIndex, doc_text, hybrid, tokens
from .store import Entry

REL_WEIGHT = {"fixed_by": 0.9, "verified_by": 0.9, "caused_by": 0.9, "applies_to": 0.8,
              "depends_on": 0.7, "derived_from": 0.5, "related": 0.5, "contradicts": 1.0,
              "supersedes": 0.0}
DECAY = 0.6
# BM25 alone is a poor absolute floor when every entry shares the query's terms
# (their IDF is ~0). An entry that contains most distinct query terms is also
# relevant: at least COVERAGE_MIN of them, and at least two.
COVERAGE_MIN = 0.6
MAX_SEEDS = 20               # tuned with bench longmem + bench knowledge (was 6)
MAX_DEPTH = 2
ENTITY_WITH_SEARCH = 0.6       # a named entity's seed score when search also found entries
HISTORY_SUPERSEDES = 0.9       # history questions walk supersedes edges to the older entries
ENTITY_MISS = 0.4             # the query names an entity; this entry is not near it
INTENT_MISMATCH = 0.5          # kinds the question's intent does not ask for
RECENCY_HALF_LIFE_DAYS = 365
REL_CUTOFF = 0.45              # entries ranked below this share of the best one are left out
ENTITY_CUTOFF = 0.3
RERANK_MAX = 20
FOOTER = ("Cite memory IDs you rely on. Use memory_get <ID> for details. If your plan "
          "contradicts an entry, say so before acting.")


def _rt(cfg, name: str, default):
    """A [retrieval] setting, or the module default (also for configs without the field)."""
    return getattr(getattr(cfg, "retrieval", None), name, default)


def est_tokens(text: str) -> int:
    return (len(text) + 3) // 4


@dataclass
class Scored:
    id: str
    score: float
    depth: int = 0
    parent: str | None = None
    rel: str = ""
    direction: str = ""          # out: parent —rel→ node ; in: node —rel→ parent
    why: str = ""
    rank: float = -1.0           # score × intent/confidence/recency/usage factors (-1 = unset)
    factors: dict = field(default_factory=dict)   # name → multiplier, for explanations

    def __post_init__(self):
        if self.rank < 0:
            self.rank = self.score


@dataclass
class Pack:
    text: str
    ids: list[str] = field(default_factory=list)
    reason: str = ""
    tokens: int = 0
    selected: dict = field(default_factory=dict, repr=False)   # {id: Scored} behind the pack (explanations)
    plan: object = field(default=None, repr=False)

    def as_dict(self) -> dict:
        return {"text": self.text, "ids": self.ids, "reason": self.reason, "tokens": self.tokens}


JOURNAL_WEIGHT = 0.3
FACT_WEIGHT = 0.8                # observer-extracted facts are unreviewed: reviewed entries win ties
JOURNAL_HALF_LIFE_DAYS = 14


def journal_weight(e) -> float:
    try:
        age = (dt.datetime.now().astimezone() - dt.datetime.fromisoformat(e.updated or e.created)).days
    except (TypeError, ValueError):
        age = 0
    return JOURNAL_WEIGHT * 0.5 ** (max(age, 0) / JOURNAL_HALF_LIFE_DAYS)


def _literal_entities(query: str, graph: Graph) -> list[str]:
    return planner.matcher(graph).find(query)


def _history_index(graph: Graph):
    """(entries, BM25 index) over every reviewed entry, superseded and deprecated included."""
    h = getattr(graph, "_history_search", None)
    if h is None:
        ents = [e for e in graph.nodes.values()
                if e.status in ("accepted", "superseded", "deprecated") and e.kind != "journal"]
        h = (ents, BM25Index([doc_text(e) for e in ents]))
        graph._history_search = h
    return h


def _recency(e: Entry) -> float:
    """0.85 … 1.0: a mild preference for recently confirmed entries."""
    try:
        age = (dt.datetime.now().astimezone() - dt.datetime.fromisoformat(e.updated or e.created)).days
    except (TypeError, ValueError):
        return 1.0
    return 0.85 + 0.15 * 0.5 ** (max(age, 0) / RECENCY_HALF_LIFE_DAYS)


def conf_of(graph: Graph, e: Entry) -> float:
    cache = getattr(graph, "_confidence", None)
    if cache is None:
        cache = graph._confidence = {}
    if e.id not in cache:
        cache[e.id] = confidence.score(e, graph)
    return cache[e.id]


# A question that asks *why* or about *history* needs decisions and assumptions whatever the agent
# profile is (e.g. OpenCode's default `build` agent shows only practices and lessons).
INTENT_WIDENS = ("why", "history")


def profile_kinds(profile: dict, plan=None) -> set:
    kinds = set(profile.get("kinds") or ())
    if kinds and plan is not None and getattr(plan, "intent", "") in INTENT_WIDENS:
        kinds |= set(getattr(plan, "kinds", ()) or ())
    return kinds


def select(query: str, graph: Graph, cfg: ProjectConfig, focus_paths=None, root=None,
           embed_index: EmbedIndex | None = None, plan: "planner.Plan | None" = None,
           usage=None, profile: dict | None = None, llm=None) -> tuple[dict[str, Scored], str]:
    """Return ({id: Scored}, reason). Empty dict when nothing is relevant.

    Scored.score is the graph score (seed · w(rel) · decay^depth); Scored.rank adds
    intent, confidence, recency and usage factors and orders the pack."""
    p = plan or planner.plan(query, graph)
    history = p.history
    as_of = p.as_of
    if history or as_of:
        pool, kw_index = _history_index(graph)
        if as_of:
            keep = [i for i, e in enumerate(pool) if temporal.valid_at(e, as_of) or e.kind == "entity"]
        else:
            keep = list(range(len(pool)))
        token_sets = kw_index.token_sets
        accepted = pool
    else:
        accepted, kw_index, token_sets = graph.search_index()
        keep = None
    today = temporal.today()
    seeds: dict[str, Scored] = {}

    def resolve(eid: str) -> str:
        if history and not as_of:
            return eid                      # history questions keep the old entry
        if as_of:
            return temporal.latest_as_of(graph, eid, as_of)
        return graph.latest(eid)

    def usable(node: Entry) -> bool:
        if node.kind == "entity":
            return node.status == "accepted"
        if as_of:
            return temporal.valid_at(node, as_of)
        if history:
            return node.status in ("accepted", "superseded", "deprecated")
        return node.status == "accepted" and not temporal.expired(node, today)

    def add_seed(eid: str, score: float, why: str):
        eid = resolve(eid)
        node = graph.nodes.get(eid)
        if node is None or not usable(node):
            return
        if node.kind == "journal":       # session journals: weak, recency-decayed seeds
            score *= journal_weight(node)
            if score < 0.05:
                return
        elif node.kind == "fact":
            score *= FACT_WEIGHT
        if eid not in seeds or seeds[eid].score < score:
            seeds[eid] = Scored(eid, score, why=why)

    reason = ""
    sq = temporal.strip_when(query) if (history or as_of) else query
    if accepted and sq.strip():
        fused, kw, em, note = hybrid(sq, accepted, embed_index, kw_index)
        if keep is not None:
            ks = set(keep)
            fused = {i: v for i, v in fused.items() if i in ks}
        best_kw = max((kw[i] for i in fused), default=0.0)
        best_em = max((em[i] for i in fused), default=0.0) if em else 0.0
        order = sorted(fused, key=lambda i: -fused[i])[:int(_rt(cfg, "max_seeds", MAX_SEEDS))]
        qt = set(tokens(sq))
        cov = {i: (len(qt & token_sets[i]) / len(qt) if len(qt) >= 2 else 0.0)
               for i in order}
        best_cov = max(cov.values(), default=0.0)
        cos_floor = cfg.cosine_floor
        if not getattr(cfg, "_explicit_cosine", False) and getattr(embed_index, "cosine_floor", None) is not None:
            cos_floor = embed_index.cosine_floor          # the model's own scale
        if best_kw >= cfg.bm25_floor or best_em >= cos_floor or best_cov >= COVERAGE_MIN:
            for i in order:
                s_kw = kw[i] / best_kw if best_kw and (kw[i] >= cfg.bm25_floor * 0.5
                                                        or cov[i] >= COVERAGE_MIN) else 0.0
                s_em = em[i] / best_em if em and best_em and em[i] >= cos_floor else 0.0
                s = max(s_kw, s_em)
                if s >= 0.25:
                    add_seed(accepted[i].id, s, "search")
        else:
            reason = f"below relevance floor (bm25 {best_kw:.2f}" + (
                f", cosine {best_em:.2f})" if em else ")")
        if note:
            reason = (reason + " " + note).strip()
    if p.offtopic:
        # plainly not about the project and names nothing in it
        return {}, reason or "off-topic request (planner)"
    searched = bool(seeds)
    # A named entity anchors the pack. When search already found entries, it is
    # context for them, not a reason to inject everything linked to it.
    ent_score = ENTITY_WITH_SEARCH if searched else 1.0
    for eid in p.entities:
        add_seed(eid, ent_score, "entity named in query")
    for eid in p.ids:
        add_seed(graph.resolve(eid) or eid, 1.0, "id named in query")
    paths = list(focus_paths or []) + [x for x in p.paths if x not in (focus_paths or [])]
    if paths and root is not None:
        for e in accepted:
            if (keep is None or e.status == "accepted") and matches_focus(e, paths, root):
                add_seed(e.id, 1.0, "evidence path in tool input" if focus_paths and matches_focus(
                    e, focus_paths, root) else "path named in query")
    if not seeds:
        return {}, reason or "no matching entries"

    # ---- expansion -----------------------------------------------------
    best: dict[str, Scored] = dict(seeds)
    frontier = list(seeds.values())
    for depth in range(1, MAX_DEPTH + 1):
        nxt = []
        for cur in frontier:
            cur_journal = graph.nodes[cur.id].kind == "journal"   # never expand through a journal
            for edge, nb, direction in graph.edges(cur.id):
                if edge.proposed or cur_journal:
                    continue
                if edge.rel == "supersedes":
                    if not history:
                        continue
                    w = HISTORY_SUPERSEDES
                else:
                    w = REL_WEIGHT.get(edge.rel, 0.5)
                    nb = resolve(nb)
                ne = graph.nodes.get(nb)
                if ne is None or not usable(ne) or nb == cur.id or ne.kind == "journal":
                    continue
                s = cur.score * w * DECAY
                if s <= 0:
                    continue
                old = best.get(nb)
                if old is None or s > old.score:
                    sc = Scored(nb, s, depth, cur.id, edge.rel, direction)
                    best[nb] = sc
                    nxt.append(sc)
        frontier = nxt

    # ---- optional graph ranking: personalized PageRank over the same links ---
    gmode = getattr(getattr(cfg, "retrieval", None), "graph", "bfs") or "bfs"
    if gmode in ("ppr", "both") and len(seeds) > 0:
        def neighbours(n: str):
            node = graph.nodes.get(n)
            if node is None or node.kind == "journal":
                return []
            res = []
            for edge, nb, _d in graph.edges(n):
                if edge.proposed:
                    continue
                if edge.rel == "supersedes":
                    if not history:
                        continue
                    w = HISTORY_SUPERSEDES
                else:
                    w = REL_WEIGHT.get(edge.rel, 0.5)
                    nb = resolve(nb)
                ne = graph.nodes.get(nb)
                if ne is None or nb == n or ne.kind == "journal" or not usable(ne) or w <= 0:
                    continue
                res.append((nb, w))
            return res
        pr = graph_rank.ppr({k: v.score for k, v in seeds.items()}, neighbours)
        for i, sc in best.items():
            p_s = pr.get(i, 0.0)
            if gmode == "ppr":
                sc.score = max(p_s, sc.score) if i in seeds else p_s
            else:
                sc.score = max(sc.score, graph_rank.PPR_WEIGHT * p_s)

    # ---- profile filter (kinds, classification) -------------------------
    if profile:
        kinds = profile_kinds(profile, p)
        cap = profile.get("max_level") or ""
        cl = getattr(cfg, "classification", None)
        drop = set()
        for i, sc in best.items():
            e = graph.nodes[i]
            if kinds and e.kind not in ("entity", "fact") and e.kind not in kinds and not (
                    sc.rel == "contradicts" and "conflict" in kinds):
                drop.add(i)
            elif cap and cl is not None and cl.rank(e.level) > cl.rank(cap):
                drop.add(i)
        best = {i: sc for i, sc in best.items() if i not in drop}
        if not best:
            return {}, "nothing for this agent profile"

    # ---- signals: entity focus · intent · confidence · recency · usage --
    pref = set(p.kinds)
    near: set[str] | None = None
    if p.entities:
        # entries within two hops of an entity the query names; others are about something else
        near, frontier = set(p.entities), set(p.entities)
        for _ in range(2):
            nxt = set()
            for n in frontier:
                for edge, nb, _d in graph.edges(n):
                    if not edge.proposed and nb not in near:
                        nxt.add(nb)
            near |= nxt
            frontier = nxt
    for i, sc in best.items():
        e = graph.nodes[i]
        fs: dict[str, float] = {}
        if e.kind != "entity":
            if near is not None and i not in near:
                fs["not near the named entity"] = ENTITY_MISS
            if pref and e.kind not in pref and e.kind != "fact":
                fs[f"intent {p.intent or '?'} prefers {'/'.join(sorted(pref))}"] = INTENT_MISMATCH
            fs["confidence"] = confidence.factor(conf_of(graph, e))
            fs["recency"] = _recency(e)
            if usage is not None:
                try:
                    fs["usage"] = usage.factor(i)
                except Exception:
                    pass
            if history and e.status != "accepted":
                fs["history question, older entry"] = 1.1
        f = 1.0
        for v in fs.values():
            f *= v
        sc.factors = fs
        sc.rank = sc.score * f

    # ---- optional reranker over the entry candidates --------------------
    mode = getattr(getattr(cfg, "retrieval", None), "reranker", "none")
    if mode and mode != "none":
        cands = sorted((sc for sc in best.values() if graph.nodes[sc.id].kind != "entity"),
                       key=lambda s: -s.rank)[:RERANK_MAX]
        order, note = rerank.rerank(query, [(c.id, doc_text(graph.nodes[c.id])[:1200], c.rank)
                                           for c in cands], cfg.retrieval, llm)
        ranks = sorted((c.rank for c in cands), reverse=True)
        for k, cid in enumerate(order):
            best[cid].rank = ranks[k]
        if note:
            reason = note
    return best, (reason if reason.startswith("reranked") else "ok") + (
        f" · intent {p.intent}" if p.intent else "") + (f" · as of {as_of}" if as_of else "")


# ---- rendering ---------------------------------------------------------
def _clip(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def describe(e: Entry, stale: StaleChecker | None, width: int = 160) -> str:
    if e.kind == "entity":
        head = f"{e.id} ({e.entity_type}) {e.title}"
        attrs = ", ".join(f"{k}={v}" for k, v in list(e.attrs.items())[:4])
        text = head + (f" — {attrs}" if attrs else "")
    elif e.kind == "lesson":
        fix = e.section("Fix")
        text = f"{e.id} {e.title}" + (f" — fix: {_clip(fix, width)}" if fix else "")
    elif e.kind == "verification":
        qs = []
        for q in e.quantities[:2]:
            v = f"{q.get('name', '')}: {q.get('value', '')} {q.get('unit', '')}".strip()
            if q.get("criterion"):
                v += f" (criterion {q['criterion']})"
            if q.get("passed") is False:
                v += " FAILED"
            qs.append(v)
        text = f"{e.id} {e.title}" + (f" — {'; '.join(qs)}" if qs else f" — {_clip(e.summary(), width)}")
    else:
        s = e.summary()
        text = f"{e.id} {e.title}" + (f" — {_clip(s, width)}" if s and s != e.title else "")
    flag = stale.flag(e) if stale else ""
    return text + (f" {flag}" if flag else "")


def _validity(e: Entry, history: bool) -> str:
    if e.kind == "entity":
        return ""
    if e.status in ("superseded", "deprecated"):
        end = temporal.end(e)
        succ = f" → {e.superseded_by}" if e.superseded_by else ""
        return f"[{e.status} {end}{succ}]".replace(" ]", "]")
    if e.valid_until:
        return f"[valid until {e.valid_until[:10]}]"
    if history and e.supersedes and temporal.start(e):
        return f"[since {temporal.start(e)}, replaced {e.supersedes}]"
    return ""


def _entity_page(e: Entry) -> str:
    try:
        from . import entity_pages
    except ImportError:
        return ""
    return entity_pages.pack_text(e)


def render(selected: dict[str, Scored], graph: Graph, cfg: ProjectConfig,
           stale: StaleChecker | None, budget_tokens: int, history: bool = False,
           show_conf: bool = True) -> Pack:
    """Pack v2:
        Constants: …                      (always)
        Warnings: contradictions, stale evidence, changed revisions   (never trimmed)
        Entity pages: reviewed summaries of the entities in the pack
        - entries, best first, children indented under their parent, with
          confidence dots and validity
        footer"""
    const = cfg.constants_line()
    head = ["<project_memory>"]
    if const:
        head.append(f"Constants: {const}")
    footer = FOOTER
    used = est_tokens("\n".join(head + [footer, "</project_memory>"]))
    # entries are cut relative to the best entry's rank; entities (context, no
    # confidence) relative to the best raw graph score, with a lower bar
    top = max((sc.rank for sc in selected.values() if graph.nodes[sc.id].kind != "entity"), default=0.0)
    top_score = max((sc.score for sc in selected.values()), default=0.0)

    # ---- warnings first: they are reserved before anything else ------------
    warnings: list[str] = []
    warned: set[str] = set()
    for sc in sorted(selected.values(), key=lambda s: (-s.rank, s.id)):
        if sc.rel == "contradicts" and sc.parent and sc.parent in selected:
            a, b = (sc.parent, sc.id) if sc.direction == "out" else (sc.id, sc.parent)
            warnings.append(f"- ⚠ {a} contradicts {b} — resolve before relying on either")
            warned.add(sc.id)
    warn_cap = max(budget_tokens // 3, 60)
    w_used = est_tokens("Warnings:") + 1
    kept_w = []
    for w in warnings:
        c = est_tokens(w) + 1
        if w_used + c > warn_cap:
            break
        kept_w.append(w)
        w_used += c
    if kept_w:
        used += w_used

    chosen: list[str] = []
    lines: dict[str, str] = {}
    pages: list[str] = []
    cutoff = float(_rt(cfg, "rel_cutoff", REL_CUTOFF))
    for sc in sorted(selected.values(), key=lambda s: (-s.rank, s.depth, s.id)):
        if sc.parent is not None and sc.parent not in lines:
            continue                       # never show a child without its parent
        e = graph.nodes[sc.id]
        if sc.rel != "contradicts" and sc.id not in warned:
            if e.kind == "entity":
                if sc.score < ENTITY_CUTOFF * top_score:
                    continue
            elif top and sc.rank < cutoff * top:
                continue
        desc = describe(e, stale)
        if e.kind != "entity":
            extras = []
            if show_conf:
                extras.append(confidence.dots(conf_of(graph, e)))
            v = _validity(e, history)
            if v:
                extras.append(v)
            if extras:
                desc = desc.replace(f"{e.id} ", f"{e.id} {' '.join(extras)} ", 1)
        if sc.parent is None:
            line = f"- {desc}"
        else:
            indent = "  " * sc.depth
            rel = sc.rel if sc.direction == "out" else f"←{sc.rel}"
            mark = "⚠ " if sc.rel == "contradicts" else ""
            line = f"{indent}↳ {mark}{rel} {desc}"
        cost = est_tokens(line) + 1
        if used + cost > budget_tokens:
            continue
        used += cost
        lines[sc.id] = line
        chosen.append(sc.id)
        if e.kind == "entity":
            pt = _entity_page(e)
            if pt:
                pc = est_tokens(pt) + 1
                if used + pc <= budget_tokens:
                    used += pc
                    pages.append(pt)
    if not chosen and not const:
        return Pack("", [], "nothing selected", 0)
    # stale evidence / changed revision among the chosen entries goes to the warnings too
    if chosen and stale is not None:
        for i in chosen:
            fl = stale.flag(graph.nodes[i])
            if fl and len(kept_w) < 8:
                kept_w.append(f"- {fl} — {i}")
    children: dict[str | None, list[str]] = {}
    for i in chosen:
        children.setdefault(selected[i].parent, []).append(i)
    body: list[str] = []

    def emit(i: str):
        body.append(lines[i])
        for c in children.get(i, []):
            emit(c)

    for r in children.get(None, []):
        emit(r)
    parts = list(head)
    if chosen and kept_w:
        parts += ["Warnings:"] + kept_w
    if chosen and pages:
        parts += ["Entity pages:"] + pages
    parts += body + ([footer] if chosen else []) + ["</project_memory>"]
    text = "\n".join(parts)
    return Pack(text, chosen, "ok" if chosen else "constants only", est_tokens(text))


def context_pack(query: str, graph: Graph, cfg: ProjectConfig, stale: StaleChecker | None = None,
                 budget_tokens: int | None = None, focus_paths=None, root=None,
                 embed_index: EmbedIndex | None = None, agent: str = "", usage=None,
                 llm=None, plan_llm=None, decompose_llm=None) -> Pack:
    profile = cfg.profile(agent) if agent and hasattr(cfg, "profile") else None
    budget = int(budget_tokens or (profile or {}).get("budget") or cfg.budget_tokens)
    p = planner.plan(query, graph, cfg, plan_llm)
    selected, reason = select(query, graph, cfg, focus_paths, root, embed_index, plan=p,
                              usage=usage, profile=profile, llm=llm)
    subs = (planner.decompose(query, decompose_llm, float(_rt(cfg, "decompose_timeout_s", 3.0)))
            if decompose_llm is not None and not p.offtopic else [])
    if subs:
        parts = [selected]
        for sq in subs:
            sp = planner.plan(sq, graph, cfg)
            sp.as_of, sp.history = sp.as_of or p.as_of, sp.history or p.history
            sel, _ = select(sq, graph, cfg, focus_paths, root, embed_index, plan=sp, usage=usage,
                            profile=profile, llm=llm)
            parts.append(sel)
        selected = merge_selected(parts, graph)
        p.subqueries = subs
    show_conf = not profile or "confidence" not in (profile.get("hide") or ())
    pack = render(selected, graph, cfg, stale, budget, history=p.history or bool(p.as_of),
                  show_conf=show_conf)
    if not selected:
        pack.reason = reason
    elif pack.ids:
        pack.reason = reason
    pack.selected, pack.plan = selected, p
    return pack


def merge_selected(parts: list[dict[str, Scored]], graph: Graph) -> dict[str, Scored]:
    """Merge the selections of several queries. Each one's ranks and scores are divided by its own best
    entry first, so every sub-question's top hits survive the relative cutoff."""
    out: dict[str, Scored] = {}
    for sel in parts:
        if not sel:
            continue
        top_r = max((s.rank for s in sel.values() if graph.nodes[s.id].kind != "entity"), default=0.0) or 1.0
        top_s = max((s.score for s in sel.values()), default=0.0) or 1.0
        for i, sc in sel.items():
            sc.rank, sc.score = sc.rank / top_r, sc.score / top_s
            if i not in out or sc.rank > out[i].rank:
                out[i] = sc
    return out


# ---- explanations ------------------------------------------------------
def chain(selected: dict[str, Scored], eid: str) -> str:
    """How an entry reached the pack, from its search hit:
    `part-bracket (entity named in query) ←applies_to— D-0002`."""
    path, cur, seen = [], selected.get(eid), set()
    while cur is not None and cur.id not in seen:
        seen.add(cur.id)
        path.append(cur)
        cur = selected.get(cur.parent) if cur.parent else None
    path.reverse()
    if not path:
        return eid
    if len(path) == 1:
        return f"direct ({path[0].why or 'seed'})"
    out = f"{path[0].id} ({path[0].why or 'seed'})"
    for sc in path[1:]:
        out += f" —{sc.rel}→ {sc.id}" if sc.direction == "out" else f" ←{sc.rel}— {sc.id}"
    return out


def _factors_text(sc: Scored) -> str:
    notable = [f"{k} ×{v:.2f}" for k, v in sc.factors.items() if abs(v - 1.0) >= 0.05]
    return ", ".join(notable)


def explain(pack: Pack) -> list[dict]:
    """One row per entry in the pack: rank, graph score, path and ranking factors."""
    rows = []
    for i in pack.ids:
        sc = pack.selected.get(i)
        if sc is None:
            continue
        rows.append({"id": i, "rank": round(sc.rank, 3), "score": round(sc.score, 3), "depth": sc.depth,
                     "path": chain(pack.selected, i), "factors": _factors_text(sc)})
    return rows


def explain_text(pack: Pack) -> str:
    rows = explain(pack)
    if not rows:
        return f"Nothing injected: {pack.reason or 'no relevant entries'}."
    lines = ["Why these entries:"]
    for r in rows:
        lines.append(f"- {r['id']}: {r['path']} · rank {r['rank']:.2f}"
                     + (f" ({r['factors']})" if r["factors"] else ""))
    return "\n".join(lines)


def why(eid: str, pack: Pack, graph: Graph, cfg: ProjectConfig, profile: dict | None = None) -> str:
    """Why an entry is in the pack, or why it is not."""
    eid = graph.resolve(eid) or eid
    e = graph.nodes.get(eid)
    if e is None:
        return f"{eid}: no such entry."
    if eid in pack.ids:
        sc = pack.selected[eid]
        f = _factors_text(sc)
        return (f"{eid} is in the pack: {chain(pack.selected, eid)}. Rank {sc.rank:.2f} "
                f"(graph score {sc.score:.2f}" + (f"; {f}" if f else "") + ").")
    sel = pack.selected
    if eid in sel:
        sc = sel[eid]
        top = max((s.rank for s in sel.values() if graph.nodes[s.id].kind != "entity"), default=0.0)
        if sc.parent and sc.parent not in pack.ids:
            return (f"{eid} was a candidate via {chain(sel, eid)}, but its parent {sc.parent} was left out, "
                    "and an entry is never shown without its parent.")
        cut = float(_rt(cfg, "rel_cutoff", REL_CUTOFF))
        if e.kind != "entity" and top and sc.rank < cut * top and sc.rel != "contradicts":
            f = _factors_text(sc)
            return (f"{eid} was a candidate via {chain(sel, eid)}, but ranked {sc.rank:.2f}, below the cutoff "
                    f"({cut:.2f} × best {top:.2f} = {cut * top:.2f})" + (f"; {f}" if f else "") + ".")
        return f"{eid} was a candidate via {chain(sel, eid)}, but the token budget was used up first."
    if e.status == "superseded":
        return f"{eid} is superseded" + (f" by {e.superseded_by}" if e.superseded_by else "") + \
            "; only history questions (\"before…\", \"previously…\") include it."
    if e.status in ("deprecated", "proposed"):
        return f"{eid} is {e.status}; packs hold accepted entries only."
    if e.valid_until and e.valid_until < dt.date.today().isoformat():
        return f"{eid} expired on {e.valid_until}."
    if e.kind == "journal":
        return f"{eid} is a session journal: only a weak seed, and never expanded through."
    if profile:
        kinds = profile_kinds(profile, pack.plan)
        cap = profile.get("max_level") or ""
        if kinds and e.kind != "entity" and e.kind not in kinds:
            return f"{eid} is a {e.kind}; the agent profile {profile.get('name', '')!r} shows only {sorted(kinds)}."
        cl = getattr(cfg, "classification", None)
        if cap and cl is not None and cl.rank(e.level) > cl.rank(cap):
            return f"{eid} is {e.level}; the agent profile allows up to {cap}."
    if not pack.selected:
        return f"{eid} is not in the pack: nothing was selected ({pack.reason or 'no matching entries'})."
    return (f"{eid} is not in the pack: search did not rank it among the top {_rt(cfg, 'max_seeds', MAX_SEEDS)} hits, and it is not "
            f"within {MAX_DEPTH} links of one. Try the words it uses, or link it to the entity the query names.")
