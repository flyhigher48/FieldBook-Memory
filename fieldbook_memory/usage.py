"""Usage feedback: which injected entries does the agent actually use?

  .agent-memory/.cache/usage.jsonl     raw events (gitignored, pruned after 30 days)
  .agent-memory/usage_summary.json     per-ID counts (committed; drives ranking)

An entry counts as *injected* once per (session, query). It counts as *used*
when, within the same turn (20 min window), the agent calls memory_get /
memory_neighbors / memory_timeline on it, or writes its ID in a message or a
file, or the user accepts a proposal that cites it.

usage_factor = clamp(0.5, 1.5, (used + 1) / (injected · base_rate + 1))
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import threading
import time
from pathlib import Path

from .store import _locked

LOG_DAYS = 30
TURN_S = 20 * 60
FLUSH_S = 5.0
DEFAULT_BASE_RATE = 0.3
ID_IN_TEXT = re.compile(r"(?<![\w-])((?:[A-Z]{2,8}:)?G?[A-Z]{1,2}-\d{3,}(?:-[0-9a-f]{6})?|[a-z_]+-[a-z0-9][a-z0-9-]*)(?![\w])")


def _today() -> str:
    return dt.date.today().isoformat()


def qhash(query: str) -> str:
    return hashlib.sha1(" ".join(query.lower().split()).encode()).hexdigest()[:12]


class UsageLog:
    def __init__(self, mem_dir: Path):
        self.mem_dir = mem_dir
        self.log_path = mem_dir / ".cache" / "usage.jsonl"
        self.summary_path = mem_dir / "usage_summary.json"
        self._lock = threading.RLock()
        self._pending: dict[str, dict[str, float]] = {}      # session -> {id: injected at}
        self._seen: set[tuple[str, str, str]] = set()        # (session, qhash, id)
        self._summary: dict | None = None
        self._sig = None
        self._dirty = False
        self._flushed = 0.0

    # ---- summary --------------------------------------------------------------------------
    def summary(self) -> dict:
        with self._lock:
            try:
                st = self.summary_path.stat()
                sig = (st.st_mtime_ns, st.st_size)
            except OSError:
                sig = None
            if self._summary is None or (sig != self._sig and not self._dirty):
                try:
                    self._summary = json.loads(self.summary_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    self._summary = {}
                self._summary.setdefault("ids", {})
                self._sig = sig
            return self._summary

    def counts(self, eid: str) -> tuple[int, int]:
        c = self.summary()["ids"].get(eid) or {}
        return int(c.get("injected", 0)), int(c.get("used", 0))

    def base_rate(self) -> float:
        ids = self.summary()["ids"].values()
        inj = sum(int(c.get("injected", 0)) for c in ids)
        used = sum(int(c.get("used", 0)) for c in ids)
        return used / inj if inj >= 50 and used else DEFAULT_BASE_RATE

    def factor(self, eid: str, base: float | None = None) -> float:
        inj, used = self.counts(eid)
        base = self.base_rate() if base is None else base
        return max(0.5, min(1.5, (used + 1) / (inj * base + 1)))

    def _bump(self, eid: str, field: str) -> None:
        s = self.summary()
        c = s["ids"].setdefault(eid, {"injected": 0, "used": 0})
        c[field] = int(c.get(field, 0)) + 1
        c["last_" + field] = _today()
        self._dirty = True

    def flush(self, force: bool = False) -> None:
        with self._lock:
            if not self._dirty or (not force and time.monotonic() - self._flushed < FLUSH_S):
                return
            self.summary_path.parent.mkdir(parents=True, exist_ok=True)
            from .observer.metrics import atomic_write
            with _locked(self.mem_dir):
                atomic_write(self.summary_path, json.dumps(self._summary, indent=1, sort_keys=True))
            st = self.summary_path.stat()
            self._sig = (st.st_mtime_ns, st.st_size)
            self._dirty = False
            self._flushed = time.monotonic()

    # ---- events ------------------------------------------------------------------------------
    def _log(self, row: dict) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        row["t"] = round(time.time(), 3)
        with open(self.log_path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def injected(self, session: str, ids, agent: str = "", query: str = "") -> int:
        qh = qhash(query) if query else ""
        with self._lock:
            new = []
            pend = self._pending.setdefault(session, {})
            now = time.time()
            for i in dict.fromkeys(str(x) for x in ids or []):
                pend[i] = now
                key = (session, qh, i)
                if qh and key in self._seen:
                    continue
                self._seen.add(key)
                self._bump(i, "injected")
                new.append(i)
            if new:
                self._log({"ev": "inj", "s": session, "a": agent, "q": qh, "ids": new})
            self.flush()
            return len(new)

    def pack(self, agent: str, query: str, tokens: int, n_entries: int, vault_tokens: int) -> None:
        """One served pack (empty ones too): feeds `fieldbook savings`. Sizes only, no text."""
        with self._lock:
            self._log({"ev": "pack", "a": agent, "q": qhash(query) if query else "", "tok": int(tokens),
                       "n": int(n_entries), "vt": int(vault_tokens)})

    def used(self, session: str | None, ids, how: str = "") -> list[str]:
        """Count IDs as used. With a session, only IDs injected there this turn count
        (once per injection); without one (accepted proposals) every ID counts."""
        with self._lock:
            now = time.time()
            out = []
            pend = self._pending.get(session or "", {})
            for i in dict.fromkeys(str(x) for x in ids or []):
                if session is not None:
                    t = pend.get(i)
                    if t is None or now - t > TURN_S:
                        continue
                    del pend[i]
                self._bump(i, "used")
                out.append(i)
            if out:
                self._log({"ev": "use", "s": session or "", "how": how, "ids": out})
            self.flush()
            return out

    def used_in_text(self, session: str, text: str, how: str = "text") -> list[str]:
        pend = self._pending.get(session)
        if not pend or not text:
            return []
        found = [m.group(1) for m in ID_IN_TEXT.finditer(text)]
        return self.used(session, [i for i in found if i in pend], how)

    def ids_in_input(self, value) -> list[str]:
        """IDs in a tool input (memory_get {"entry_id": ...} etc.)."""
        if isinstance(value, dict):
            out = []
            for v in value.values():
                out += self.ids_in_input(v)
            return out
        if isinstance(value, list):
            return [x for v in value for x in self.ids_in_input(v)]
        if isinstance(value, str):
            return [m.group(1) for m in ID_IN_TEXT.finditer(value)] or ([value] if value else [])
        return []

    # ---- maintenance ---------------------------------------------------------------------------
    def prune(self, days: int = LOG_DAYS) -> int:
        cutoff = time.time() - days * 86400
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0
        keep = []
        for ln in lines:
            try:
                if json.loads(ln).get("t", 0) >= cutoff:
                    keep.append(ln)
            except ValueError:
                continue
        if len(keep) != len(lines):
            from .observer.metrics import atomic_write
            atomic_write(self.log_path, "".join(x + "\n" for x in keep))
        return len(lines) - len(keep)

    def forget(self, ids: set[str] | None = None, session: str | None = None) -> int:
        """Drop events (and summary rows) for IDs or a session."""
        n = 0
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        keep = []
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if session and r.get("s") == session:
                n += 1
                continue
            if ids and set(r.get("ids") or []) & ids:
                r["ids"] = [i for i in r["ids"] if i not in ids]
                n += 1
                if not r["ids"]:
                    continue
                ln = json.dumps(r, ensure_ascii=False)
            keep.append(ln)
        if lines:
            from .observer.metrics import atomic_write
            atomic_write(self.log_path, "".join(x + "\n" for x in keep))
        with self._lock:
            if ids:
                s = self.summary()
                for i in ids:
                    if s["ids"].pop(i, None) is not None:
                        self._dirty = True
                self.flush(force=True)
            if session:
                self._pending.pop(session, None)
        return n

    def rebuild(self) -> dict:
        """Recompute usage_summary.json from the event log (counts older than the
        log window are kept from the existing summary)."""
        old = self.summary().get("ids", {})
        fresh: dict[str, dict] = {}
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            field = "injected" if r.get("ev") == "inj" else "used"
            day = dt.date.fromtimestamp(r.get("t", 0)).isoformat()
            for i in r.get("ids") or []:
                c = fresh.setdefault(i, {"injected": 0, "used": 0})
                c[field] += 1
                c["last_" + field] = max(c.get("last_" + field, ""), day)
        if not lines:
            fresh = old
        with self._lock:
            self._summary = {"ids": fresh}
            self._dirty = True
            self.flush(force=True)
        return {"ids": len(fresh)}

    def top(self, n: int = 10) -> tuple[list, list]:
        ids = self.summary()["ids"]
        used = sorted(ids.items(), key=lambda kv: -int(kv[1].get("used", 0)))[:n]
        never = sorted(((k, v) for k, v in ids.items() if not v.get("used")),
                       key=lambda kv: -int(kv[1].get("injected", 0)))[:n]
        return used, never
