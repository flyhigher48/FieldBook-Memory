"""Evidence-derived confidence.

    confidence = sigmoid(a·log1p(quotes + runs + docs) − b·contradictions − c·age_without_support)

  quotes          quoted messages in the entry's Evidence section (observer provenance)
  runs            verifications linked to it (verified_by / verifies) + passed quantities
                  of its own + recorded run/result evidence files
  docs            evidence files + derived_from links to document entities
  contradictions  accepted entries linked to it by `contradicts` (either direction)
  age             years since its newest support (or since it was written, if none)

Nothing here is stored: confidence is computed on read, like staleness. A
reviewed entry with no recorded support sits at 0.5 (●●○). It shows as dots and
scales retrieval by confidence_factor ∈ [0.75, 1.25], which is neutral at 0.5.
"""
from __future__ import annotations

import datetime as dt
import math
import re

from .store import Entry

A, B, C = 1.0, 1.5, 0.5
RUN_SUFFIXES = (".odb", ".dat", ".msg", ".sta", ".out", ".log", ".csv", ".json")
_QUOTE = re.compile(r"“[^”]+”|^>\s*\S", re.M)


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _date(s: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def support(e: Entry, graph=None) -> dict:
    ev = e.section("Evidence") if e.body else ""
    quotes = len(_QUOTE.findall(ev))
    files = [x for x in e.evidence if isinstance(x, dict)]
    runs = sum(1 for x in files if str(x.get("path", "")).lower().endswith(RUN_SUFFIXES))
    docs = len(files) - runs
    runs += sum(1 for q in e.quantities if isinstance(q, dict) and q.get("passed") is True)
    contradictions = 0
    dates = [_date(x.get("recorded", "")) for x in files]
    if graph is not None and e.id in graph.nodes:
        for edge, nb, _direction in graph.edges(e.id):
            if edge.proposed:
                continue
            n = graph.nodes.get(nb)
            if n is None or n.status != "accepted":
                continue
            if edge.rel == "contradicts":
                contradictions += 1
            elif edge.rel in ("verified_by", "verifies") and n.kind == "verification":
                runs += 1
                dates.append(_date(n.updated or n.created))
            elif edge.rel == "derived_from" and n.kind == "entity":
                docs += 1
    dates = [d for d in dates if d]
    newest = max(dates, default=None) if (quotes or runs or docs) else None
    base = _date(e.updated or e.created) or dt.date.today()
    if newest is None or newest < base:
        newest = base if (quotes or runs or docs) else (newest or base)
    age_y = max(0.0, (dt.date.today() - newest).days / 365.0)
    return {"quotes": quotes, "runs": runs, "docs": docs,
            "contradictions": contradictions, "age_years": round(age_y, 2)}


def score(e: Entry, graph=None) -> float:
    s = support(e, graph)
    n = s["quotes"] + s["runs"] + s["docs"]
    return sigmoid(A * math.log1p(n) - B * s["contradictions"] - C * s["age_years"])


def dots(c: float) -> str:
    return "●○○" if c < 0.4 else ("●●○" if c < 0.7 else "●●●")


def factor(c: float) -> float:
    """Ranking multiplier: 0.75 (no confidence) … 1.25 (certain); 1.0 at 0.5."""
    return 0.75 + 0.5 * max(0.0, min(1.0, c))


def explain(e: Entry, graph=None) -> str:
    s = support(e, graph)
    c = score(e, graph)
    return (f"confidence {c:.2f} {dots(c)} — quotes {s['quotes']}, runs {s['runs']}, docs {s['docs']}, "
            f"contradictions {s['contradictions']}, {s['age_years']} y since newest support")
