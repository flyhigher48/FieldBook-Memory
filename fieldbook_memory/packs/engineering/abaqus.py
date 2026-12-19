"""Abaqus .msg/.sta/.dat/.log signatures (engineering pack)."""
from __future__ import annotations

import re

from ...lessons import normalize

# Phrases worth catching even when they are not on a ***ERROR line
# (.sta files and solver summaries print them bare).
KNOWN_PHRASES = [
    r"too many attempts made for this increment",
    r"excessive distortion",
    r"negative eigenvalues?",
    r"zero pivot",
    r"numerical singularit(?:y|ies)",
    r"time increment required is less than the minimum",
    r"overclosure",
    r"convergence (?:is )?judged unlikely",
    r"the solution appears to be diverging",
    r"(?:did|does) not converge",
    r"analysis (?:has been )?(?:aborted|terminated)",
    r"the analysis has not been completed",
    r"abaqus/\w+ (?:exited|aborted) with errors?",
    r"element .*? is distorted",
    r"severe discontinuity iterations",
    r"contact chatter",
    r"rigid body motion",
    r"unconnected regions",
    r"material .*? not found",
]
_PHRASE_RE = re.compile("|".join(f"(?:{p})" for p in KNOWN_PHRASES), re.I)
_HEAD = re.compile(r"^\s*\*{3}\s*(ERROR|WARNING|NOTE)\b\s*:?\s*(.*)$", re.I)


def extract(text: str, max_messages: int = 40) -> list[dict]:
    """Messages as [{"severity","text","signature"}], ***ERROR first.
    A ***ERROR/***WARNING block continues over the following non-blank,
    indented lines (the .msg/.dat wrapping)."""
    out: list[dict] = []
    seen: set[str] = set()
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = _HEAD.match(lines[i])
        if m:
            sev = m.group(1).upper()
            parts = [m.group(2).strip()]
            j = i + 1
            while j < len(lines) and lines[j].strip() and not _HEAD.match(lines[j]) \
                    and (lines[j][:1].isspace() or len(parts) < 2) and len(parts) < 8:
                parts.append(lines[j].strip())
                j += 1
            msg = " ".join(p for p in parts if p)
            sig = normalize(msg)
            if sev != "NOTE" and sig and sig not in seen:
                seen.add(sig)
                out.append({"severity": sev, "text": msg[:500], "signature": sig})
            i = j
            continue
        for pm in _PHRASE_RE.finditer(lines[i]):
            sig = normalize(pm.group(0))
            if sig and sig not in seen:
                seen.add(sig)
                out.append({"severity": "PHRASE", "text": lines[i].strip()[:500], "signature": sig})
        i += 1
    order = {"ERROR": 0, "PHRASE": 1, "WARNING": 2}
    out.sort(key=lambda d: order.get(d["severity"], 3))
    return out[:max_messages]
