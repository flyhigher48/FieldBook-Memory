"""Traceable tables for report and slide skills (md | csv | json).

Entries with `exportable: false`, or classified above `max_level_for.export`,
never leave the vault through this path. Presets come from the domain packs.
"""
from __future__ import annotations

import csv
import io
import json

from .evidence import StaleChecker
from .graph import Graph
from .store import Entry

STATEMENT = {"assumption": "Statement", "verification": "Conclusion", "decision": "Decision",
             "practice": "Rule", "lesson": "Symptom", "entity": "Description"}
BASIS = {"assumption": "Basis", "verification": "Method", "decision": "Rationale",
         "practice": "Why", "lesson": "Fix"}


def _one_line(text: str, n: int = 400) -> str:
    t = " ".join(text.split())
    return t if len(t) <= n else t[: n - 1] + "…"


def rows(graph: Graph, kinds=None, entity: str | None = None, tags=None,
         statuses=("accepted",), stale: StaleChecker | None = None, cfg=None) -> list[dict]:
    kinds = [k for k in (kinds or []) if k]
    tags = {t.lower() for t in (tags or []) if t}
    ent = graph.resolve(entity) if entity else None
    if entity and not ent:
        raise ValueError(f"unknown entity {entity!r}")
    out = []
    for e in sorted(graph.nodes.values(), key=lambda e: (e.kind, e.id)):
        if not e.exportable or (kinds and e.kind not in kinds) or e.kind in ("journal", "fact"):
            continue
        if cfg is not None and not cfg.classification.allows(e.level, "export"):
            continue
        if statuses and e.status not in statuses:
            continue
        if tags and not tags & {t.lower() for t in e.tags}:
            continue
        if ent and not any(nb == ent for _, nb, _ in graph.edges(e.id)):
            continue
        out.append(_row(e, graph, stale, cfg))
    return out


def _row(e: Entry, graph: Graph, stale: StaleChecker | None, cfg=None) -> dict:
    statement = e.section(STATEMENT.get(e.kind, "")) or e.summary()
    basis = e.section(BASIS.get(e.kind, "")) if e.kind in BASIS else ""
    if e.kind == "verification" and e.quantities:
        basis = "; ".join(
            f"{q.get('name', '')} = {q.get('value', '')} {q.get('unit', '')}"
            + (f" [{q['criterion']}]" if q.get("criterion") else "")
            + ("" if q.get("passed") is None else (" pass" if q.get("passed") else " FAIL"))
            for q in e.quantities)
    applies = sorted({nb for edge, nb, d in graph.edges(e.id)
                      if d == "out" and edge.rel in ("applies_to", "derived_from")})
    verified = sorted({nb for edge, nb, d in graph.edges(e.id) if d == "out" and edge.rel == "verified_by"})
    if stale is not None:
        state, _ = stale.entry_state(e)
        ev = {"none": "no evidence", "ok": "current", "changed": "CHANGED", "missing": "MISSING"}[state]
    else:
        ev = "n/a"
    qty = "; ".join(f"{q.get('name', '')} = {q.get('value', '')} {q.get('unit', '')}".strip()
                    + (f" [{q['criterion']}]" if q.get("criterion") else "") for q in e.quantities)
    passed = [q.get("passed") for q in e.quantities if q.get("passed") is not None]
    validity = e.section("Validity range")
    if e.valid_from or e.valid_until:
        validity = (validity + " " if validity else "") + f"({e.valid_from or '…'} → {e.valid_until or 'now'})"
    return {"id": e.id, "kind": e.kind, "title": e.title, "statement": _one_line(statement),
            "basis": _one_line(basis), "applies_to": ", ".join(applies),
            "verified_by": ", ".join(verified), "status": e.status, "evidence": ev,
            "validity": _one_line(validity), "objective": _one_line(e.section("Objective")),
            "quantities": qty, "passed": ("" if not passed else ("yes" if all(passed) else "NO")),
            "origin": e.origin or "manual", "level": e.level or (cfg.classification.default if cfg else "")}


COLUMNS = ["id", "title", "statement", "basis", "applies_to", "verified_by", "status", "evidence"]


def render(rs: list[dict], fmt: str = "md", title: str = "", columns=None) -> str:
    fmt = (fmt or "md").lower()
    cols = [c for c in (columns or COLUMNS) if not rs or c in rs[0]] or COLUMNS
    if fmt == "json":
        return json.dumps(rs, indent=2, ensure_ascii=False)
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=["kind"] + cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rs)
        return buf.getvalue()
    if fmt != "md":
        raise ValueError("fmt must be md, csv or json")
    esc = lambda s: str(s).replace("|", "\\|")
    out = [f"### {title}", ""] if title else []
    if not rs:
        return "\n".join(out + ["_No exportable entries._"])
    out.append("| " + " | ".join(c.replace("_", " ").title() if c != "id" else "ID" for c in cols) + " |")
    out.append("|" + "---|" * len(cols))
    for r in rs:
        out.append("| " + " | ".join(esc(r.get(c, "")) for c in cols) + " |")
    return "\n".join(out)
