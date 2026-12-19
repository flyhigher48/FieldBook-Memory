"""Time: validity intervals, as-of resolution, timelines, revision awareness.

  valid_from: "2026-10-14"        defaults to the creation date
  valid_until: ""                 set on supersede (= successor's valid_from) and deprecate (= that day)
  applies_to_revision: {"part-bracket": "C", "solver": "Abaqus 2024"}
                                  pinned on write from the linked entities' key attributes
                                  (pack `key_attrs`) and the project's solver constant

An entry is valid at date d when valid_from <= d < valid_until. Entries pinned to
a revision that has since changed are flagged "⚠ revision changed", never
deprecated automatically.
"""
from __future__ import annotations

import datetime as dt
import re

from .store import Entry

HISTORY_WORDS = re.compile(r"\b(history|historic(?:al)?|previous(?:ly)?|earlier|used to|originally|timeline|"
                           r"as of|before the change|what changed|superseded|old (?:decision|choice|version))\b", re.I)
PIN_SOLVER_KINDS = ("lesson", "verification")


def today() -> str:
    return dt.date.today().isoformat()


def start(e: Entry) -> str:
    return (e.valid_from or e.created or "")[:10]


def end(e: Entry) -> str:
    if e.valid_until:
        return e.valid_until[:10]
    if e.status in ("superseded", "deprecated"):
        return (e.updated or "")[:10]        # pre-v0.4 entries: best guess
    return ""


def valid_at(e: Entry, date: str) -> bool:
    if e.status == "proposed" or e.kind in ("entity", "journal"):
        return e.kind == "entity" and e.status != "proposed"
    s, u = start(e), end(e)
    return (not s or s <= date) and (not u or date < u)


def expired(e: Entry, date: str | None = None) -> bool:
    u = end(e)
    return bool(u) and u <= (date or today())


def latest_as_of(graph, node: str, date: str) -> str:
    """Follow supersedes forward only to successors already valid at `date`."""
    seen, cur = {node}, node
    while True:
        e = graph.nodes.get(cur)
        nxt = None
        cands = []
        if e and e.superseded_by and graph.resolve(e.superseded_by):
            cands.append(graph.resolve(e.superseded_by))
        cands += [edge.src for edge in graph.inc.get(cur, []) if edge.rel == "supersedes" and not edge.proposed]
        for c in cands:
            n = graph.nodes.get(c)
            if n is not None and start(n) <= date and c not in seen:
                nxt = c
                break
        if not nxt:
            return cur
        seen.add(nxt)
        cur = nxt


def entries_as_of(entries: list[Entry], date: str) -> list[Entry]:
    return [e for e in entries if valid_at(e, date)]


# ---- revisions ------------------------------------------------------------------------------
def _key_value(entity: Entry, packs) -> tuple[str, str] | None:
    keys = packs.entity_type(entity.entity_type).key_attrs if packs is not None else ("revision",)
    for k in keys or ("revision",):
        if entity.attrs.get(k) not in (None, ""):
            return k, str(entity.attrs[k])
    return None


def pins(graph, cfg, kind: str, links: list[dict]) -> dict:
    """Revision pins for a new entry: key attribute of each applies_to entity, plus the
    solver constant for lessons and verifications."""
    out: dict[str, str] = {}
    for ln in links or []:
        if ln.get("rel") != "applies_to":
            continue
        ent = graph.nodes.get(graph.resolve(ln.get("to", "")) or "")
        if ent is not None and ent.kind == "entity":
            kv = _key_value(ent, getattr(cfg, "pack_set", None))
            if kv:
                out[ent.id] = kv[1]
    solver = (cfg.constants or {}).get("solver") if cfg is not None else None
    if solver and kind in PIN_SOLVER_KINDS:
        out["solver"] = solver
    return out


def revision_changes(e: Entry, graph, cfg) -> list[str]:
    out = []
    for key, pinned in (e.applies_to_revision or {}).items():
        if key == "solver":
            cur = (cfg.constants or {}).get("solver", "")
        else:
            ent = graph.nodes.get(graph.resolve(key) or "")
            kv = _key_value(ent, getattr(cfg, "pack_set", None)) if ent is not None else None
            cur = kv[1] if kv else ""
        if cur and str(cur) != str(pinned):
            out.append(f"{key} {pinned}→{cur}")
    return out


def revision_flag(e: Entry, graph, cfg) -> str:
    ch = revision_changes(e, graph, cfg)
    return f"⚠ revision changed ({', '.join(ch)})" if ch else ""


# ---- dates in text -------------------------------------------------------------------------------
_ISO = re.compile(r"\b(20\d\d|19\d\d)-(\d\d)(?:-(\d\d))?\b")
_REL = re.compile(r"\b(yesterday|last week|last month|last year|(\d+)\s+(day|week|month|year)s?\s+ago)\b", re.I)
_MONTHS = {m: i for i, m in enumerate(("january february march april may june july august september "
                                       "october november december").split(), 1)}
_MONTH_RE = re.compile(r"\b(" + "|".join(_MONTHS) + r"|" + "|".join(m[:3] for m in _MONTHS) + r")\.?\s+(\d{4})\b", re.I)
_BEFORE_REV = re.compile(r"\bbefore\s+(?:rev(?:ision)?\.?\s*)([A-Z0-9]{1,4})\b", re.I)


