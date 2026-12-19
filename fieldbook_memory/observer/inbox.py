"""Durable capture: .agent-memory/.inbox/<session>.jsonl (gitignored).

Each message is written once (dedupe by `mid`) with a per-session `seq`.
cursors.json records how far the journal and the extractor got, so a crash or
an OpenCode shutdown loses nothing: unprocessed lines are picked up by the
catch-up scan on the next daemon start or by `fieldbook observe --catch-up`.

The inbox holds raw transcripts, so it is short-lived: processed lines older
than `inbox_retention_days` are reduced to tombstones ({seq, mid}) that keep
dedupe working if a restarted plugin re-sends old messages.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
from pathlib import Path

from ..store import _locked
from .metrics import atomic_write

STAGES = ("journaled", "extracted")


def safe_name(session: str) -> str:
    return re.sub(r"[^\w.\-]", "_", session)[:120] or "session"


class Inbox:
    def __init__(self, mem_dir: Path):
        self.dir = mem_dir / ".inbox"
        self.cursor_path = self.dir / "cursors.json"
        self._lock = threading.RLock()
        self._mids: dict[str, set[str]] = {}
        self._last: dict[str, int] = {}

    # ---- files ---------------------------------------------------------------------
    def path(self, session: str) -> Path:
        return self.dir / f"{safe_name(session)}.jsonl"

    def _load_session(self, session: str) -> None:
        if session in self._mids:
            return
        mids, last = set(), self.cursors().get(session, {}).get("last", 0)
        for row in self._rows(session):
            mids.add(row.get("mid", ""))
            last = max(last, int(row.get("seq", 0)))
        self._mids[session], self._last[session] = mids, last

    def _rows(self, session: str):
        try:
            with open(self.path(session), encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        yield json.loads(ln)
                    except ValueError:
                        continue   # a torn last line after a crash
        except OSError:
            return

    # ---- capture ------------------------------------------------------------------------
    def append(self, session: str, messages: list[dict], trigger: str = "", root: str = "") -> dict:
        if not session:
            raise ValueError("session_id is required")
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            self.last_seq(session)          # loads (or refreshes) the dedupe cache
            mids = self._mids[session]
            ts = time.time()
            out = []
            for m in messages or []:
                if not isinstance(m, dict):
                    continue
                mid = str(m.get("mid") or "")
                if not mid or mid in mids:
                    continue
                mids.add(mid)
                self._last[session] += 1
                out.append({"seq": self._last[session], "mid": mid, "role": str(m.get("role") or "unknown"),
                            "text": str(m.get("text") or "")[:100_000],
                            "tools": [t for t in (m.get("tools") or []) if isinstance(t, dict)][:50],
                            "trigger": trigger, "ts": round(ts, 3)})
            if out:
                with open(self.path(session), "a", encoding="utf-8", newline="\n") as f:
                    f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out))
                    f.flush()
                self._set(session, last=self._last[session], **({"root": root} if root else {}),
                          touched=round(ts, 3))
            return {"appended": len(out), "last_seq": self._last[session]}

    def read(self, session: str, after: int = 0, upto: int | None = None) -> list[dict]:
        return [r for r in self._rows(session)
                if not r.get("pruned") and r.get("seq", 0) > after and (upto is None or r["seq"] <= upto)]

    def read_before(self, session: str, seq: int, n: int = 3) -> list[dict]:
        rows = [r for r in self._rows(session) if not r.get("pruned") and r.get("seq", 0) <= seq]
        return rows[-n:] if n else []

    # ---- cursors ---------------------------------------------------------------------------
    def cursors(self) -> dict:
        try:
            data = json.loads(self.cursor_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _set(self, session: str, **fields) -> None:
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            with _locked(self.dir):
                data = self.cursors()
                cur = data.setdefault(session, {})
                for k, v in fields.items():
                    if k in STAGES:
                        v = max(int(v), int(cur.get(k, 0)))   # cursors only move forward
                    cur[k] = v
                atomic_write(self.cursor_path, json.dumps(data, indent=1, sort_keys=True))

    def advance(self, session: str, stage: str, seq: int) -> None:
        if stage not in STAGES:
            raise ValueError(stage)
        self._set(session, **{stage: seq})

    def cursor(self, session: str, stage: str) -> int:
        return int(self.cursors().get(session, {}).get(stage, 0))

    def root(self, session: str) -> str:
        return str(self.cursors().get(session, {}).get("root") or session)

    def last_seq(self, session: str) -> int:
        with self._lock:
            self._load_session(session)
            # another process/Memory may have appended since we cached
            stored = int(self.cursors().get(session, {}).get("last", 0))
            if stored > self._last[session]:
                self._mids.pop(session, None)
                self._load_session(session)
            return self._last[session]

    def pending(self) -> list[str]:
        """Sessions with lines not yet journaled or extracted (catch-up)."""
        out = []
        for s, cur in self.cursors().items():
            last = int(cur.get("last", 0))
            if last > min(int(cur.get(k, 0)) for k in STAGES):
                out.append(s)
        return sorted(out, key=lambda s: self.cursors()[s].get("touched", 0))

    def depth(self) -> int:
        """Unprocessed messages over all sessions."""
        n = 0
        for cur in self.cursors().values():
            n += max(0, int(cur.get("last", 0)) - min(int(cur.get(k, 0)) for k in STAGES))
        return n

    def drop(self, session: str) -> None:
        """Delete a session's captured messages and cursor (forget --session)."""
        with self._lock:
            self.path(session).unlink(missing_ok=True)
            if self.cursor_path.exists():
                with _locked(self.dir):
                    data = self.cursors()
                    if data.pop(session, None) is not None:
                        atomic_write(self.cursor_path, json.dumps(data, indent=1, sort_keys=True))
            self._mids.pop(session, None)
            self._last.pop(session, None)

    # ---- retention ------------------------------------------------------------------------------
    def sweep(self, retention_days: int) -> dict:
        """Prune processed lines older than retention to tombstones; delete sessions
        idle for more than twice the retention (and fully processed)."""
        cutoff = time.time() - retention_days * 86400
        pruned = deleted = 0
        with self._lock:
            for session, cur in list(self.cursors().items()):
                done = min(int(cur.get(k, 0)) for k in STAGES)
                p = self.path(session)
                if done >= int(cur.get("last", 0)) and float(cur.get("touched", 0)) < cutoff - retention_days * 86400:
                    p.unlink(missing_ok=True)
                    with _locked(self.dir):
                        data = self.cursors()
                        data.pop(session, None)
                        atomic_write(self.cursor_path, json.dumps(data, indent=1, sort_keys=True))
                    self._mids.pop(session, None)
                    self._last.pop(session, None)
                    deleted += 1
                    continue
                rows, changed = [], False
                for r in self._rows(session):
                    if not r.get("pruned") and r.get("seq", 0) <= done and r.get("ts", 0) < cutoff:
                        r = {"seq": r["seq"], "mid": r.get("mid", ""), "pruned": 1}
                        changed = True
                        pruned += 1
                    rows.append(r)
                if changed:
                    atomic_write(p, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        return {"pruned": pruned, "deleted_sessions": deleted}


def day_of(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).date().isoformat()
