"""One observer pass: inbox → journal → extract → checks → judge → dedupe → rank → proposals.

Everything here is synchronous and deterministic apart from the model calls,
so tests drive it directly with a fake LLM.
"""
from __future__ import annotations

import datetime as dt

from ..llm import LLM
from ..store import RELATIONS
from . import checks, dedupe, extract, facts, journal, judge, rank
from .preprocess import Batch, Msg, batches, document_batch, to_messages
from .proposals import Proposal, accept

EXPLICIT_TRIGGERS = ("fix_detected", "compaction", "shutdown")


def llms(mem) -> tuple[LLM, LLM]:
    """(observer, judge). The judge uses [models.verify] if set, else the observer."""
    models = mem.cfg.models
    return LLM.for_task("observer", models), LLM.for_task("verify", models)


def paused(mem) -> bool:
    return (mem.store.mem_dir / "observer" / "paused").exists()


def _context_lists(mem) -> tuple[list[str], list[str]]:
    es = mem.store.all()
    recorded = [f"- {e.id} [{e.kind}] {e.title}" for e in sorted(es, key=lambda e: e.updated, reverse=True)
                if e.kind not in ("entity", "journal", "fact") and e.status == "accepted"][:50]
    recorded += [f"- {p.id} [{p.kind}, open proposal] {p.title}" for p in mem.proposals.list("open")][:20]
    entities = [f"{e.id}: {e.title}" + (f" ({', '.join(e.aliases)})" if e.aliases else "")
                for e in es if e.kind == "entity" and e.status == "accepted"]
    return recorded, entities


def _evidence(c: dict, batch: Batch, session: str) -> None:
    for key in ("evidence", "rationale_evidence"):
        for e in c[key]:
            m = batch.get(e["msg"])
            if m is not None:
                e.update({"session": session, "mid": m.mid, "seq": m.seq, "speaker": m.speaker})


def evaluate(mem, raw: list[dict], batch: Batch, session: str, judge_llm=None,
             judge_mode: str = "numbers", stats: dict | None = None) -> list[dict]:
    """Checked, judged and placed candidates: [{"c","action","target","note","score"}]."""
    stats = stats if stats is not None else {}
    dropped = stats.setdefault("dropped", {})
    resolve = mem.graph.resolve
    open_props = mem.proposals.list("open")
    out = []
    forgotten = mem.tombstones
    for r in raw:
        c = checks.normalise(r)
        if forgotten.title_forgotten(c.get("title", "")):
            dropped["forgotten"] = dropped.get("forgotten", 0) + 1
            continue
        ok, report, reason = checks.run(c, batch, resolve, RELATIONS, mem.packs)
        if not ok:
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        if judge_llm is not None and judge_llm.can_chat and judge.wants_support_check(c, judge_mode):
            v, why = judge.support(judge_llm, c)
            report["judge"] = v
            if v == "fail":
                dropped["judge"] = dropped.get("judge", 0) + 1
                continue
            if v == "error":
                report["judge_error"] = why
        c["checks"] = report
        _evidence(c, batch, session)
        place = dedupe.place(mem, c, judge_llm, open_props)
        out.append({"c": c, **place, "score": rank.score(c, place["action"])})
    return out


def level_for(mem, c: dict, target: str = "") -> str:
    """A candidate inherits the strictest level among the entries it links to."""
    cl = mem.cfg.classification
    g = mem.graph
    ids = [target] + [ln.get("to", "") for ln in c.get("links") or []]
    lv = [g.nodes[r].level for r in (g.resolve(i) for i in ids if i) if r and r in g.nodes]
    top = cl.max(*lv) if lv else ""
    return top if top and cl.rank(top) > cl.rank(cl.default) else ""


def _proposal(it: dict, source: dict) -> Proposal:
    c = it["c"]
    return Proposal(id="", action=it["action"], kind=c["kind"], target=it.get("target", ""),
                    title=c["title"], statement=c["statement"], rationale=c["rationale"],
                    cause=c["cause"], fix=c["fix"], links=c["links"], quantities=c["quantities"],
                    signatures=c["signatures"], tags=c["tags"], evidence=c["evidence"],
                    rationale_evidence=c["rationale_evidence"], score=it["score"], source=dict(source),
                    checks={k: v for k, v in c.get("checks", {}).items() if k != "judge_error"},
                    note=it.get("note", "") or (f"judge error: {c['checks']['judge_error']}"
                                                 if c.get("checks", {}).get("judge_error") else ""))


