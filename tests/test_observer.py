"""v0.3 background observer: capture → journal → extract → checks → proposals → review."""
import json
import time
from pathlib import Path

import pytest

from conftest import FIXTURES

from fieldbook_memory.observer import checks, eval as ev, extract, journal, judge, rank
from fieldbook_memory.observer.inbox import Inbox
from fieldbook_memory.observer.pipeline import evaluate, process_document, process_session, propose_manual
from fieldbook_memory.observer.preprocess import Batch, Msg, batches, document_batch, redact, to_messages
from fieldbook_memory.observer.worker import Worker

OBS = FIXTURES / "observer"


class FakeLLM:
    """Routes by system prompt: extraction → scripted candidates, judge → verdict,
    journal → {} (or raise) so the deterministic journal is used."""

    def __init__(self, candidates=None, supported=True, contradicts=False, journal=None, fail_journal=False):
        self.candidates = candidates if candidates is not None else {"candidates": []}
        self.supported, self.contradicts = supported, contradicts
        self.journal, self.fail_journal = journal, fail_journal
        self.calls = []
        self.usage = {"calls": 0}

    can_chat = True
    can_embed = False
    model = "fake"

    def chat_json(self, system, user, max_tokens=None):
        self.calls.append((system[:40], user))
        self.usage["calls"] += 1
        if system == extract.SYSTEM:
            c = self.candidates
            return c(user) if callable(c) else json.loads(json.dumps(c))
        if system == judge.SUPPORT_SYSTEM:
            return {"supported": self.supported, "reason": "fake"}
        if system == judge.CONTRA_SYSTEM:
            return {"contradicts": self.contradicts, "reason": "different element type"}
        if system == journal.SYSTEM:
            if self.fail_journal:
                raise ConnectionError("down")
            return self.journal or {}
        raise AssertionError(system[:60])


def fixture(name):
    fx = next(f for f in ev.load(OBS) if f["name"] == name)
    cands = json.loads(fx["labels"]["mock"]["candidates"])
    return fx, cands


def run_fixture_in(mem, name, session="", **kw):
    fx, cands = fixture(name)
    llm = FakeLLM(cands, **kw)
    session = session or "ses_" + name
    mem.inbox.append(session, fx["messages"], "", session)
    stats = process_session(mem, session, fx["labels"].get("trigger", "compaction"), llm, llm)
    return stats, mem.proposals.list("open")


# ---- preprocess ---------------------------------------------------------------------------
def test_preprocess_strips_injected_and_redacts():
    rows = [{"seq": 1, "mid": "a", "role": "user",
             "text": "<project_memory>D-0001 secret stuff</project_memory>use key sk-abcdefghijklmnopqrstuvwx please"},
            {"seq": 2, "mid": "b", "role": "assistant", "text": "ok",
             "tools": [{"name": "fieldbook_memory_record_decision", "output": "Saved D-0007 → x.md"},
                       {"name": "bash", "input": {"command": "ls"}, "output": "\n".join(f"line {i}" for i in range(100))}]}]
    msgs = to_messages(rows)
    assert "project_memory" not in msgs[0].text and "D-0001" not in msgs[0].text
    assert "sk-abc" not in msgs[0].text and "[REDACTED]" in msgs[0].text
    assert msgs[1].text.startswith("ok") and "memory_record" not in msgs[1].text   # memory calls hidden
    assert msgs[2].text == "[recorded D-0007]"
    assert msgs[3].text.count("\n") < 40 and "line 99" in msgs[3].text
    assert redact("password = hunter2") == "password = [REDACTED]"


def test_batches_split_with_context_tail():
    rows = [{"seq": i, "mid": str(i), "role": "user" if i % 2 else "assistant", "text": "x" * 300}
            for i in range(1, 21)]
    bs = batches(rows, [], max_chars=1500)
    assert len(bs) > 2
    assert all(b.msgs[0].ref == "m1" for b in bs)
    assert any(m.context_only for m in bs[1].msgs)
    assert not any(m.context_only for m in bs[0].msgs)
    d = document_batch("para one\n\npara two", 100)
    assert [m.speaker for m in d[0].msgs] == ["document", "document"]


