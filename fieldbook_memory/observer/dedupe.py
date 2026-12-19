"""Place a checked candidate relative to what is already known.

Outcomes (first match wins):
  merge        same claim as an OPEN proposal → its quotes are added there
  add_evidence same claim as an accepted entry → a low-noise proposal that only
               appends quotes to that entry
  conflict     contradicts an accepted entry (judge says so) → proposal that
               supersedes it on accept, shown first in review
  create       new knowledge
"""
from __future__ import annotations

from ..search import title_overlap

TITLE_SAME = 0.6
STATEMENT_SAME = 0.5
COSINE_RELATED = 0.75
MAX_JUDGED = 3


def _claim(c: dict) -> str:
    return f"{c['title']}. {c['statement']}"


def _same(c: dict, title: str, statement: str) -> bool:
    return title_overlap(c["title"], title) >= TITLE_SAME and \
        title_overlap(c["statement"], statement) >= STATEMENT_SAME


def _applies(links) -> set[str]:
    return {ln["to"] for ln in links or [] if ln.get("rel") == "applies_to" and ln.get("status") != "proposed"}


def place(mem, c: dict, judge_llm=None, open_props=None) -> dict:
    """{"action", "target", "note"}; action is merge|add_evidence|conflict|create."""
    open_props = mem.proposals.list("open") if open_props is None else open_props
    for p in open_props:
        if p.kind == c["kind"] and p.action in ("create", "supersede", "conflict") \
                and (_same(c, p.title, p.statement) or title_overlap(c["title"], p.title) >= 0.8):
            return {"action": "merge", "target": p.id, "note": ""}

    accepted = [e for e in mem.store.all() if e.kind == c["kind"] and e.status == "accepted"]
    for e in accepted:
        if _same(c, e.title, e.summary(600)):
            return {"action": "add_evidence", "target": e.id, "note": ""}

    # conflict candidates: same subject (shared applies_to target), similar title, or close embedding
    mine = _applies(c.get("links"))
    related: list[tuple[float, object]] = []
    for e in accepted:
        s = title_overlap(c["title"], e.title)
        if mine and mine & _applies(e.links):
            s = max(s, 0.7)
        if s >= 0.3:
            related.append((s, e))
    if len(related) < MAX_JUDGED and accepted:
        try:
            idx = mem._embed_index()
            cos = idx.scores(_claim(c), accepted) if idx else []
        except Exception:
            cos = []
        have = {id(e) for _, e in related}
        related += [(s, e) for s, e in zip(cos, accepted) if s >= COSINE_RELATED and id(e) not in have]
    related.sort(key=lambda t: -t[0])
    if judge_llm is not None and getattr(judge_llm, "can_chat", False):
        from . import judge
        for _, e in related[:MAX_JUDGED]:
            v, why = judge.contradicts(judge_llm, c, e)
            if v:
                return {"action": "conflict", "target": e.id,
                        "note": f"Contradicts {e.id} ({e.title}): {why}".strip()}
    return {"action": "create", "target": "", "note": ""}