def materialise(mem, items: list[dict], source: dict, explicit: bool = False, stats: dict | None = None) -> dict:
    """Merge / cap / create proposals. explicit=True (documents, /remember) skips the
    checkpoint and daily caps but not the guardrail-free open cap for conflicts."""
    stats = stats if stats is not None else {}
    ocfg = mem.cfg.observer
    ps = mem.proposals
    created, merged, over_lines, accepted = [], 0, [], []
    pending = []
    for it in items:
        if it["action"] == "merge":
            p = ps.get(it["target"])
            if p and p.status == "open":
                merged += ps.merge_evidence(p, it["c"]["evidence"]) > 0
                continue
            it["action"], it["target"] = "create", ""
        pending.append(it)
    if explicit:
        kept, over = pending, []
    else:
        kept, over = rank.apply_caps(pending, ocfg, len(ps.list("open")), ps.created_today(),
                                     ps.metrics.guardrail())
    cl = mem.cfg.classification
    for it in kept:
        prop = _proposal(it, source)
        lv = level_for(mem, it["c"], it.get("target", ""))
        if lv:
            prop.source["level"] = lv
        p = ps.create(prop, ocfg.proposal_ttl_days)
        restricted = bool(lv) and not cl.allows(lv, "observer")
        if p.kind in ocfg.auto_accept and p.action in ("create", "add_evidence") and not explicit \
                and not restricted:
            msg = accept(mem, p)
            accepted.append(f"{p.id}: {msg.splitlines()[0]}")
        else:
            created.append(p.id)
    for it, why in over:
        c = it["c"]
        over_lines.append(f"{c['kind']}: {c['title']} — {c['statement'][:160]} ({why})")
    if over_lines and source.get("journal"):
        journal.not_proposed(mem, source["journal"], over_lines)
    stats.update(created=stats.get("created", []) + created, merged=stats.get("merged", 0) + merged,
                 overflow=stats.get("overflow", 0) + len(over_lines),
                 auto_accepted=stats.get("auto_accepted", []) + accepted)
    return stats


def process_session(mem, session: str, trigger: str = "idle", obs_llm=None, judge_llm=None) -> dict:
    """Journal and extract everything new in one session's inbox."""
    ocfg = mem.cfg.observer
    if obs_llm is None or judge_llm is None:
        o, j = llms(mem)
        obs_llm, judge_llm = obs_llm or o, judge_llm or j
    ib = mem.inbox
    root = ib.root(session)
    last = ib.last_seq(session)
    stats: dict = {"session": session, "trigger": trigger, "journal": [], "batches": 0}

    jc = ib.cursor(session, "journaled")
    if last > jc:
        ids, info = journal.update(mem, root, ib.read(session, jc, last), obs_llm)
        ib.advance(session, "journaled", last)
        stats["journal"], stats["journal_info"] = ids, info
    jid = stats["journal"][-1] if stats["journal"] else journal.journal_id(dt.date.today().isoformat(), root)

    xc = ib.cursor(session, "extracted")
    if last <= xc:
        return stats
    rows = ib.read(session, xc, last)
    bs = batches(rows, ib.read_before(session, xc, 3), ocfg.max_chars)
    users = sum(b.user_count for b in bs)
    if not ocfg.enabled:
        stats["skipped"] = "observer disabled"
    elif not obs_llm.can_chat:
        stats["skipped"] = "no observer model configured"
    elif users < ocfg.min_user_msgs_for_extract and trigger not in EXPLICIT_TRIGGERS:
        stats["skipped"] = f"{users} user message(s); waiting for more"
        return stats                         # do not advance: the next pass sees more
    else:
        recorded, entities = _context_lists(mem)
        negatives = mem.proposals.metrics.negatives(5)
        source = {"type": "session", "session": root, "trigger": trigger,
                  **({"model": obs_llm.model} if getattr(obs_llm, "model", "") else {}),
                  **({"journal": jid} if mem.graph.resolve(jid) else {})}
        for b in bs:
            raw, info = extract.run(obs_llm, b, recorded, entities, negatives, mem.packs.proposable())
            stats["batches"] += 1
            stats["candidates"] = stats.get("candidates", 0) + len(raw)
            if info.get("schema_dropped"):
                stats.setdefault("dropped", {})["schema"] = stats.get("dropped", {}).get("schema", 0) \
                    + info["schema_dropped"]
            items = evaluate(mem, raw, b, root, judge_llm, ocfg.judge, stats)
            materialise(mem, items, source, stats=stats)
            if facts.enabled(mem.cfg):
                fr = facts.run(mem, obs_llm, b, root, dt.date.today().isoformat())
                stats["facts"] = stats.get("facts", []) + fr["ids"]
    if stats.get("dropped"):
        mem.proposals.metrics.dropped(stats["dropped"])
    ib.advance(session, "extracted", last)
    return stats