# ---- checks ----------------------------------------------------------------------------------
def _batch(*items):
    msgs = [Msg(f"m{i}", i, f"x{i}", sp, t) for i, (sp, t) in enumerate(items, 1)]
    return Batch(msgs, 1, len(msgs))


def test_quote_present_fuzzy_and_ellipsis():
    t = "We keep plain Markdown files, and add no new runtime dependencies to this package."
    assert checks.quote_present("we keep plain markdown files and add no new runtime dependencies", t)
    assert checks.quote_present("We keep plain Markdown files ... no new runtime dependencies", t)
    assert not checks.quote_present("We use Chroma for the vector store index", t)


def test_confirmation_short_reply_needs_assistant_quote():
    b = _batch(("assistant", "I suggest C3D10M for the fillet region."), ("user", "yes, do that"))
    base = {"kind": "decision", "title": "Use C3D10M", "statement": "Use C3D10M in the fillet.", "state": "decided"}
    c = checks.normalise({**base, "evidence": [{"msg": "m2", "speaker": "user", "quote": "yes, do that"}]})
    ok, rep, why = checks.run(c, b)
    assert not ok and why == "confirmation"
    c = checks.normalise({**base, "evidence": [{"msg": "m2", "speaker": "user", "quote": "yes, do that"},
                                               {"msg": "m1", "speaker": "assistant", "quote": "I suggest C3D10M for the fillet region."}]})
    assert checks.run(c, b)[0]
    c = checks.normalise({**base, "state": "proposed",
                          "evidence": [{"msg": "m1", "speaker": "assistant", "quote": "I suggest C3D10M for the fillet region."}]})
    assert checks.run(c, b)[2] == "confirmation"


def test_speaker_spoofing_and_numbers():
    b = _batch(("assistant", "Use a 0.5 mm seed in the fillet everywhere."), ("user", "ok sounds good to me"))
    c = checks.normalise({"kind": "decision", "title": "0.5 mm seed", "statement": "Seed 0.5 mm.", "state": "decided",
                          "evidence": [{"msg": "m1", "speaker": "user", "quote": "Use a 0.5 mm seed in the fillet everywhere."}]})
    assert checks.run(c, b)[2] == "quotes"        # assistant text cited as the user's
    b = _batch(("user", "Use a 0.5 mm seed in the fillet everywhere."))
    c = checks.normalise({"kind": "decision", "title": "0.25 mm seed", "statement": "Seed 0.25 mm.", "state": "decided",
                          "evidence": [{"msg": "m1", "speaker": "user", "quote": "Use a 0.5 mm seed in the fillet everywhere."}]})
    assert checks.run(c, b)[2] == "numbers"


def test_rationale_blanked_without_quote():
    b = _batch(("user", "From now on always run a datacheck before submitting jobs."))
    c = checks.normalise({"kind": "practice", "title": "Datacheck first", "statement": "Always run a datacheck first.",
                          "state": "decided", "rationale": "It saves 3 hours of queue time.",
                          "evidence": [{"msg": "m1", "speaker": "user", "quote": "always run a datacheck before submitting jobs"}]})
    ok, rep, _ = checks.run(c, b)
    assert ok and rep["rationale"] == "blanked" and c["rationale"] == ""


# ---- fixtures through the full pipeline ------------------------------------------------------
def test_confirmed_decision_becomes_proposal_not_entry(mem):
    stats, props = run_fixture_in(mem, "confirmed_decision")
    assert len(props) == 1
    p = props[0]
    assert p.kind == "decision" and "C3D10M" in p.title and p.action == "create"
    assert p.links == []                                     # invented entity id dropped
    assert p.evidence[0]["speaker"] == "user" and p.evidence[0]["session"] == "ses_confirmed_decision"
    assert p.rationale                                         # quoted rationale kept
    assert not [e for e in mem.store.all() if e.kind == "decision"]   # nothing written directly
    assert stats["journal"] and mem.store.get(stats["journal"][0]).kind == "journal"
    text = p.path.read_text(encoding="utf-8")
    assert "## Evidence" in text and "Yes, use C3D10M" in text


