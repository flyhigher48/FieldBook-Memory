"""Error lessons (domain-neutral): normalise error messages to stable signatures
and match them against recorded lessons. Domain packs supply the extractors
(Abaqus and Slurm in engineering; tracebacks, pytest, CI in software)."""
from __future__ import annotations

import re
from pathlib import Path

from .search import bm25_texts
from .store import Entry

# Generic severity prefixes ("***ERROR:", "ERROR:", "FATAL") stripped before normalising.
_HEAD = re.compile(r"^\s*(?:\*{3}\s*)?(ERROR|WARNING|NOTE|FATAL)\b\s*:?\s*(.*)$", re.I)
_GENERIC = re.compile(r"\b(?:error|exception|fatal|failed|failure|aborted|segmentation fault|traceback)\b", re.I)

_PATH = re.compile(r"(?:[a-zA-Z]:)?(?:[\\/][\w.\- ]+)+\.\w+|[\w.\-]+\.(?:inp|odb|cae|msg|sta|dat|log|for|py)\b", re.I)
_INSTANCE = re.compile(r"\b[\w\-]+-\d+(?:\.\d+)+\b")          # PART-1-1.123  (instance.node)
_QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?")
_ID_WORDS = re.compile(r"\b(node|nodes|element|elements|elem|instance|set|surface|step|increment|"
                       r"attempt|iteration|dof|degree of freedom)\s+[#:]?\s*(?=[\w\-.]*\d)[\w\-.]+", re.I)


def normalize(line: str) -> str:
    """Stable signature: lowercase; drop severity prefix, file paths, quoted
    names, instance/node/element ids and numbers."""
    s = line.strip()
    m = _HEAD.match(s)
    if m:
        s = m.group(2)
    s = _PATH.sub(" ", s)
    s = _QUOTED.sub(" ", s)
    s = _INSTANCE.sub(" ", s)
    s = _ID_WORDS.sub(lambda mm: mm.group(1).lower() + " ", s)
    s = _NUMBER.sub(" ", s)
    s = s.lower()
    s = re.sub(r"[^a-z/ ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def generic_extract(text: str, max_messages: int = 20) -> list[dict]:
    """Fallback when no pack extractor finds anything: lines that look like errors."""
    out, seen = [], set()
    for ln in text.splitlines():
        if _GENERIC.search(ln):
            sig = normalize(ln)
            if len(sig) >= 6 and sig not in seen:
                seen.add(sig)
                out.append({"severity": "ERROR", "text": ln.strip()[:500], "signature": sig})
        if len(out) >= max_messages:
            break
    return out


def extract(text: str, extractors=None, max_messages: int = 40) -> list[dict]:
    """Run the packs' signature extractors (errors first); generic fallback."""
    out, seen = [], set()
    for fn in extractors or []:
        try:
            msgs = fn(text)
        except Exception:
            continue
        for m in msgs:
            if m.get("signature") and m["signature"] not in seen:
                seen.add(m["signature"])
                out.append(m)
    if not out:
        out = generic_extract(text)
    order = {"ERROR": 0, "PHRASE": 1, "WARNING": 2}
    out.sort(key=lambda d: order.get(d.get("severity"), 3))
    return out[:max_messages]


def parse_abaqus(text: str, max_messages: int = 40) -> list[dict]:
    """Compatibility shim (v0.2/v0.3 API): the Abaqus parser now lives in the engineering pack."""
    from .packs.engineering.abaqus import extract as _abaqus
    return _abaqus(text, max_messages)


def read_log(path: Path, tail_bytes: int = 2_000_000) -> str:
    """Tail of a (possibly huge) solver file."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        if size > tail_bytes:
            f.seek(size - tail_bytes)
        return f.read().decode("utf-8", errors="replace")


def _sig_hit(lesson_sig: str, log_sigs: list[str], log_norm: str) -> bool:
    s = normalize(lesson_sig)
    if len(s) < 6:
        return False
    return any(s == ls or s in ls or (len(ls) >= 12 and ls in s) for ls in log_sigs) or s in log_norm


def match(log_text: str, lessons: list[Entry], limit: int = 3,
          bm25_floor: float = 1.5, extractors=None) -> list[dict]:
    """[{"entry", "score", "why"}] best first. Exact signature hit → 1.0;
    otherwise BM25 over Symptom + signatures, squashed into (0, 0.9)."""
    msgs = extract(log_text, extractors) if extractors is not None else parse_abaqus(log_text)
    log_sigs = [m["signature"] for m in msgs]
    log_norm = normalize(log_text[-20000:])
    query = " ".join(log_sigs) or log_norm[-4000:]
    lessons = [e for e in lessons if e.kind == "lesson" and e.status in ("accepted", "proposed")]
    if not lessons or not query.strip():
        return []
    texts = [f"{e.title} {e.section('Symptom')} {' '.join(e.signatures)} {' '.join(e.signatures)}"
             for e in lessons]
    kw = bm25_texts(query, texts)
    hits = []
    for e, k in zip(lessons, kw):
        exact = next((s for s in e.signatures if _sig_hit(s, log_sigs, log_norm)), None)
        if exact:
            hits.append({"entry": e, "score": 1.0, "why": f"signature “{exact}”"})
        elif k >= bm25_floor:
            hits.append({"entry": e, "score": round(0.9 * k / (k + 3.0), 3), "why": f"keyword match ({k:.1f})"})
    hits.sort(key=lambda h: (-h["score"], h["entry"].status != "accepted", h["entry"].id))
    return hits[:limit]
