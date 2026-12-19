"""Score candidates and apply the caps that keep review short.

score = kind weight + evidence strength + rationale/links/numbers bonuses
        (+ conflicts always on top). Capped per checkpoint, per day, and by the
number of open proposals; with a low acceptance rate the guardrail narrows
proposals to lessons (and conflicts). Whatever is cut goes to the journal's
"Not proposed" list, so nothing is silently lost.
"""
from __future__ import annotations

KIND_WEIGHT = {"lesson": 0.6, "decision": 0.55, "verification": 0.5, "assumption": 0.45, "practice": 0.4}
FREE = ("add_evidence",)          # only adds quotes to an accepted entry: not capped


def score(c: dict, action: str) -> float:
    s = KIND_WEIGHT.get(c["kind"], 0.3)
    users = sum(1 for e in c["evidence"] if e.get("speaker") in ("user", "document"))
    s += min(users, 2) * 0.1 + min(len(c["evidence"]), 4) * 0.025
    if c.get("rationale"):
        s += 0.08
    if c.get("links"):
        s += 0.05
    if c.get("quantities"):
        s += 0.05
    if c.get("checks", {}).get("judge") == "pass":
        s += 0.05
    if action == "conflict":
        s += 0.5
    return round(min(s, 1.5), 3)


def apply_caps(items: list[dict], cfg, open_count: int, created_today: int, guard: dict) -> tuple[list, list]:
    """items: [{"c", "action", "score", ...}] → (kept, overflow[(item, why)])."""
    per_cp = cfg.per_checkpoint
    if guard.get("restricted"):
        per_cp = min(per_cp, guard.get("per_checkpoint", per_cp))
    day_left = max(0, cfg.per_day - created_today)
    open_left = max(0, cfg.open_max - open_count)
    kept, over = [], []
    n = 0
    for it in sorted(items, key=lambda x: -x["score"]):
        kind, action = it["c"]["kind"], it["action"]
        if action in FREE:
            kept.append(it)
            continue
        urgent = action == "conflict" or kind == "lesson"
        if guard.get("restricted") and not (action == "conflict" or kind in guard.get("kinds", ())):
            over.append((it, "guardrail"))
        elif n >= per_cp:
            over.append((it, "per-checkpoint cap"))
        elif n >= day_left:
            over.append((it, "daily cap"))
        elif n >= open_left and not urgent:
            over.append((it, "open-proposal cap"))
        else:
            kept.append(it)
            n += 1
    return kept, over