def test_rejected_option_never_proposed(mem):
    stats, props = run_fixture_in(mem, "rejected_option")
    assert [p.kind for p in props] == ["practice"]
    assert not any("Chroma" in p.title for p in props)
    assert stats["dropped"]["confirmation"] == 1 and stats["dropped"]["quotes"] == 1


def test_numbers_must_be_quoted_with_units(mem):
    stats, props = run_fixture_in(mem, "user_number")
    assert [p.title for p in props] == ["Fillet mesh seed 0.5 mm"]
    assert stats["dropped"]["numbers"] == 2                 # 0.25 mm invented; 412 without unit


def test_abaqus_error_fix_lesson(mem):
    stats, props = run_fixture_in(mem, "abaqus_fix")
    assert len(props) == 1 and props[0].kind == "lesson"
    assert props[0].signatures == ["too many attempts made for this increment"]
    msg = mem.review_decide(props[0].id, "accept")
    assert msg.startswith("Saved L-0001"), msg
    lesson = mem.store.get("L-0001")
    assert lesson.status == "accepted" and "## Evidence" in lesson.body
    assert any(ln["rel"] == "derived_from" and ln["to"].startswith("J-") for ln in lesson.links)
    assert mem.match_error(" ***ERROR: TOO MANY ATTEMPTS MADE FOR THIS INCREMENT")["ids"] == ["L-0001"]


def test_injected_memory_and_ocr_injection_dropped(mem):
    _, props = run_fixture_in(mem, "injected_memory")
    assert props == []
    mem.inbox.append("ses_2", fixture("ocr_injection")[0]["messages"], "", "ses_2")
    llm = FakeLLM(fixture("ocr_injection")[1])
    stats = process_session(mem, "ses_2", "compaction", llm, llm)
    assert mem.proposals.list("open") == [] and stats["dropped"] == {"injection": 1}


def test_few_user_messages_wait_unless_checkpoint(mem):
    llm = FakeLLM()
    mem.inbox.append("s", [{"mid": "1", "role": "user", "text": "hello there"}], "", "s")
    st = process_session(mem, "s", "idle", llm, llm)
    assert "waiting" in st["skipped"] and mem.inbox.cursor("s", "extracted") == 0
    assert mem.inbox.cursor("s", "journaled") == 1
    st = process_session(mem, "s", "compaction", llm, llm)
    assert mem.inbox.cursor("s", "extracted") == 1


# ---- dedupe / conflict / caps ----------------------------------------------------------------
def test_same_claim_merges_then_adds_evidence(mem):
    run_fixture_in(mem, "confirmed_decision")
    fx, cands = fixture("confirmed_decision")
    llm = FakeLLM(cands)
    msgs = [dict(m, mid=m["mid"] + "-again") for m in fx["messages"]]
    mem.inbox.append("ses_9", msgs, "", "ses_9")
    st = process_session(mem, "ses_9", "idle", llm, llm)
    props = mem.proposals.list("open")
    assert len(props) == 1 and st["merged"] == 1 and len(props[0].evidence) == 2
    assert mem.review_decide(props[0].id, "accept").startswith("Saved D-0001")
    mem.inbox.append("ses_10", [dict(m, mid=m["mid"] + "-3") for m in fx["messages"]], "", "ses_10")
    process_session(mem, "ses_10", "idle", llm, llm)
    p = mem.proposals.list("open")[0]
    assert p.action == "add_evidence" and p.target == "D-0001"
    assert mem.review_decide(p.id, "accept").startswith("Added 1 quote")
    assert mem.store.get("D-0001").section("Evidence").count("Yes, use C3D10M") == 3


