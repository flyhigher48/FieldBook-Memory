"""Observer counters, acceptance rate, rejection reasons and negative examples.

.agent-memory/metrics.json (small, committed) keeps a per-day histogram for
90 days plus a summary over the last `window_days`. Writers in different
processes (daemon worker, MCP server) serialise through a lock file.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

from ..store import _locked, now

WINDOW_DAYS = 30
KEEP_DAYS = 90
NEGATIVES_KEEP = 20
REJECT_REASONS = ("not_decided", "wrong", "duplicate", "trivial", "sensitive", "other")


def _today() -> str:
    return dt.date.today().isoformat()


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


class Metrics:
    def __init__(self, mem_dir: Path):
        self.mem_dir = mem_dir
        self.path = mem_dir / "metrics.json"
        self.obs_dir = mem_dir / "observer"
        self.neg_path = self.obs_dir / "negatives.jsonl"

    # ---- storage -----------------------------------------------------------------
    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _update(self, fn) -> dict:
        self.obs_dir.mkdir(parents=True, exist_ok=True)
        with _locked(self.obs_dir):
            data = self.load()
            days = data.setdefault("days", {})
            fn(data, days.setdefault(_today(), {}))
            cutoff = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
            data["days"] = {d: v for d, v in sorted(days.items()) if d >= cutoff}
            data.update(self._summary(data))
            atomic_write(self.path, json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False))
            return data

    @staticmethod
    def _add(day: dict, group: str, key: str | None = None, n: int = 1) -> None:
        if key is None:
            day[group] = day.get(group, 0) + n
        else:
            g = day.setdefault(group, {})
            g[key] = g.get(key, 0) + n

    # ---- events -------------------------------------------------------------------
    def proposed(self, kind: str, action: str = "create") -> None:
        self._update(lambda d, day: self._add(day, "proposed", kind if action == "create" else f"{action}"))

    def accepted(self, kind: str) -> None:
        self._update(lambda d, day: self._add(day, "accepted", kind))

    def rejected(self, reason: str, title: str = "", kind: str = "") -> None:
        self._update(lambda d, day: self._add(day, "rejected", reason))
        if title:
            self.add_negative(title, reason, kind)

    def expired(self, n: int = 1) -> None:
        if n:
            self._update(lambda d, day: self._add(day, "expired", None, n))

    def dropped(self, reasons: dict[str, int]) -> None:
        if reasons:
            def fn(d, day):
                for r, n in reasons.items():
                    self._add(day, "dropped_by_check", r, n)
            self._update(fn)

    def merged(self, n: int = 1) -> None:
        if n:
            self._update(lambda d, day: self._add(day, "merged", None, n))

    def run(self, session: str, trigger: str, error: str = "") -> None:
        def fn(d, day):
            d["last_run"] = {"when": now(), "session": session, "trigger": trigger, "error": error[:300]}
            self._add(day, "runs", None)
            if error:
                self._add(day, "failures", None)
        self._update(fn)

    # ---- negatives -----------------------------------------------------------------
    def add_negative(self, title: str, reason: str, kind: str = "") -> None:
        self.obs_dir.mkdir(parents=True, exist_ok=True)
        with _locked(self.obs_dir):
            rows = self.negatives(NEGATIVES_KEEP)
            rows.append({"title": title[:160], "reason": reason, "kind": kind, "when": now()})
            atomic_write(self.neg_path, "".join(json.dumps(r, ensure_ascii=False) + "\n"
                                                for r in rows[-NEGATIVES_KEEP:]))

    def negatives(self, n: int = 5) -> list[dict]:
        try:
            lines = self.neg_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
        return out[-n:]

    # ---- summary ---------------------------------------------------------------------
    @staticmethod
    def _summary(data: dict, window_days: int = WINDOW_DAYS) -> dict:
        cutoff = (dt.date.today() - dt.timedelta(days=window_days - 1)).isoformat()
        tot = {"proposed": {}, "accepted": {}, "rejected": {}, "dropped_by_check": {}}
        flat = {"expired": 0, "merged": 0, "runs": 0, "failures": 0}
        for d, day in (data.get("days") or {}).items():
            if d < cutoff:
                continue
            for g in tot:
                for k, v in (day.get(g) or {}).items():
                    tot[g][k] = tot[g].get(k, 0) + v
            for g in flat:
                flat[g] += int(day.get(g) or 0)
        acc = sum(tot["accepted"].values())
        decided = acc + sum(tot["rejected"].values()) + flat["expired"]
        return {"window_days": window_days, **tot, **flat, "decided": decided,
                "acceptance_rate": round(acc / decided, 2) if decided else None}

    def summary(self) -> dict:
        data = self.load()
        return {**self._summary(data), "last_run": data.get("last_run")}

    def guardrail(self) -> dict:
        """Acceptance-driven limits. Low acceptance → fewer, narrower proposals."""
        s = self.summary()
        rate, decided = s["acceptance_rate"], s["decided"]
        out = {"restricted": False, "offer_auto_accept": False, "rate": rate, "decided": decided}
        if rate is not None and decided >= 20 and rate < 0.3:
            out.update(restricted=True, per_checkpoint=3, kinds=("lesson",), note=(
                f"acceptance {rate:.0%} over {decided} reviewed proposals: only lessons and conflicts, "
                "at most 3 per checkpoint, until it recovers"))
        if rate is not None and decided >= 20 and rate > 0.7:
            out["offer_auto_accept"] = True
        return out

    def render(self) -> str:
        s = self.summary()
        g = self.guardrail()
        rate = "n/a" if s["acceptance_rate"] is None else f"{s['acceptance_rate']:.0%}"
        fmt = lambda d: ", ".join(f"{k} {v}" for k, v in sorted(d.items(), key=lambda kv: -kv[1])) or "none"
        lines = [f"Observer, last {s['window_days']} days: acceptance {rate} ({s['decided']} decided)",
                 f"  proposed: {fmt(s['proposed'])}",
                 f"  accepted: {fmt(s['accepted'])}",
                 f"  rejected: {fmt(s['rejected'])}; expired {s['expired']}; merged into open proposals {s['merged']}",
                 f"  dropped by checks: {fmt(s['dropped_by_check'])}",
                 f"  runs {s['runs']}, failures {s['failures']}"]
        lr = s.get("last_run")
        if lr:
            lines.append(f"  last run {lr.get('when')} ({lr.get('trigger')}, {lr.get('session')})"
                         + (f" ERROR: {lr['error']}" if lr.get("error") else ""))
        if g["restricted"]:
            lines.append(f"  guardrail: {g['note']}")
        if g["offer_auto_accept"]:
            lines.append("  acceptance is above 70%: you could set [observer] auto_accept = [\"lesson\"] "
                         "in project.toml (opt-in; never enabled automatically)")
        return "\n".join(lines)
