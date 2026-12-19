"""JSON-lines RPC over stdio for the OpenCode plugin (no ports).

Request:  {"id": 1, "method": "context", "params": {...}}
Response: {"id": 1, "result": {...}}  or  {"id": 1, "error": "message"}

stdout carries protocol lines only; logs go to stderr. The store, graph and
evidence hashes stay warm between calls. `extract` runs in a worker thread
because it waits on the LLM; the other methods answer inline, in order.

Observer: `observe_append` only writes the session's messages to the inbox
(a few ms) and, for a checkpoint trigger, queues the session for the
background worker, which has its own Memory and never blocks `context`.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROTO = 2           # v0.4: context takes `agent`; usage_injected / usage_used
log = logging.getLogger("fieldbook_memory.daemon")
SLOW = {"extract"}
SCAN_TTL = 1.0   # seconds between vault stat walks; own writes invalidate at once
CHECKPOINTS = ("idle", "compaction", "fix_detected", "shutdown", "manual")
MAINTENANCE_EVERY = 3600.0


class Daemon:
    def __init__(self, root: Path | None = None, out=None, start_worker: bool = False):
        from .core import Memory
        from .observer.worker import Worker
        self.mem = Memory(root)
        self.mem.graphs.ttl = SCAN_TTL
        # extract waits minutes on the LLM: it gets its own Memory (and no lock) so
        # context calls keep answering; files it writes are picked up via mtime.
        self._slow_mem = Memory(self.mem.root)
        self.out = out or sys.stdout
        self._lock = threading.Lock()       # one writer on stdout
        self._mem_lock = threading.Lock()   # Memory is not thread-safe
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fieldbook-slow")
        self.worker = Worker(Memory(self.mem.root))
        self._maint_at = 0.0
        if start_worker:
            self.start_observer()

    def start_observer(self) -> None:
        """Catch up on anything left unprocessed (crash, closed OpenCode), then run."""
        self.maintenance()
        for s in self.mem.inbox.pending():
            self.worker.submit(s, "catch-up")
        self.worker.start()

    def maintenance(self) -> dict:
        """Hourly: expire old proposals, prune old inbox lines and usage events.
        Weekly (when due): consolidation proposals and entity-page refresh."""
        self._maint_at = time.monotonic()
        out: dict = {}
        try:
            o = self.mem.cfg.observer
            out = {"expired": self.mem.proposals.expire(), **self.mem.inbox.sweep(o.inbox_retention_days)}
            out["usage_pruned"] = self.mem.usage.prune()
            from . import forget
            out["retention"] = forget.sweep(self._slow_mem)
        except Exception:
            log.exception("maintenance failed")
        try:
            from . import consolidate, entity_pages
            m = self._slow_mem
            if any(sv.sync == "auto" for sv in m.store.shared):
                from . import team
                out["vaults"] = team.sync(m, auto_only=True)
            if consolidate.due(m):
                out["consolidation"] = consolidate.run(m)
                out["entity_pages"] = entity_pages.refresh(m)
        except Exception:
            log.exception("consolidation failed")
        return out

    # ---- methods -------------------------------------------------------------
    def ping(self, **_):
        from . import __version__
        return {"ok": True, "version": __version__, "root": str(self.mem.root), "proto": PROTO}

    def context(self, query: str = "", budget_tokens: int | None = None, focus_paths=None,
                agent: str = "", **_):
        t0 = time.perf_counter()
        pack = self.mem.context_pack(query, budget_tokens, focus_paths or [], agent=agent or "")
        self.mem.log_pack(pack, agent or "", query)
        r = pack.as_dict()
        r["ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return r

    def match_error(self, log_text: str = "", path: str = "", **_):
        return self.mem.match_error(log_text, path)

    def check(self, **_):
        return self.mem.check_report()

    def extract(self, text: str = "", save: bool = False, source=None, **_):
        return {"text": self._slow_mem.extract(text, save, source)}

    def observe_append(self, session_id: str = "", messages=None, trigger: str = "", root_id: str = "", **_):
        if (self.mem.store.mem_dir / "observer" / "paused").exists():
            return {"appended": 0, "paused": True}
        if not self.mem.cfg.observer.enabled:
            return {"appended": 0, "disabled": True}
        if self.mem.tombstones.session_forgotten(root_id or session_id) or \
                self.mem.tombstones.session_forgotten(session_id):
            return {"appended": 0, "forgotten": True}
        r = self.mem.inbox.append(session_id, messages or [], trigger, root_id)
        # usage: injected IDs the agent wrote in a message or a file count as used
        for m in messages or []:
            if isinstance(m, dict) and m.get("role") == "assistant":
                blob = str(m.get("text") or "") + " " + json.dumps(
                    [t.get("input") for t in m.get("tools") or [] if isinstance(t, dict)], default=str)
                self.mem.usage.used_in_text(session_id, blob)
        if trigger in CHECKPOINTS:
            self.worker.submit(session_id, trigger)
            r["queued"] = trigger
        if time.monotonic() - self._maint_at > MAINTENANCE_EVERY:
            self._pool.submit(self.maintenance)
        return r

    def usage_injected(self, session_id: str = "", ids=None, agent: str = "", query: str = "", **_):
        return {"counted": self.mem.usage.injected(session_id, ids or [], agent, query)}

    def usage_used(self, session_id: str = "", input=None, ids=None, text: str = "", **_):
        u = self.mem.usage
        found = list(ids or []) + u.ids_in_input(input)
        used = u.used(session_id, found, "tool") if found else []
        if text:
            used += u.used_in_text(session_id, text)
        return {"used": used}

    def observe_status(self, **_):
        st = self.mem.observer_status()
        st["worker"] = {"running": self.worker.running, "queued": self.worker.queued(), "last": self.worker.last}
        return st

    def config(self, **_):
        c = self.mem.cfg
        return {"budget_tokens": c.budget_tokens, "tool_pattern": c.tool_pattern,
                "constants": c.constants, "observer": c.observer.enabled,
                "idle_debounce_s": c.observer.idle_debounce_s}

    METHODS = ("ping", "context", "match_error", "check", "extract", "config",
               "observe_append", "observe_status", "usage_injected", "usage_used")

    # ---- protocol --------------------------------------------------------------
    def _send(self, msg: dict) -> None:
        line = json.dumps(msg, ensure_ascii=False, default=str)
        with self._lock:
            self.out.write(line + "\n")
            self.out.flush()

    def _run(self, rid, method: str, params: dict) -> None:
        try:
            if method in SLOW:
                result = getattr(self, method)(**params)
            else:
                with self._mem_lock:
                    result = getattr(self, method)(**params)
            self._send({"id": rid, "result": result})
        except Exception as exc:   # never let one bad call kill the daemon
            log.exception("method %s failed", method)
            self._send({"id": rid, "error": f"{type(exc).__name__}: {exc}"})

    def handle_line(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        try:
            req = json.loads(line)
        except ValueError:
            self._send({"id": None, "error": "invalid JSON"})
            return
        rid = req.get("id")
        method = str(req.get("method", ""))
        params = req.get("params") or {}
        if method not in self.METHODS or not isinstance(params, dict):
            self._send({"id": rid, "error": f"unknown method {method!r}"})
            return
        if method in SLOW:
            self._pool.submit(self._run, rid, method, params)
        else:
            self._run(rid, method, params)

    def serve(self, inp=None) -> None:
        inp = inp or sys.stdin
        for line in inp:
            self.handle_line(line)
        self._pool.shutdown(wait=True)
        self.mem.usage.flush(force=True)
        # OpenCode closed: give queued checkpoints a short grace period; anything
        # left is picked up by the catch-up scan on the next start.
        grace = float(os.environ.get("FIELDBOOK_SHUTDOWN_GRACE_S", "20"))
        end = time.monotonic() + grace
        alive = self.worker._thread is not None and self.worker._thread.is_alive()
        while alive and (self.worker.queued() or self.worker.running) and time.monotonic() < end:
            time.sleep(0.1)
        self.worker.stop(timeout=0.5)


def run(root: Path | None = None) -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                        format="fieldbook daemon: %(levelname)s %(message)s")
    # Windows: keep protocol lines UTF-8 and \n regardless of the console code page.
    for s in (sys.stdin, sys.stdout):
        try:
            s.reconfigure(encoding="utf-8", newline="\n")
        except (AttributeError, ValueError):
            pass
    d = Daemon(root)
    try:
        d.mem.graph  # warm up: parse the vault once before the first request
    except Exception:
        log.exception("warm-up failed")
    try:
        d.start_observer()
    except Exception:
        log.exception("observer start failed")
    d.serve()