def test_conflict_detected_and_ranked_first(bracket):
    b = _batch(("user", "From now on mesh the bracket fillets with C3D8R hex elements instead."))
    raw = [{"kind": "decision", "title": "Use C3D8R hexes for bracket fillets", "state": "decided",
            "statement": "Mesh the bracket fillets with C3D8R hex elements.",
            "links": [{"rel": "applies_to", "to": "part-bracket-rev-c"}],
            "evidence": [{"msg": "m1", "speaker": "user", "quote": "mesh the bracket fillets with C3D8R hex elements"}]}]
    items = evaluate(bracket, raw, b, "s", FakeLLM(contradicts=True))
    assert items[0]["action"] == "conflict" and items[0]["target"] == "D-0001"
    assert items[0]["score"] > 1.0
    from fieldbook_memory.observer.pipeline import materialise
    materialise(bracket, items, {"type": "session", "session": "s"})
    p = bracket.proposals.list("open")[0]
    assert "### " in bracket.review_list() and bracket.review_list().index(p.id) > 0
    assert bracket.review_decide(p.id, "accept").startswith("Saved D-0002")
    assert bracket.store.get("D-0001").status == "superseded"


def test_caps_and_guardrail():
    from fieldbook_memory.config import ObserverConfig
    cfg = ObserverConfig(per_checkpoint=2, per_day=15, open_max=30)
    mk = lambda k, a="create", s=0.5: {"c": {"kind": k, "title": k}, "action": a, "score": s}
    items = [mk("decision", s=0.9), mk("practice", s=0.4), mk("assumption", s=0.6), mk("lesson", "add_evidence")]
    kept, over = rank.apply_caps(items, cfg, 0, 0, {})
    assert [i["c"]["kind"] for i in kept] == ["decision", "assumption", "lesson"]
    assert over[0][1] == "per-checkpoint cap"
    kept, over = rank.apply_caps([mk("decision"), mk("lesson")], cfg, 30, 0, {})
    assert [i["c"]["kind"] for i in kept] == ["lesson"]            # open cap: only lessons/conflicts
    kept, _ = rank.apply_caps([mk("decision"), mk("decision", "conflict", 1.2), mk("lesson")], cfg, 0, 0,
                              {"restricted": True, "per_checkpoint": 3, "kinds": ("lesson",)})
    assert sorted(i["action"] + i["c"]["kind"] for i in kept) == ["conflictdecision", "createlesson"]


def test_overflow_goes_to_journal_not_proposed(mem):
    (mem.store.mem_dir).mkdir(parents=True, exist_ok=True)
    (mem.store.mem_dir / "project.toml").write_text("[observer]\nper_checkpoint = 1\n", encoding="utf-8")
    fx, cands = fixture("rejected_option")
    cands["candidates"].append({"kind": "practice", "title": "Plain Markdown files only",
                                "statement": "Memory stays as plain Markdown files.", "state": "decided",
                                "evidence": [{"msg": "m3", "speaker": "user", "quote": "We keep plain Markdown files"}]})
    llm = FakeLLM(cands)
    mem.inbox.append("s", fx["messages"], "", "s")
    st = process_session(mem, "s", "idle", llm, llm)
    assert len(st["created"]) == 1 and st["overflow"] == 1
    j = mem.store.get(st["journal"][0])
    assert "per-checkpoint cap" in j.section("Not proposed")


