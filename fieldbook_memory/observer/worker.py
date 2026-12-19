"""Background queue: one job per session, highest-priority trigger wins.

Priority: fix_detected > compaction > idle > shutdown > catch-up. A session
already queued is coalesced (its trigger is upgraded, never duplicated). A
failing job is retried with exponential backoff, up to 3 attempts; the
inbox cursors make retries safe. Tests call run_once() synchronously.
"""
from __future__ import annotations

import threading
import time

PRIORITY = {"fix_detected": 0, "compaction": 1, "idle": 2, "shutdown": 3, "catch-up": 4, "manual": 2}
MAX_ATTEMPTS = 3


class Worker:
    def __init__(self, mem, process=None, backoff: float = 2.0):
        from .pipeline import process_session
        self.mem = mem
        self.process = process or process_session
        self.backoff = backoff
        self._jobs: dict[str, dict] = {}       # session -> {trigger, prio, attempt, not_before}
        self._cv = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stop = False
        self.running: str = ""
        self.last: dict = {}

    # ---- queue ------------------------------------------------------------------------
    def submit(self, session: str, trigger: str = "idle") -> None:
        prio = PRIORITY.get(trigger, 2)
        with self._cv:
            job = self._jobs.get(session)
            if job is None:
                self._jobs[session] = {"trigger": trigger, "prio": prio, "attempt": 0, "not_before": 0.0}
            elif prio < job["prio"]:
                job.update(trigger=trigger, prio=prio, not_before=0.0)
            self._cv.notify()

    def queued(self) -> list[dict]:
        with self._cv:
            return [{"session": s, **j} for s, j in sorted(self._jobs.items(), key=lambda kv: kv[1]["prio"])]

    def _next(self) -> tuple[str, dict] | None:
        t = time.monotonic()
        ready = [(j["prio"], j["not_before"], s) for s, j in self._jobs.items() if j["not_before"] <= t]
        if not ready:
            return None
        _, _, s = min(ready)
        return s, self._jobs.pop(s)

    # ---- execution --------------------------------------------------------------------
    def run_once(self) -> dict | None:
        with self._cv:
            nxt = self._next()
        if nxt is None:
            return None
        session, job = nxt
        self.running = session
        metrics = self.mem.proposals.metrics
        try:
            stats = self.process(self.mem, session, job["trigger"])
            metrics.run(session, job["trigger"])
            self.last = {"session": session, "trigger": job["trigger"], "ok": True,
                         **{k: v for k, v in (stats or {}).items() if k in ("created", "skipped", "overflow")}}
            return stats
        except Exception as exc:          # never kill the worker
            err = f"{type(exc).__name__}: {exc}"[:300]
            metrics.run(session, job["trigger"], err)
            self.last = {"session": session, "trigger": job["trigger"], "ok": False, "error": err}
            job["attempt"] += 1
            if job["attempt"] < MAX_ATTEMPTS:
                with self._cv:
                    job["not_before"] = time.monotonic() + self.backoff * (2 ** (job["attempt"] - 1))
                    cur = self._jobs.get(session)
                    if cur is None:
                        self._jobs[session] = job
                    else:
                        cur["prio"] = min(cur["prio"], job["prio"])
            return {"error": err}
        finally:
            self.running = ""

    def drain(self, max_jobs: int = 1000) -> list:
        """Run ready jobs until the queue is empty (tests, CLI catch-up)."""
        out = []
        for _ in range(max_jobs):
            r = self.run_once()
            if r is None:
                with self._cv:
                    if not self._jobs:
                        break
                    wait = min(j["not_before"] for j in self._jobs.values()) - time.monotonic()
                time.sleep(max(0.0, min(wait, 60.0)))
                continue
            out.append(r)
        return out

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._stop:
                    if self._jobs:
                        wait = min(j["not_before"] for j in self._jobs.values()) - time.monotonic()
                        if wait <= 0:
                            break
                        self._cv.wait(timeout=wait)
                    else:
                        self._cv.wait(timeout=5.0)
                if self._stop:
                    return
            self.run_once()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop = False
        self._thread = threading.Thread(target=self._loop, name="fieldbook-observer", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        if self._thread:
            self._thread.join(timeout)
