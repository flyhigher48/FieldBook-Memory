"""Evidence links: files an entry is based on, with content hashes.

Staleness is computed on read and never written: if a file's hash no longer
matches, the entry is flagged "evidence changed" everywhere it is shown.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from .config import ProjectConfig
from .store import Entry, now

PARTIAL_CHUNK = 8 * 1024 * 1024


def rel_path(root: Path, path: str | Path) -> str:
    p = Path(path)
    if not p.is_absolute():
        p = root / p
    p = p.resolve()
    try:
        return p.relative_to(root.resolve()).as_posix()
    except ValueError:
        return p.as_posix()   # outside the repo: keep absolute


def abs_path(root: Path, rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else root / p


def fingerprint(path: Path, cfg: ProjectConfig) -> dict:
    """{"sha256","size","mode"}; mode is full | partial | path."""
    size = path.stat().st_size
    if path.suffix.lower() in cfg.skip_ext:
        return {"size": size, "mode": "path"}
    h = hashlib.sha256()
    with open(path, "rb") as f:
        if size <= cfg.hash_max_mb * 1024 * 1024:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
            mode = "full"
        else:
            h.update(f.read(PARTIAL_CHUNK))
            f.seek(max(0, size - PARTIAL_CHUNK))
            h.update(f.read(PARTIAL_CHUNK))
            h.update(str(size).encode())
            mode = "partial"
    return {"sha256": h.hexdigest(), "size": size, "mode": mode}


def record(root: Path, path: str, cfg: ProjectConfig) -> dict:
    p = abs_path(root, path)
    if not p.is_file():
        raise FileNotFoundError(f"evidence file not found: {path}")
    return {"path": rel_path(root, p), **fingerprint(p, cfg), "recorded": now()}


class StaleChecker:
    """Caches hashes by (path, mtime, size) so packs stay fast."""

    def __init__(self, root: Path, cfg: ProjectConfig):
        self.root, self.cfg = root, cfg
        self._cache: dict[str, tuple[tuple[int, int], dict | None]] = {}

    def current(self, rel: str) -> dict | None:
        p = abs_path(self.root, rel)
        try:
            st = os.stat(p)
        except OSError:
            return None
        sig = (st.st_mtime_ns, st.st_size)
        hit = self._cache.get(rel)
        if hit and hit[0] == sig:
            return hit[1]
        try:
            fp = fingerprint(p, self.cfg)
        except OSError:
            fp = None
        self._cache[rel] = (sig, fp)
        return fp

    def item_state(self, ev: dict) -> str:
        """ok | changed | missing"""
        cur = self.current(str(ev.get("path", "")))
        if cur is None:
            return "missing"
        if ev.get("sha256") and cur.get("sha256"):
            return "ok" if ev["sha256"] == cur["sha256"] else "changed"
        return "ok" if not ev.get("size") or ev.get("size") == cur.get("size") else "changed"

    def entry_state(self, e: Entry) -> tuple[str, list[str]]:
        """(ok|changed|missing|none, [paths that are not ok])"""
        if not e.evidence:
            return "none", []
        bad, worst = [], "ok"
        for ev in e.evidence:
            s = self.item_state(ev)
            if s != "ok":
                bad.append(f"{ev.get('path')} ({s})")
                worst = "changed" if s == "changed" or worst == "changed" else s
        return worst, bad

    revision = None    # optional callable(entry) -> "⚠ revision changed (…)" (set by Memory)

    def flag(self, e: Entry) -> str:
        state, _ = self.entry_state(e)
        out = ""
        if state == "changed":
            since = min((str(ev.get("recorded", ""))[:10] for ev in e.evidence if ev.get("recorded")),
                        default="")
            out = "⚠ evidence changed" + (f" since {since}" if since else "")
        elif state == "missing":
            out = "⚠ evidence missing"
        if self.revision is not None and e.applies_to_revision:
            try:
                rv = self.revision(e)
            except Exception:
                rv = ""
            if rv:
                out = (out + " " if out else "") + rv
        return out


def matches_focus(e: Entry, focus: list[str], root: Path) -> bool:
    if not focus or not e.evidence:
        return False
    want = set()
    for f in focus:
        want.add(rel_path(root, f).lower())
        want.add(Path(f).name.lower())
    for ev in e.evidence:
        p = str(ev.get("path", "")).lower()
        if p in want or Path(p).name in want:
            return True
    return False