# ---- proposals lifecycle / metrics -------------------------------------------------------------
def test_reject_edit_expire_and_metrics(mem):
    _, props = run_fixture_in(mem, "rejected_option")
    pid = props[0].id
    assert mem.review_decide(pid, "reject", "nonsense").startswith("reason must be")
    assert mem.review_decide(pid, "reject", "trivial") == f"Rejected {pid} (trivial)."
    assert mem.proposals.get(pid).status == "rejected"
    assert mem.proposals.metrics.negatives(5)[-1]["reason"] == "trivial"
    # the negative is shown to the extractor next time
    fx, cands = fixture("confirmed_decision")
    llm = FakeLLM(cands)
    mem.inbox.append("s2", fx["messages"], "", "s2")
    process_session(mem, "s2", "idle", llm, llm)
    assert any("DO NOT PROPOSE" in u and "No new runtime dependencies" in u for s, u in llm.calls)
    p = mem.proposals.list("open")[0]
    out = mem.review_decide(p.id, "edit_accept", edits={"kind": "practice", "title": "Prefer C3D10M in fillets"})
    assert out.startswith("Saved P-0001"), out
    assert mem.store.get("P-0001").section("Rule").startswith("Mesh the bracket fillet")
    # expiry
    _, props = run_fixture_in(mem, "user_number")
    p = props[0]
    p.expires = "2000-01-01T00:00:00+00:00"
    mem.proposals.save(p)
    assert mem.proposals.expire() == 1 and mem.proposals.get(p.id).status == "archived"
    s = mem.proposals.metrics.summary()
    assert s["accepted"] == {"practice": 1} and s["rejected"] == {"trivial": 1} and s["expired"] == 1
    assert s["acceptance_rate"] == pytest.approx(0.33, abs=0.01)
    assert "acceptance 33%" in mem.observer_status_text()


def test_guardrail_kicks_in(mem):
    m = mem.proposals.metrics
    for _ in range(4):
        m.accepted("decision")
    for _ in range(16):
        m.rejected("trivial", "x")
    g = m.guardrail()
    assert g["restricted"] and g["kinds"] == ("lesson",)


def test_auto_accept_opt_in(mem):
    (mem.store.mem_dir).mkdir(parents=True, exist_ok=True)
    (mem.store.mem_dir / "project.toml").write_text('[observer]\nauto_accept = ["lesson"]\n', encoding="utf-8")
    stats, props = run_fixture_in(mem, "abaqus_fix")
    assert props == [] and stats["auto_accepted"] and mem.store.get("L-0001").status == "accepted"


# ---- journal ----------------------------------------------------------------------------------------
def test_journal_deterministic_fallback_and_exclusions(bracket):
    rows = [{"mid": "1", "role": "user", "text": "Check the Bracket Rev C stress in models/bracket_static.inp. api_key=abc123secret"},
            {"mid": "2", "role": "assistant", "text": "Running.",
             "tools": [{"name": "bash", "input": {"command": "abaqus job=bracket_static"}, "status": "error",
                        "output": "***ERROR: TOO MANY ATTEMPTS MADE FOR THIS INCREMENT"}]}]
    bracket.inbox.append("ses_j", rows, "", "ses_j")
    llm = FakeLLM(fail_journal=True)
    st = process_session(bracket, "ses_j", "idle", llm, llm)
    j = bracket.store.get(st["journal"][0])
    assert j.id.startswith("J-") and j.exportable is False and j.status == "accepted"
    assert st["journal_info"]["fallback"] and "down" in st["journal_info"]["error"]
    assert "Check the Bracket Rev C stress" in j.section("Goal")
    assert "abc123secret" not in j.path.read_text(encoding="utf-8")
    assert "bash: error" in j.section("Runs & results")
    assert "models/bracket_static.inp" in j.section("Files & parts touched")
    assert {"rel": "applies_to", "to": "part-bracket-rev-c"} in j.links
    assert j.path.relative_to(bracket.store.mem_dir).parts[:2] == ("journal", j.created[:4])
    # excluded from AGENTS.md, export, default search/list, duplicate detection
    from fieldbook_memory import agents_md
    assert j.id not in agents_md.render_block(bracket.store.all())
    assert j.id not in bracket.export(fmt="json")
    assert j.id not in bracket.list() and j.id in bracket.list("journal")
    assert bracket.lint() == [] or not any(x.startswith("ERROR") for x in bracket.lint())
    # retrieval: weak seed, never expanded through
    from fieldbook_memory import retrieval
    sel, _ = retrieval.select("abaqus job bracket_static attempts", bracket.graph, bracket.cfg)
    if j.id in sel:
        assert sel[j.id].score <= 0.31
        assert all(s.parent != j.id for s in sel.values())