def process_document(mem, text: str, source: dict | None = None, obs_llm=None, judge_llm=None) -> dict:
    """Notes, reports, OCR text: speaker 'document' counts as authoritative.
    The source_doc entity is created because the user named the document."""
    source = dict(source or {})
    if obs_llm is None or judge_llm is None:
        o, j = llms(mem)
        obs_llm, judge_llm = obs_llm or o, judge_llm or j
    stats: dict = {"batches": 0}
    if not obs_llm.can_chat:
        stats["skipped"] = "no observer model configured"
        return stats
    src = {"type": "document", **({"model": obs_llm.model} if getattr(obs_llm, "model", "") else {})}
    if source.get("doc"):
        src["doc"] = str(source["doc"])
        if source.get("page") not in (None, ""):
            src["page"] = source["page"]
        if "source_doc" in mem.cfg.entity_types:
            m = mem._entity_match("source_doc", src["doc"], [])
            if not m:
                mem.entity_upsert("source_doc", src["doc"], status="accepted")
                m = mem._entity_match("source_doc", src["doc"], [])
            if m:
                src["doc_entity"] = m.id
    recorded, entities = _context_lists(mem)
    for b in document_batch(text, mem.cfg.observer.max_chars):
        raw, _ = extract.run(obs_llm, b, recorded, entities, mem.proposals.metrics.negatives(5),
                             mem.packs.proposable())
        stats["batches"] += 1
        stats["candidates"] = stats.get("candidates", 0) + len(raw)
        items = evaluate(mem, raw, b, src.get("doc", "document"), judge_llm, mem.cfg.observer.judge, stats)
        materialise(mem, items, src, explicit=True, stats=stats)
    if stats.get("dropped"):
        mem.proposals.metrics.dropped(stats["dropped"])
    return stats


def propose_manual(mem, kind: str, title: str, statement: str, quotes=None, rationale: str = "",
                   session: str = "", links=None, cause: str = "", fix: str = "", quantities=None,
                   tags=None) -> str:
    """/remember: the user asked for it, so no confirmation rule; quotes are
    verified against the session's recent inbox messages when available."""
    rows = []
    if not session:     # the agent does not know its session id: use the most recently active one
        import time
        cur = {s: c for s, c in mem.inbox.cursors().items() if time.time() - float(c.get("touched", 0)) < 6 * 3600}
        session = max(cur, key=lambda s: cur[s].get("touched", 0)) if cur else ""
    if session:
        last = mem.inbox.last_seq(session)
        rows = mem.inbox.read(session, max(0, last - 60), last)
    msgs = to_messages(rows)
    for i, m in enumerate(msgs, 1):
        m.ref = f"m{i}"
    batch = Batch(msgs or [Msg("m0", 0, "", "user", "")], 0, 0)
    evidence, unverified = [], 0
    for q in quotes or []:
        q = str(q.get("quote") if isinstance(q, dict) else q).strip()
        if not q:
            continue
        hit = next((m for m in reversed(msgs) if checks.quote_present(q, m.text)), None)
        if hit:
            evidence.append({"session": session, "msg": hit.ref, "mid": hit.mid, "seq": hit.seq,
                             "speaker": hit.speaker, "quote": q})
        else:
            unverified += 1
            evidence.append({"session": session, "speaker": "unverified", "quote": q})
    c = checks.normalise({"kind": kind, "title": title, "statement": statement, "state": "decided",
                          "evidence": [], "rationale": rationale, "links": links or [],
                          "quantities": quantities or [], "cause": cause, "fix": fix, "tags": tags or []})
    c["evidence"] = evidence
    from .. import redact as _redact      # a secret typed into /remember is caught by the sensitivity check
    for f in ("title", "statement", "rationale", "fix", "cause"):
        c[f] = _redact.redact(str(c.get(f) or ""))
    for ev in c["evidence"]:
        ev["quote"] = _redact.redact(ev["quote"])
    report = {"schema": checks.check_schema(c, mem.packs.proposable()), "sensitivity": checks.check_sensitivity(c),
              "links": checks.check_links(c, mem.graph.resolve),
              "quotes": "pass" if evidence and not unverified else ("unverified" if evidence else "none"),
              "source": "remember"}
    if report["schema"] != "pass":
        return f"Not proposed: kind must be one of {', '.join(mem.packs.proposable())} with a title and statement."
    if report["sensitivity"] != "pass":
        return "Not proposed: the text contains what looks like a secret."
    if c["kind"] == "lesson" and evidence and all(e.get("msg") for e in evidence):
        report["lesson"] = checks.check_lesson(c, batch, mem.packs.extract)   # signatures from the error quote
    c["checks"] = report
    place = dedupe.place(mem, c, None)
    if place["action"] == "merge":
        p = mem.proposals.get(place["target"])
        n = mem.proposals.merge_evidence(p, evidence) if p else 0
        return f"Already proposed as {place['target']}; added {n} quote(s) to it. Review with /review-memory."
    it = {"c": c, **place, "score": rank.score(c, place["action"])}
    p = mem.proposals.create(_proposal(it, {"type": "remember", **({"session": session} if session else {})}),
                             mem.cfg.observer.proposal_ttl_days)
    msg = f"Proposed {p.id} ({p.action} {p.kind}: {p.title})."
    if p.target:
        msg += f" Target {p.target}."
    if unverified:
        msg += f" {unverified} quote(s) could not be found in the session log and are marked unverified."
    return msg + " Accept it with /review-memory (memory_review_decide)."