def parse_when(text: str, now: dt.date | None = None) -> dict:
    """{"as_of": "YYYY-MM-DD"|"", "history": bool, "before_revision": str}."""
    now = now or dt.date.today()
    as_of = ""
    m = _ISO.search(text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3) or 1)
        try:
            as_of = dt.date(y, mo, d).isoformat()
        except ValueError:
            as_of = ""
    if not as_of:
        m = _MONTH_RE.search(text)
        if m:
            mo = _MONTHS.get(m.group(1).lower()) or next(v for k, v in _MONTHS.items() if k.startswith(m.group(1).lower()[:3]))
            as_of = dt.date(int(m.group(2)), mo, 1).isoformat()
    if not as_of:
        m = _REL.search(text)
        if m:
            w = m.group(1).lower()
            if w == "yesterday":
                delta = dt.timedelta(days=1)
            elif w.startswith("last "):
                delta = {"week": dt.timedelta(days=7), "month": dt.timedelta(days=30),
                         "year": dt.timedelta(days=365)}[w.split()[1]]
            else:
                n, unit = int(m.group(2)), m.group(3).lower()
                delta = dt.timedelta(days=n * {"day": 1, "week": 7, "month": 30, "year": 365}[unit])
            as_of = (now - delta).isoformat()
    rev = _BEFORE_REV.search(text)
    return {"as_of": as_of, "history": bool(as_of or rev or HISTORY_WORDS.search(text)),
            "before_revision": rev.group(1).upper() if rev else ""}


def strip_when(text: str) -> str:
    """The query without its time words, for searching ("previously", "as of 2026-03", …)."""
    for rx in (HISTORY_WORDS, _ISO, _MONTH_RE, _REL, _BEFORE_REV):
        text = rx.sub(" ", text)
    return " ".join(text.split())


def before_revision_date(entries: list[Entry], entity_hint: set[str], rev: str) -> str:
    """The day before the first entry pinned to revision `rev` (of the hinted entities)."""
    days = [start(e) for e in entries for k, v in (e.applies_to_revision or {}).items()
            if str(v).upper() == rev and (not entity_hint or k in entity_hint) and start(e)]
    if not days:
        return ""
    d = dt.date.fromisoformat(min(days)) - dt.timedelta(days=1)
    return d.isoformat()


# ---- timeline -----------------------------------------------------------------------------------
def timeline(mem, entity_id: str) -> list[dict]:
    """Chronological events for an entity: entries linked to it (any status), their
    supersedes/deprecations, evidence recordings and re-verifications, runs, journals."""
    g = mem.graph
    eid = g.resolve(entity_id)
    if not eid:
        return []
    related = {nb for _, nb, _ in g.edges(eid)}
    # successors/predecessors of related entries belong to the story too
    frontier = list(related)
    while frontier:
        cur = frontier.pop()
        for edge, nb, _ in g.edges(cur):
            if edge.rel == "supersedes" and nb not in related:
                related.add(nb)
                frontier.append(nb)
    ev: list[dict] = []
    ent = g.nodes[eid]
    ev.append({"date": (ent.created or "")[:10], "id": eid, "what": f"entity created: {ent.title}"})
    for i in related:
        e = g.nodes.get(i)
        if e is None or e.status == "proposed":
            continue
        if e.kind == "journal":
            ev.append({"date": (e.attrs.get("day") or e.created)[:10], "id": e.id, "what": f"session: {e.section('Goal')[:120] or e.title}"})
            continue
        ev.append({"date": start(e), "id": e.id, "what": f"{e.kind} {e.title}"
                   + (f" (supersedes {e.supersedes})" if e.supersedes else "")})
        if e.status == "superseded":
            ev.append({"date": end(e), "id": e.id, "what": f"{e.id} superseded by {e.superseded_by or '?'}"})
        elif e.status == "deprecated":
            ev.append({"date": end(e), "id": e.id, "what": f"{e.id} deprecated"})
        for x in e.evidence:
            if x.get("recorded"):
                ev.append({"date": str(x["recorded"])[:10], "id": e.id, "what": f"evidence recorded: {x.get('path')}"})
        for m in re.finditer(r"verified_on:?\s*(\d{4}-\d\d-\d\d)(.*)", e.section("Verification log")):
            ev.append({"date": m.group(1), "id": e.id, "what": f"re-verified{m.group(2).strip(' —-:')[:80] and ': ' + m.group(2).strip(' —-:')[:80]}"})
        for q in e.quantities:
            if q.get("run"):
                ev.append({"date": start(e), "id": e.id, "what": f"run {q['run']}: {q.get('name')} = {q.get('value')} {q.get('unit', '')}".strip()})
    seen, out = set(), []
    for x in sorted(ev, key=lambda x: (x["date"] or "9999", x["id"])):
        key = (x["date"], x["id"], x["what"])
        if key not in seen:
            seen.add(key)
            out.append(x)
    return out


def render_timeline(mem, entity_id: str) -> str:
    rows = timeline(mem, entity_id)
    if not rows:
        return f"No entity {entity_id}." if not mem.graph.resolve(entity_id) else "No events."
    g = mem.graph
    ent = g.nodes[g.resolve(entity_id)]
    out = [f"## Timeline: {ent.title} ({ent.id})", ""]
    for r in rows:
        out.append(f"- {r['date'] or '????-??-??'} [[{r['id']}]] {r['what']}")
    flags = [f"- ⚠ [[{e.id}]] {e.title}: {', '.join(ch)}" for e in g.nodes.values()
             if e.status == "accepted" and (ch := revision_changes(e, g, mem.cfg))
             and any(nb == ent.id for _, nb, _ in g.edges(e.id))]
    if flags:
        out += ["", "Revision changed since recorded:"] + flags
    return "\n".join(out)
