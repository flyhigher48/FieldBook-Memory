"""memory_ask: an answer built only from reviewed memory, with mandatory citations.

  1. plan + select as for context packs (as_of honoured), top `max_sources` entries
     the `ask` classification cap allows, plus entity pages of named entities;
  2. the `draft` model answers from those sources only, every sentence ending in
     [ID] citations, and lists what the sources do not say (gaps);
  3. every sentence is checked: no citation, a cited ID that is not a source, or a
     number that is not in the cited sources → the sentence is removed and noted;
  4. without a model the answer is extractive: the top sources' own summaries.

Never writes memory.
"""
from __future__ import annotations

import re

from . import confidence, planner, retrieval
from .entity_pages import pack_text as page_text

CITE = re.compile(r"\[((?:[A-Z]{2,8}:)?G?[A-Z]{1,2}-\d{3,}|[a-z_]+-[a-z0-9][a-z0-9-]*)\]")
NUM = re.compile(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?(?![\w])")
SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])|\n+")

SYSTEM = (
    "Answer the question using ONLY the numbered memory sources. End every sentence with the [ID] of each "
    "source it relies on, e.g. 'Fillets are meshed with C3D10M [D-0002].' Copy numbers exactly as the sources "
    "give them. Do not use outside knowledge. If the sources do not answer part of the question, say so in "
    "`gaps` instead of guessing. Return {\"answer\": \"...\", \"gaps\": [\"...\"]}.")


def _nums(text: str) -> set[float]:
    out = set()
    for m in NUM.finditer(text):
        try:
            out.add(round(float(m.group(0).replace(",", ".")), 9))
        except ValueError:
            pass
    return out


def _source_text(e) -> str:
    q = " ".join(f"{x.get('name', '')} {x.get('value', '')} {x.get('unit', '')} {x.get('criterion', '')}"
                 for x in e.quantities if isinstance(x, dict))
    return f"{e.title}\n{e.body}\n{q}"


def sources(mem, question: str, as_of: str = "", max_sources: int = 12) -> tuple[list, str]:
    g = mem.graph
    p = planner.plan(question, g)
    if as_of:
        p.as_of = as_of
    sel, reason = retrieval.select(question, g, mem.cfg, root=mem.root, embed_index=mem._embed_index(),
                                   plan=p, usage=mem.usage)
    cl = mem.cfg.classification
    ranked = sorted(sel.values(), key=lambda s: -s.rank)
    out = []
    for sc in ranked:
        e = g.nodes[sc.id]
        if not cl.allows(e.level, "ask"):
            continue
        if e.kind == "entity" and not page_text(e):
            continue
        out.append(e)
        if len(out) >= max_sources:
            break
    return out, reason


def check(answer: str, srcs: list) -> tuple[list[str], list[str]]:
    """(kept sentences, notes on removed ones)."""
    by_id = {e.id: e for e in srcs}
    kept, removed = [], []
    for s in (x.strip() for x in SENT.split(answer or "")):
        if not s:
            continue
        cites = CITE.findall(s)
        if not cites:
            removed.append(f"uncited: {s}")
            continue
        bad = [c for c in cites if c not in by_id]
        if bad:
            removed.append(f"cites {', '.join(bad)}, not a source: {s}")
            continue
        src = _nums(" ".join(_source_text(by_id[c]) for c in cites))
        missing = [x for x in _nums(CITE.sub(" ", s)) if x not in src]
        if missing:
            removed.append(f"number {missing[0]:g} not in {', '.join(cites)}: {s}")
            continue
        kept.append(s)
    return kept, removed


def ask(mem, question: str, as_of: str = "", max_sources: int = 12, llm=None) -> dict:
    max_sources = max(1, min(int(max_sources or 12), 30))
    srcs, reason = sources(mem, question, as_of, max_sources)
    g = mem.graph
    meta = [{"id": e.id, "kind": e.kind, "title": e.title, "status": e.status,
             "confidence": round(confidence.score(e, g), 2)} for e in srcs]
    if not srcs:
        return {"answer": "", "sources": [], "gaps": [f"Memory has nothing on this ({reason})."],
                "removed": [], "model": ""}
    if llm is None:
        try:
            llm = mem.llm_for("draft")
        except Exception:
            llm = None
    if llm is not None and getattr(llm, "can_chat", False):
        body = "\n\n".join(
            f"[{e.id}] ({e.kind}, {e.status}{', valid until ' + e.valid_until[:10] if e.valid_until else ''}) "
            f"{e.title}\n{' '.join((page_text(e) if e.kind == 'entity' else _source_text(e)).split())[:900]}"
            for e in srcs)
        try:
            data = llm.chat_json(SYSTEM, f"Question: {question}\n\nSources:\n{body}", 900)
            answer = str(data.get("answer") or "")
            gaps = [str(x) for x in data.get("gaps") or [] if str(x).strip()]
            model = llm.model or "llm"
        except Exception as exc:
            answer, gaps, model = "", [f"model call failed ({exc}); extractive answer below"], ""
    else:
        answer, gaps, model = "", ["no answer model configured: extractive answer from the top sources"], ""
    if model:
        kept, removed = check(answer, srcs)
    else:
        kept, removed = [], []
    if not kept:
        kept = [f"{e.title}: {e.summary(200)} [{e.id}]" for e in srcs if e.kind != "entity"][:3]
        kept, _ = check(" ".join(kept), srcs) if kept else ([], [])
        kept = kept or [f"{e.title} [{e.id}]" for e in srcs[:3]]
        if model:
            gaps.append("no sentence of the model's answer passed the citation checks; extractive answer")
    cited = {c for s in kept for c in CITE.findall(s)}
    return {"answer": " ".join(kept), "sources": [m for m in meta if m["id"] in cited] or meta[:3],
            "gaps": gaps, "removed": removed, "model": model or "extractive"}


def render(r: dict) -> str:
    if not r["answer"]:
        return "\n".join(r["gaps"]) or "No answer."
    out = [r["answer"], "", "Sources:"]
    out += [f"- {s['id']} {confidence.dots(s['confidence'])} ({s['kind']}{'' if s['status'] == 'accepted' else ', ' + s['status']}) "
            f"{s['title']}" for s in r["sources"]]
    if r["gaps"]:
        out += ["", "Gaps:"] + [f"- {g}" for g in r["gaps"]]
    if r["removed"]:
        out += ["", f"Removed {len(r['removed'])} sentence(s) that failed the citation/number checks."]
    return "\n".join(out)
