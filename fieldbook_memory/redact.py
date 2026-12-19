"""Secret redaction, applied to everything FieldBook writes.

Used by the observer's preprocessing (transcripts), Store writes (every entry),
proposals, team promotion, imports and the pre-commit guard. A match is
replaced by REDACTED; IDs, link targets and evidence paths are never touched.

    [security]
    redact = true        # default; false turns off redaction of entry writes

Rules are deliberately specific (known token formats, credentials in URLs,
`key = value` assignments whose value looks like a secret) so ordinary prose
in notes is left alone.
"""
from __future__ import annotations

import re

REDACTED = "[REDACTED]"

# value of a `password = …` style assignment: quoted (≥4 chars), or unquoted with
# ≥6 chars including a digit or symbol (so "token: the parser" is not a secret)
_VALUE = r"(\"[^\"\n]{4,}\"|'[^'\n]{4,}'|(?=[^\s,;'\"]*[\d_\-/+=.!@#$%^&*])[^\s,;'\"]{6,})"

RULES: list[tuple[str, re.Pattern, str]] = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
                               re.S), REDACTED),
    ("openai-anthropic-key", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), REDACTED),
    ("stripe-key", re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}"), REDACTED),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), REDACTED),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"), REDACTED),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}"), REDACTED),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}"), REDACTED),
    ("huggingface-token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"), REDACTED),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), REDACTED),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), REDACTED),
    ("bearer-header", re.compile(r"(?i)\b(authorization\s*:\s*bearer\s+)[^\s\"']+"), r"\1" + REDACTED),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+(?!\[REDACTED\])[A-Za-z0-9._\-]{16,}"), "Bearer " + REDACTED),
    ("url-credentials", re.compile(r"(\b[a-z][a-z0-9+.\-]*://[^\s:/@]+:)(?!\[REDACTED\])[^\s@/]+(@)"),
     r"\1" + REDACTED + r"\2"),
    ("npm-token", re.compile(r"(_authToken\s*=\s*)(?!\[REDACTED\])\S+"), r"\1" + REDACTED),
    ("assignment", re.compile(r"(?i)\b(password|passwd|pwd|token|secret|client[_-]?secret|api[_-]?key|"
                              r"access[_-]?key|auth[_-]?token)(\s*[=:]\s*)(?!\[REDACTED\])" + _VALUE),
     r"\1\2" + REDACTED),
]


def redact(text: str) -> str:
    return redact_count(text)[0]


def redact_count(text: str) -> tuple[str, int]:
    if not text:
        return text, 0
    total = 0
    for _name, pat, rep in RULES:
        text, n = pat.subn(rep, text)
        total += n
    return text, total


def find(text: str) -> list[tuple[str, int]]:
    """(rule name, line number) for every secret in text; nothing is changed."""
    out = []
    for name, pat, _rep in RULES:
        for m in pat.finditer(text or ""):
            if REDACTED in m.group(0):
                continue
            out.append((name, text.count("\n", 0, m.start()) + 1))
    return sorted(set(out), key=lambda t: (t[1], t[0]))


def _deep(v, counter: list[int]):
    if isinstance(v, str):
        s, n = redact_count(v)
        counter[0] += n
        return s
    if isinstance(v, list):
        return [_deep(x, counter) for x in v]
    if isinstance(v, dict):
        return {k: _deep(x, counter) for k, x in v.items()}
    return v


def entry(e) -> int:
    """Redact an Entry in place (text fields only). Returns the number of secrets replaced."""
    c = [0]
    e.title = _deep(e.title, c)
    e.body = _deep(e.body, c)
    e.signatures = _deep(e.signatures, c)
    e.aliases = _deep(e.aliases, c)
    e.attrs = _deep(e.attrs, c)
    e.quantities = _deep(e.quantities, c)
    e.links = [dict(ln, note=_deep(ln["note"], c)) if isinstance(ln.get("note"), str) else ln for ln in e.links]
    if c[0] and e.kind != "entity" and "redacted" not in e.tags:
        e.tags = list(e.tags) + ["redacted"]
    return c[0]


def proposal(p) -> int:
    """Redact a Proposal in place. Returns the number of secrets replaced."""
    c = [0]
    for f in ("title", "statement", "rationale", "cause", "fix", "note"):
        setattr(p, f, _deep(getattr(p, f), c))
    p.signatures = _deep(p.signatures, c)
    p.quantities = _deep(p.quantities, c)
    p.evidence = [dict(x, quote=_deep(x.get("quote", ""), c)) if isinstance(x, dict) else x for x in p.evidence]
    p.rationale_evidence = [dict(x, quote=_deep(x.get("quote", ""), c)) if isinstance(x, dict) else x
                            for x in p.rationale_evidence]
    return c[0]


SCAN_SUFFIXES = (".md", ".jsonl", ".json", ".toml")


def scan(mem_dir, fix: bool = False, extra=()) -> list[str]:
    """Report (and with fix=True, redact in place) secrets in every vault file,
    including proposals, journals and the raw inbox, plus any `extra` files
    (AGENTS.md). Returns one line per file."""
    from pathlib import Path
    out = []
    files = [p for p in Path(mem_dir).rglob("*") if p.is_file() and p.suffix in SCAN_SUFFIXES
             and ".cache" not in p.parts]
    files += [Path(x) for x in extra if Path(x).is_file()]
    for p in sorted(files):
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found = find(text)
        if not found:
            continue
        where = ", ".join(f"{name} line {ln}" for name, ln in found[:6]) + (" …" if len(found) > 6 else "")
        if fix:
            new, n = redact_count(text)
            p.write_text(new, encoding="utf-8", newline="\n")
            out.append(f"{p}: redacted {n} ({where})")
        else:
            out.append(f"{p}: {where}")
    return out
