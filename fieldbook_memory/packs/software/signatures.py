"""Software error signatures: Python tracebacks, pytest failures, GitLab CI job logs."""
from __future__ import annotations

import re

from ...lessons import normalize

_EXC = re.compile(r"^(?:[\w.]+\.)?([A-Z]\w*(?:Error|Exception|Exit|Interrupt|Warning)|Exception)(?::\s*(.*))?$")
_PYTEST = re.compile(r"^(?:FAILED|ERROR) (\S+?)(?:\s+-\s+(.*))?$")
_PYTEST_E = re.compile(r"^E\s{2,}(\w*(?:Error|Exception)\b.*)$")
_CI = re.compile(r"^(?:ERROR: Job failed: .*|ERROR: .*|\$ .* returned exit code \d+|.*: command not found|"
                 r"Cleaning up project directory and file based variables)$")


def _add(out, seen, sev, text, sig_src):
    sig = normalize(sig_src)
    if sig and len(sig) >= 4 and sig not in seen:
        seen.add(sig)
        out.append({"severity": sev, "text": text.strip()[:500], "signature": sig})


def python_traceback(text: str) -> list[dict]:
    """The exception line that ends each traceback (the type keeps its name)."""
    out, seen = [], set()
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if not ln.startswith("Traceback (most recent call last)"):
            continue
        for j in range(i + 1, min(len(lines), i + 400)):
            m = _EXC.match(lines[j].strip())
            if m and not lines[j].startswith((" ", "\t")):
                exc, msg = m.group(1), m.group(2) or ""
                _add(out, seen, "ERROR", lines[j], f"{exc.lower()} {msg}")
                break
    return out


def pytest_failures(text: str) -> list[dict]:
    out, seen = [], set()
    for ln in text.splitlines():
        s = ln.rstrip()
        m = _PYTEST.match(s)
        if m and "::" in m.group(1):
            _add(out, seen, "ERROR", s, m.group(2) or "test failed")
            continue
        m = _PYTEST_E.match(s)
        if m:
            _add(out, seen, "ERROR", s, m.group(1))
    return out


def gitlab_ci(text: str) -> list[dict]:
    out, seen = [], set()
    for ln in text.splitlines():
        s = re.sub(r"^\S*section_(?:start|end):\d+:\S+\s*", "", ln.strip())
        if s.startswith("Cleaning up"):
            continue
        if _CI.match(s):
            _add(out, seen, "ERROR", s, s)
    return out
