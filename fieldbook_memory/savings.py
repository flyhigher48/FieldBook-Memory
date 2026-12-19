"""Local savings report: how much context memory saved, and which notes earn their place.

    fieldbook savings [--days 30] [--json]

Read from `.agent-memory/.cache/usage.jsonl` (kept 30 days) and
`usage_summary.json`. Every pack the daemon or the MCP server serves is logged
with its size, the number of entries in it and the size of the whole vault at
that moment. Sizes only: no query text, no pack text.

All figures are estimates: about four characters per token. "Avoided" compares
each pack with pasting every accepted entry instead; it is not billed cost, and
nothing leaves the machine.
"""
from __future__ import annotations

import datetime as dt
import json
import time

from .usage import LOG_DAYS

NEVER_USED_DAYS = 90


def _events(mem, days: int) -> list[dict]:
    cutoff = time.time() - days * 86400
    out = []
    try:
        lines = mem.usage.log_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("t", 0) >= cutoff:
            out.append(r)
    return out


def _age_days(stamp: str) -> int:
    try:
        d = dt.date.fromisoformat(str(stamp)[:10])
    except ValueError:
        return 0
    return (dt.date.today() - d).days


def compute(mem, days: int = 30) -> dict:
    days = max(1, min(int(days), LOG_DAYS))
    ev = _events(mem, days)
    packs = [r for r in ev if r.get("ev") == "pack"]
    inj = sum(len(r.get("ids") or []) for r in ev if r.get("ev") == "inj")
    used = sum(len(r.get("ids") or []) for r in ev if r.get("ev") == "use" and r.get("s"))
    filled = [p for p in packs if p.get("n", 0) > 0]
    tok = sum(p.get("tok", 0) for p in packs)
    vt = sum(p.get("vt", 0) for p in packs)
    by_agent: dict[str, dict] = {}
    for p in packs:
        a = by_agent.setdefault(p.get("a") or "-", {"packs": 0, "empty": 0, "tokens": 0, "vault_tokens": 0})
        a["packs"] += 1
        a["empty"] += 0 if p.get("n", 0) else 1
        a["tokens"] += p.get("tok", 0)
        a["vault_tokens"] += p.get("vt", 0)
    summary = mem.usage.summary()["ids"]
    g = mem.graph
    top = sorted(((i, c) for i, c in summary.items() if int(c.get("used", 0)) > 0 and i in g.nodes),
                 key=lambda kv: (-int(kv[1].get("used", 0)), kv[0]))[:10]
    old = [e for e in g.nodes.values() if e.status == "accepted" and e.kind not in ("entity", "journal", "fact")
           and _age_days(e.created) >= NEVER_USED_DAYS]
    never = sorted([(e.id, int((summary.get(e.id) or {}).get("injected", 0))) for e in old
                    if int((summary.get(e.id) or {}).get("used", 0)) == 0], key=lambda t: (-t[1], t[0]))
    return {
        "days": days, "packs": len(packs), "empty_packs": len(packs) - len(filled),
        "tokens_injected": tok, "tokens_full_vault": vt, "tokens_avoided": max(0, vt - tok),
        "mean_pack_tokens": round(tok / len(packs)) if packs else 0,
        "mean_vault_tokens": round(vt / len(packs)) if packs else mem.vault_tokens(),
        "reduction": round(vt / tok, 1) if tok else None,
        "injected_ids": inj, "used_ids": used, "used_rate": round(used / inj, 2) if inj else None,
        "by_agent": by_agent, "most_used": [{"id": i, "used": int(c.get("used", 0)),
                                             "injected": int(c.get("injected", 0))} for i, c in top],
        "never_used": [{"id": i, "injected": n} for i, n in never[:15]], "never_used_total": len(never),
    }


def render(s: dict) -> str:
    if not s["packs"]:
        return (f"No packs served in the last {s['days']} days (packs are logged by the daemon and memory_context). "
                f"The whole vault is about {s['mean_vault_tokens']} tokens.")
    red = f"{s['reduction']}× smaller" if s["reduction"] else "n/a"
    out = [f"Memory savings — last {s['days']} days (estimates, ~4 characters per token; not billed cost)", "",
           f"Packs served: {s['packs']} ({s['empty_packs']} held no entries: nothing relevant in memory)",
           f"Average pack: {s['mean_pack_tokens']} tokens vs {s['mean_vault_tokens']} for the whole vault ({red})",
           f"Context avoided: about {s['tokens_avoided']:,} tokens in total",
           ("Injected notes the agent then used: "
            + (f"{s['used_ids']} of {s['injected_ids']} ({s['used_rate']:.0%})" if s["used_rate"] is not None
               else "no injections recorded")), ""]
    if len(s["by_agent"]) > 1 or "-" not in s["by_agent"]:
        out += ["| agent | packs | empty | avg tokens |", "|---|---|---|---|"]
        for a, v in sorted(s["by_agent"].items(), key=lambda kv: -kv[1]["packs"]):
            out.append(f"| {a} | {v['packs']} | {v['empty']} | {round(v['tokens'] / v['packs']) if v['packs'] else 0} |")
        out.append("")
    if s["most_used"]:
        out += ["Most used notes (all time):"] + [f"- {r['id']}: used {r['used']} of {r['injected']} injections"
                                                  for r in s["most_used"]] + [""]
    if s["never_used"]:
        out += [f"Never used, older than {NEVER_USED_DAYS} days ({s['never_used_total']}; archive or improve them):"]
        out += [f"- {r['id']}: injected {r['injected']} time(s)" for r in s["never_used"]]
        out.append("")
    out.append("Nothing here leaves this machine.")
    return "\n".join(out)
