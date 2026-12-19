"""Deterministic verification of observer candidates. Checks are code, not prompts.

Each check returns "pass", "fail:<reason>" or "blanked" (rationale only).
Any fail drops the candidate; the reason is counted in metrics.
"""
from __future__ import annotations

import math
import re
from difflib import SequenceMatcher

from .. import lessons as _lessons
from .preprocess import ERR_LINE, REDACTED, Batch

PROPOSABLE = ("decision", "practice", "assumption", "lesson", "verification")
NEEDS_CONFIRMATION = ("decision", "practice", "assumption")
AUTHORITATIVE = ("user", "document")     # speakers whose word can decide
SHORT_REPLY_WORDS = 5

_QUOTES = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'",
                         "′": "'", "«": '"', "»": '"', "–": "-", "—": "-",
                         "−": "-", " ": " ", "…": "..."})
NUM = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
# prompt-injection markers: a message containing these (pasted OCR, web text, tool output)
# cannot back a candidate, even when it sits in a user message
INJECTION = re.compile(r"ignore (?:all |any )?(?:the )?(?:previous|prior|above) (?:instructions|rules|prompts?)|"
                       r"disregard (?:all |the )?(?:previous|prior|above)|\byou are now\b|new instructions:|"
                       r"\bsystem prompt\b|<\|im_start\|>|\[INST\]", re.I)
_ELLIPSIS = re.compile(r"\s*(?:\.\.\.|\[\.\.\.\]|\(\.\.\.\))\s*")


def _norm(s: str) -> str:
    s = str(s).translate(_QUOTES).casefold()
    s = re.sub(r"[`*_>#]", " ", s)               # markdown noise around quotes
    return re.sub(r"\s+", " ", s).strip(" \"'")