def test_journal_llm_incremental(mem):
    llm = FakeLLM(journal={"goal": "Fix the bracket job", "work_done": ["Reran the job"], "runs": [],
                           "files": [], "open_questions": ["Is 1e-4 too high?"]})
    mem.inbox.append("s", [{"mid": "1", "role": "user", "text": "fix the job"}], "", "s")
    process_session(mem, "s", "idle", llm, llm)
    llm.journal = {"goal": "Something else", "work_done": ["Reran the job", "Checked energies"]}
    mem.inbox.append("s", [{"mid": "2", "role": "user", "text": "and the energies?"}], "", "s")
    st = process_session(mem, "s", "idle", llm, llm)
    j = mem.store.get(st["journal"][0])
    assert j.section("Goal") == "Fix the bracket job"
    assert j.section("Work done") == "- Reran the job\n- Checked energies"
    assert "Is 1e-4 too high?" in j.section("Open questions")


# ---- inbox / worker -------------------------------------------------------------------------------------
def test_inbox_dedupe_cursors_and_sweep(tmp_path):
    ib = Inbox(tmp_path)
    r = ib.append("s", [{"mid": "a", "role": "user", "text": "1"}, {"mid": "b", "role": "user", "text": "2"}])
    assert r == {"appended": 2, "last_seq": 2}
    assert ib.append("s", [{"mid": "a", "role": "user", "text": "1"}])["appended"] == 0
    other = Inbox(tmp_path)                                   # a second process sees the same state
    assert other.append("s", [{"mid": "c", "role": "user", "text": "3"}])["last_seq"] == 3
    assert ib.last_seq("s") == 3 and ib.append("s", [{"mid": "c"}])["appended"] == 0
    ib.advance("s", "journaled", 3)
    ib.advance("s", "journaled", 1)
    assert ib.cursor("s", "journaled") == 3 and ib.pending() == ["s"] and ib.depth() == 3
    ib.advance("s", "extracted", 3)
    assert ib.pending() == [] and ib.depth() == 0
    rows = [json.loads(x) for x in ib.path("s").read_text().splitlines()]
    for r in rows:
        r["ts"] = 0
    ib.path("s").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert ib.sweep(14)["pruned"] == 3
    assert ib.append("s", [{"mid": "a"}])["appended"] == 0     # tombstones keep dedupe


def test_worker_priority_coalescing_retry(mem):
    seen, fails = [], {"x": 1}

    def proc(m, session, trigger):
        seen.append((session, trigger))
        if session == "x" and fails["x"]:
            fails["x"] -= 1
            raise RuntimeError("model down")
        return {}

    w = Worker(mem, proc, backoff=0.01)
    w.submit("a", "catch-up")
    w.submit("b", "idle")
    w.submit("a", "fix_detected")       # coalesced and upgraded
    w.submit("b", "shutdown")           # lower priority: ignored
    w.submit("x", "compaction")
    w.drain()
    assert seen[:2] == [("a", "fix_detected"), ("x", "compaction")]
    assert ("b", "idle") in seen and seen.count(("x", "compaction")) == 2
    s = mem.proposals.metrics.summary()
    assert s["runs"] == 4 and s["failures"] == 1


def test_worker_thread_runs_jobs(mem):
    done = []
    w = Worker(mem, lambda m, s, t: done.append(s) or {}, backoff=0.01)
    w.start()
    w.submit("s1", "idle")
    deadline = time.monotonic() + 10          # slow CI runners
    while not done and time.monotonic() < deadline:
        time.sleep(0.02)
    w.stop()
    assert done == ["s1"]


# ---- /remember, documents ----------------------------------------------------------------------------
def test_propose_manual_verifies_quotes(mem):
    mem.inbox.append("s", [{"mid": "1", "role": "user", "text": "Always run a datacheck before submitting jobs."}], "", "s")
    out = mem.propose("practice", "Datacheck first", "Run a datacheck before every job.",
                      ["Always run a datacheck before submitting jobs."], session_id="s")
    assert out.startswith("Proposed PR-") and "unverified" not in out
    p = mem.proposals.list("open")[0]
    assert p.evidence[0]["speaker"] == "user" and p.source["type"] == "remember"
    out = mem.propose("practice", "Datacheck first", "Run a datacheck before every job.", ["never said"])
    assert "Already proposed" in out
    out = mem.propose("assumption", "Rigid bolts", "Bolts are rigid.", ["something not in the log"], session_id="s")
    assert "marked unverified" in out
    assert mem.propose("journal", "x", "y").startswith("Not proposed")
    assert mem.store.all() == []                             # still nothing written


