"""Slurm / HPC job-log signatures (sbatch .out/.err files, sacct output)."""
from __future__ import annotations

import re

from ...lessons import normalize

PATTERNS = [
    r"slurmstepd: error: .*",
    r"srun: error: .*",
    r"DUE TO TIME LIMIT",
    r"CANCELLED AT \S+ DUE TO \w+",
    r"oom[-_ ]kill(?:ed)? .*|Out Of Memory|out-of-memory",
    r"Exceeded job memory limit",
    r"Detected \d+ oom-kill event",
    r"NODE_FAIL|Node failure",
    r"Batch job submission failed: .*",
    r"Job violates accounting/QOS policy.*",
]
_RE = re.compile("|".join(f"(?:{p})" for p in PATTERNS), re.I)


def extract(text: str) -> list[dict]:
    out, seen = [], set()
    for line in text.splitlines():
        m = _RE.search(line)
        if not m:
            continue
        sig = normalize(m.group(0))
        if sig and sig not in seen:
            seen.add(sig)
            out.append({"severity": "ERROR", "text": line.strip()[:500], "signature": sig})
    return out