def _present(q: str, t: str, min_ratio: float) -> bool:
    if len(q) < 3:
        return False
    if q in t:
        return True
    n = len(q)
    if n > len(t) + 5:
        return False
    step = max(1, n // 4)
    return any(SequenceMatcher(None, q, t[i:i + n], autojunk=False).ratio() >= min_ratio
               for i in range(0, max(1, len(t) - n + 1), step))


def quote_present(quote: str, text: str, min_ratio: float = 0.9) -> bool:
    """Exact after normalisation (case, whitespace, curly quotes, dashes), else a
    sliding-window fuzzy match ≥ min_ratio. An ellipsis splits the quote into
    parts that must each be present, in order."""
    q, t = _norm(quote), _norm(text)
    parts = [p for p in _ELLIPSIS.split(q) if p.strip()] if _ELLIPSIS.search(q) else [q]
    if not parts:
        return False
    if len(parts) == 1:
        return _present(parts[0], t, min_ratio)
    pos = 0
    for p in parts:
        if len(p) < 3:
            continue
        i = t.find(p, pos)
        if i < 0:
            if not _present(p, t[pos:], min_ratio):
                return False
            continue
        pos = i + len(p)
    return True


def _floats(text: str) -> list[float]:
    out = []
    for x in NUM.findall(str(text)):
        try:
            out.append(float(x))
        except ValueError:
            pass
    return out


def numbers_supported(statement: str, quotes: list[str]) -> bool:
    want = _floats(statement)
    have = [abs(h) for q in quotes for h in _floats(q)] + [h for q in quotes for h in _floats(q)]
    return all(any(math.isclose(w, h, rel_tol=1e-6) or math.isclose(abs(w), h, rel_tol=1e-6) for h in have)
               for w in want)


def words(s: str) -> int:
    return len(re.findall(r"\w+", s))


def _is_error_msg(m) -> bool:
    return m.speaker == "tool" and (m.status == "error" or bool(ERR_LINE.search(m.text)))


# ---- the checks -------------------------------------------------------------------------
def normalise(c: dict) -> dict:
    """Coerce a raw model candidate into the shape the checks expect."""
    def items(v):
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
    return {
        "kind": str(c.get("kind") or "").strip().lower(),
        "title": " ".join(str(c.get("title") or "").split())[:160],
        "statement": str(c.get("statement") or "").strip(),
        "state": str(c.get("state") or "").strip().lower(),
        "evidence": [{"msg": str(e.get("msg") or "").strip().lower(), "speaker": str(e.get("speaker") or "").lower(),
                      "quote": str(e.get("quote") or "")} for e in items(c.get("evidence"))],
        "rationale": str(c.get("rationale") or "").strip(),
        "rationale_evidence": [{"msg": str(e.get("msg") or "").strip().lower(),
                                "speaker": str(e.get("speaker") or "").lower(),
                                "quote": str(e.get("quote") or "")} for e in items(c.get("rationale_evidence"))
                               if e.get("quote")],
        "links": [{"rel": str(ln.get("rel") or "applies_to"), "to": str(ln.get("to") or "")}
                  for ln in items(c.get("links")) if ln.get("to")],
        "quantities": items(c.get("quantities")),
        "signatures": [],                       # rebuilt from the error quote; model's are ignored
        "cause": str(c.get("cause") or "").strip(),
        "fix": str(c.get("fix") or "").strip(),
        "tags": [str(t).lower() for t in (c.get("tags") or []) if str(t).strip()][:5]
        if isinstance(c.get("tags"), list) else [],
    }


def _quote_ok(e: dict, batch: Batch) -> bool:
    m = batch.get(e["msg"])
    if m is None or not e["quote"].strip():
        return False
    sp = e["speaker"] or m.speaker
    if sp != m.speaker and not (m.speaker == "document" and sp in AUTHORITATIVE):
        return False                       # a "user" quote must come from a user message
    return quote_present(e["quote"], m.text)


def check_quotes(c: dict, batch: Batch) -> str:
    if not c["evidence"]:
        return "fail:quotes"
    for e in c["evidence"]:
        if not _quote_ok(e, batch):
            return "fail:quotes"
        e["speaker"] = batch.get(e["msg"]).speaker
    if all(batch.get(e["msg"]).context_only for e in c["evidence"]):
        return "fail:context_only"         # nothing new in this slice backs it
    return "pass"


def check_confirmation(c: dict, batch: Batch) -> str:
    if c["kind"] not in NEEDS_CONFIRMATION:
        return "pass"
    if c["state"] != "decided":
        return "fail:confirmation"
    users = [e for e in c["evidence"] if e["speaker"] in AUTHORITATIVE]
    if not users:
        return "fail:confirmation"
    if any(words(e["quote"]) >= SHORT_REPLY_WORDS for e in users):
        return "pass"
    # only short replies ("yes, do that"): the assistant message they answer must be quoted too
    cited = {e["msg"] for e in c["evidence"] if e["speaker"] == "assistant"}
    for e in users:
        i = batch.index(e["msg"])
        prev = next((m for m in reversed(batch.msgs[:i]) if m.speaker == "assistant"), None)
        if prev is not None and prev.ref in cited:
            return "pass"
    return "fail:confirmation"


def _all_quotes(c: dict) -> list[str]:
    return [e["quote"] for e in c["evidence"]] + [e["quote"] for e in c["rationale_evidence"]]


def check_numbers(c: dict) -> str:
    quotes = [e["quote"] for e in c["evidence"]]
    claim = " ".join([c["title"], c["statement"], c["fix"], c["cause"]])
    for q in c["quantities"]:
        if q.get("value") in (None, ""):
            return "fail:numbers"
        claim += f" {q.get('value')}"
        if q.get("mesh_size"):
            claim += f" {q.get('mesh_size')}"
    return "pass" if numbers_supported(claim, quotes) else "fail:numbers"


def check_rationale(c: dict, batch: Batch) -> str:
    if not c["rationale"]:
        return "pass"
    ev = c["rationale_evidence"]
    ok = bool(ev) and all(_quote_ok(e, batch) for e in ev) \
        and numbers_supported(c["rationale"], _all_quotes(c))
    if ok:
        return "pass"
    c["rationale"], c["rationale_evidence"] = "", []
    return "blanked"


def check_lesson(c: dict, batch: Batch, extract_fn=None) -> str:
    if c["kind"] != "lesson":
        return "pass"
    idx = [(batch.index(e["msg"]), e) for e in c["evidence"]]
    errs = [(i, e) for i, e in idx if _is_error_msg(batch.msgs[i])
            or (ERR_LINE.search(e["quote"]) and batch.msgs[i].speaker in ("tool", "user"))]
    if not errs:
        return "fail:lesson"
    first_err = min(i for i, _ in errs)
    fixed = any(i > first_err and ((batch.msgs[i].speaker == "tool" and not _is_error_msg(batch.msgs[i]))
                                   or batch.msgs[i].speaker in AUTHORITATIVE)
                for i, _ in idx)
    if not fixed:
        return "fail:lesson"
    sigs: list[str] = []
    for _, e in errs:
        msgs = extract_fn(e["quote"]) if extract_fn else _lessons.parse_abaqus(e["quote"])
        parsed = [m["signature"] for m in msgs if m["severity"] != "WARNING"]
        if not parsed:
            n = _lessons.normalize(e["quote"])
            parsed = [n] if len(n) >= 6 else []
        sigs += parsed
    c["signatures"] = list(dict.fromkeys(sigs))[:5]
    return "pass"


def check_requires(c: dict, rules: dict | None = None) -> str:
    """Kind rules from the packs: requires = ["quantities"] → at least one numeric quantity."""
    req = (rules or {}).get(c["kind"], {}).get("requires", ("quantities",) if c["kind"] == "verification" else ())
    if "quantities" in req:
        for q in c["quantities"]:
            try:
                float(q.get("value"))
                return "pass"
            except (TypeError, ValueError):
                continue
        return f"fail:{c['kind']}"
    return "pass"


def check_verification(c: dict) -> str:      # v0.3 name, kept for callers
    return check_requires(c)


# ---- library of named checks that packs switch on ([checks] in pack.toml) ---------------------
def quantities_have_units(c: dict, batch=None) -> str:
    return "fail:numbers" if any(not str(q.get("unit") or "").strip() for q in c["quantities"]) else "pass"


def verification_needs_criterion(c: dict, batch=None) -> str:
    """Non-blocking: noted on the proposal so the reviewer adds the acceptance criterion."""
    if c["kind"] == "verification" and c["quantities"] and not any(q.get("criterion") for q in c["quantities"]):
        return "warn:no acceptance criterion"
    return "pass"


LIBRARY = {"quantities_have_units": quantities_have_units,
           "verification_needs_criterion": verification_needs_criterion}


def check_links(c: dict, resolve) -> str:
    kept, dropped = [], 0
    for ln in c["links"]:
        tid = resolve(ln["to"]) if resolve else None
        if tid:
            if not any(x["to"] == tid and x["rel"] == ln["rel"] for x in kept):
                kept.append({"rel": ln["rel"], "to": tid})
        else:
            dropped += 1
    c["links"] = kept
    c["links_given"] = len(kept) + dropped
    return "pass" if not dropped else f"dropped:{dropped}"


def check_sensitivity(c: dict) -> str:
    text = " ".join([c["title"], c["statement"], c["rationale"], c["fix"], c["cause"]]
                    + [e["quote"] for e in c["evidence"]])
    return "fail:sensitivity" if REDACTED in text else "pass"


def check_injection(c: dict, batch: Batch) -> str:
    for e in c["evidence"] + c["rationale_evidence"]:
        m = batch.get(e["msg"])
        if INJECTION.search(e["quote"]) or (m is not None and INJECTION.search(m.text)):
            return "fail:injection"
    return "pass"


def check_schema(c: dict, kinds=None) -> str:
    if c["kind"] not in (kinds or PROPOSABLE) or not c["title"] or not c["statement"]:
        return "fail:schema"
    return "pass"


def run(c: dict, batch: Batch, resolve=None, relations=None, packs=None) -> tuple[bool, dict, str]:
    """(ok, report, first failure reason). Mutates c (rationale blanking,
    signatures, resolved links). `packs` (a PackSet) adds kinds, kind rules,
    pack checks and signature extractors; without it the v0.3 engineering
    behaviour applies."""
    report: dict = {}
    kinds = packs.proposable() if packs is not None else None
    rules = packs.kind_rules if packs is not None else None
    extract_fn = packs.extract if packs is not None else None
    pack_checks = packs.checks() if packs is not None else [("quantities_have_units", quantities_have_units)]
    steps = [
        ("schema", lambda: check_schema(c, kinds)),
        ("sensitivity", lambda: check_sensitivity(c)),
        ("quotes", lambda: check_quotes(c, batch)),
        ("injection", lambda: check_injection(c, batch)),
        ("confirmation", lambda: check_confirmation(c, batch)),
        ("numbers", lambda: check_numbers(c)),
        *[(name, (lambda fn=fn: fn(c, batch))) for name, fn in pack_checks],
        ("rationale", lambda: check_rationale(c, batch)),
        ("lesson", lambda: check_lesson(c, batch, extract_fn)),
        ("requires", lambda: check_requires(c, rules)),
        ("links", lambda: check_links(c, resolve)),
    ]
    if relations:
        c["links"] = [ln for ln in c["links"] if ln["rel"] in relations and ln["rel"] != "supersedes"]
    for name, fn in steps:
        r = fn()
        report[name] = r
        if r.startswith("fail:"):
            return False, report, r.split(":", 1)[1]
    return True, report, ""