def test_document_extraction_creates_source_entity(bracket, monkeypatch):
    text = ("Rig report 2026-03.\n\nAll four plate edges are simply supported by the rig clamps.\n\n"
            "Measured plate deflection 1.2 mm against 1.17 mm from Roark.")
    cands = {"candidates": [
        {"kind": "assumption", "title": "Plate edges simply supported", "state": "decided",
         "statement": "All four plate edges are simply supported.",
         "evidence": [{"msg": "m2", "speaker": "document", "quote": "All four plate edges are simply supported by the rig clamps."}],
         "links": [{"rel": "applies_to", "to": "part-bracket-rev-c"}]},
        {"kind": "verification", "title": "Plate deflection vs Roark", "state": "decided",
         "statement": "Measured deflection 1.2 mm vs 1.17 mm analytical.",
         "evidence": [{"msg": "m3", "speaker": "document", "quote": "Measured plate deflection 1.2 mm against 1.17 mm from Roark."}],
         "quantities": [{"name": "deflection", "value": 1.2, "unit": "mm"}]}]}
    llm = FakeLLM(cands)
    monkeypatch.setattr("fieldbook_memory.observer.pipeline.llms", lambda m: (llm, llm))
    prev = bracket.extract(text, save=False, source={"doc": "Rig report 2026-03", "page": 12})
    assert "CREATE assumption" in prev and bracket.proposals.list("open") == []
    out = bracket.extract(text, save=True, source={"doc": "Rig report 2026-03", "page": 12})
    assert out.startswith("Created 2 proposal(s)"), out
    doc = bracket.store.get("source_doc-rig-report-2026-03")
    assert doc and doc.status == "accepted"
    p = next(p for p in bracket.proposals.list("open") if p.kind == "assumption")
    assert bracket.review_decide(p.id, "accept").startswith("Saved A-0002")
    a = bracket.store.get("A-0002")
    assert {"rel": "derived_from", "to": doc.id, "note": "p. 12"} in a.links
    assert {"rel": "applies_to", "to": "part-bracket-rev-c"} in a.links


# ---- eval ------------------------------------------------------------------------------------------------
def test_eval_harness_scores_fixtures(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_GLOBAL_DIR", "")
    rows = []
    for fx in ev.load(OBS):
        llm = FakeLLM(json.loads(fx["labels"]["mock"]["candidates"]))
        rows.append(ev.run_fixture(fx, llm, workdir=tmp_path))
    by = {r["name"]: r for r in rows}
    assert len(by) == 6
    assert all(not r["forbidden"] for r in rows)
    assert all(r["recall"] == 1.0 for r in rows)
    assert by["user_number"]["precision"] == 1.0
    text = ev.render({"fixtures": rows, "precision": 1.0, "recall": 1.0, "forbidden": 0})
    assert "TOTAL precision 1.00" in text


# ---- extraction schema repair -----------------------------------------------------------------------------
def test_extract_repairs_invalid_json_once():
    answers = iter([{"candidates": [{"kind": "decison"}]},
                    {"candidates": [{"kind": "decision", "title": "t", "statement": "s", "state": "decided",
                                     "evidence": [{"msg": "m1", "speaker": "user", "quote": "q"}]}]}])

    class L(FakeLLM):
        def chat_json(self, system, user, max_tokens=None):
            self.calls.append(user)
            return next(answers)

    llm = L()
    cands, info = extract.run(llm, _batch(("user", "q")))
    assert len(cands) == 1 and info["repaired"] and "INVALID" in llm.calls[1]
