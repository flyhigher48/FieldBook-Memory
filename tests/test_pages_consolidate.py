"""v0.4 R4/R5: confidence, entity pages, consolidation."""
from fieldbook_memory import confidence, consolidate, entity_pages, retrieval


def _set(m, eid, **kw):
    e = m.store.get(eid)
    for k, v in kw.items():
        setattr(e, k, v)
    m.store.save(e)


# ---- confidence -------------------------------------------------------------------------------
def test_confidence_from_support_and_contradictions(bracket):
    m = bracket
    g = m.graph
    bare = confidence.score(g.nodes["A-0001"], g)
    assert abs(bare - 0.5) < 0.01 and confidence.dots(bare) == "●●○"
    d = confidence.support(g.nodes["D-0001"], g)
    assert d["runs"] >= 1 and d["docs"] >= 1            # verified_by V-0001, evidence file
    assert confidence.score(g.nodes["D-0001"], g) > 0.7
    m.record_assumption("Bolt holes are pinned", "Pinned supports at holes", force=True,
                        links=[{"rel": "contradicts", "to": "A-0001"}])
    g = m.graph
    assert confidence.score(g.nodes["A-0001"], g) < 0.4
    assert confidence.dots(confidence.score(g.nodes["A-0001"], g)) == "●○○"
    import dataclasses
    aged = dataclasses.replace(m.graph.nodes["A-0001"], updated="2023-01-01T00:00:00+00:00",
                               created="2023-01-01T00:00:00+00:00")
    old = confidence.support(aged, m.graph)
    assert old["age_years"] > 2 and confidence.score(aged, m.graph) < confidence.score(m.graph.nodes["A-0001"], m.graph)
    assert "confidence" in confidence.explain(m.graph.nodes["D-0001"], m.graph)


def test_confidence_factor_in_ranking(bracket):
    sel, _ = retrieval.select("check BRK-C", bracket.graph, bracket.cfg)
    # same graph score path, but D-0001 is well supported: ranks above its raw score
    assert sel["D-0001"].rank > sel["D-0001"].score
    assert abs(sel["A-0001"].rank - sel["A-0001"].score) < 0.05


# ---- entity pages -----------------------------------------------------------------------------
def test_entity_page_check_rules(bracket):
    g = bracket.graph
    nbs = entity_pages.neighbours(g, "part-bracket-rev-c")
    assert {n.id for n in nbs} >= {"D-0001", "V-0001", "A-0001"}
    kept, dropped = entity_pages.check([
        "- Fillets use C3D10M [D-0001]",
        "- Peak von Mises 412.3 MPa [V-0001]",
        "- Peak von Mises 999 MPa [V-0001]",          # invented number
        "- Bolts are torqued [L-0001]",               # not a 1-hop neighbour of the part
        "- Something without a citation",
    ], nbs)
    assert kept == ["- Fillets use C3D10M [D-0001]", "- Peak von Mises 412.3 MPa [V-0001]"]
    assert len(dropped) == 3 and any("999" in d for d in dropped)


def test_entity_page_proposal_accept_and_pack(bracket):
    m = bracket
    msg = entity_pages.propose(m, "part-bracket-rev-c")
    assert msg.startswith("Proposed PR-"), msg
    pid = msg.split()[1].rstrip(":")
    p = m.proposals.get(pid)
    assert p.action == "entity_summary" and p.source["model"] == "deterministic"
    assert p.source["level"] == "internal"
    assert entity_pages.propose(m, "part-bracket-rev-c").startswith("A page for")
    from fieldbook_memory.observer.proposals import review_text
    assert "**Entity page: Bracket Rev C**" in review_text(m)
    assert m.review_decide(pid, "accept").startswith("Entity page for part-bracket-rev-c saved")
    e = m.store.get("part-bracket-rev-c")
    attrs, bullets = entity_pages.parse(e)
    assert attrs["hash"] == p.source["hash"] and any("[D-0001]" in b for b in bullets)
    assert not entity_pages.stale(m.graph, e)
    assert entity_pages.propose(m, "part-bracket-rev-c").endswith("up to date.")
    t = m.context_pack("check BRK-C").text
    assert "Entity pages:\n- part-bracket-rev-c:" in t
    # a new neighbour makes the page stale; refresh proposes a new one with a diff
    m.record_assumption("Bracket preload 5 kN", "Bolt preload is 5 kN.", applies_to=["part-bracket-rev-c"])
    assert entity_pages.stale(m.graph, m.store.get("part-bracket-rev-c"))
    out = entity_pages.refresh(m)
    assert out and out[0].startswith("Proposed")
    assert "```diff" in review_text(m)


def test_entity_page_llm_draft_is_checked(bracket):
    class L:
        can_chat = True
        model = "fake-draft"

        def chat(self, *a, **k):
            return ("- Fillet mesh uses C3D10M [D-0001]\n- Converged at 0.5 mm [V-0001]\n"
                    "- Fatigue life is 2e6 cycles [V-0001]\n- Uses steel [X-0042]")
    msg = entity_pages.propose(bracket, "part-bracket-rev-c", llm=L())
    p = bracket.proposals.get(msg.split()[1].rstrip(":"))
    assert p.source["model"] == "fake-draft"
    assert p.statement.splitlines() == ["- Fillet mesh uses C3D10M [D-0001]", "- Converged at 0.5 mm [V-0001]"]
    assert "2e+06" in p.note and "X-0042" in p.note


# ---- consolidation ----------------------------------------------------------------------------
def _lessons(m, n, sig="TOO MANY ATTEMPTS MADE FOR THIS INCREMENT", fix="add contact stabilization"):
    for i in range(n):
        m.record_lesson(f"Stall number {i} in step {i}", f"step {i} stalls", fix=fix, signatures=[sig],
                        force=True)


def test_consolidation_promotes_and_caps(bracket):
    m = bracket
    _lessons(m, 3)
    out = consolidate.run(m)
    assert any("promote" in o for o in out)
    assert consolidate.run(m) == [] or not any("promote" in o for o in consolidate.run(m))  # not repeated
    pid = next(o.split()[0] for o in out if "promote" in o)
    msg = m.review_decide(pid, "accept")
    assert msg.startswith("Saved P-"), msg
    pr = m.store.get(msg.split()[1])
    assert pr.origin == "consolidation" and sum(ln["rel"] == "derived_from" for ln in pr.links) >= 3
    assert not consolidate.due(m)


def test_merge_and_unmerge(bracket):
    m = bracket
    m.record_decision("Use C3D10M elements for bracket fillets", "Same as D-0001, recorded twice.", force=True,
                      applies_to=["part-bracket-rev-c"])
    out = consolidate.run(m)
    merge = next(o for o in out if " merge:" in o)
    pid = merge.split()[0]
    before = m.store.get("D-0002").path.read_text(encoding="utf-8")
    assert "Merged D-0002 into D-0001" in m.review_decide(pid, "accept")
    assert m.store.get("D-0002").status == "superseded" and "## Merged from D-0002" in m.store.get("D-0001").body
    assert m.graph.latest("D-0002") == "D-0001"
    assert m.store.get("D-0001").valid_until == ""
    assert consolidate.unmerge(m, pid).startswith("Restored 2")
    assert m.store.get("D-0002").path.read_text(encoding="utf-8") == before
    assert m.store.get("D-0002").status == "accepted"


def test_conflict_flag_and_rejection_memory(bracket):
    m = bracket
    m.record_assumption("Fixed support at bolt holes, 4 bolts", "Four bolts, preload 5 kN.", force=True,
                        applies_to=["part-bracket-rev-c"])
    m.record_assumption("Fixed support at bolt holes, 6 bolts", "Six bolts, preload 8 kN.", force=True,
                        applies_to=["part-bracket-rev-c"])
    out = consolidate.run(m)
    assert out[0].split()[1] == "flag_conflict:"            # conflicts rank first
    pid = out[0].split()[0]
    assert m.review_decide(pid, "reject", "wrong").startswith("Rejected")
    again = consolidate.run(m)
    assert not any("flag_conflict" in o and "A-0002" in o and "A-0003" in o for o in again)


def test_deprecate_low_value_entries(bracket):
    m = bracket
    _set(m, "A-0001", created="2025-01-01T00:00:00+00:00", updated="2025-01-01T00:00:00+00:00")
    m.record_assumption("Bolt holes are pinned", "Pinned", force=True, links=[{"rel": "contradicts", "to": "A-0001"}])
    for i in range(25):
        m.usage.injected(f"s{i}", ["A-0001"], "", "q")
    out = consolidate.run(m, dry_run=True)
    assert any("deprecate" in o and "A-0001" in o for o in out)


# ---- ask ------------------------------------------------------------------------------------
class _AskLLM:
    can_chat = True
    model = "fake-ask"

    def __init__(self, answer, gaps=()):
        self.answer, self.gaps = answer, list(gaps)

    def chat_json(self, *a, **k):
        return {"answer": self.answer, "gaps": self.gaps}


def test_ask_keeps_only_cited_checked_sentences(bracket):
    from fieldbook_memory import ask
    llm = _AskLLM("Fillets use C3D10M to avoid volumetric locking [D-0001]. "
                  "The mesh converged with peak von Mises 412.3 MPa [V-0001]. "
                  "It also passed a fatigue check at 300 MPa [V-0001]. "
                  "Everyone agreed it was fine. "
                  "Bolts are torqued to spec [L-9999].", gaps=["torque values"])
    r = ask.ask(bracket, "why C3D10M for the bracket fillet and is the mesh converged?", llm=llm)
    assert r["answer"] == ("Fillets use C3D10M to avoid volumetric locking [D-0001]. "
                           "The mesh converged with peak von Mises 412.3 MPa [V-0001].")
    assert len(r["removed"]) == 3 and r["gaps"] == ["torque values"] and r["model"] == "fake-ask"
    assert {s["id"] for s in r["sources"]} == {"D-0001", "V-0001"}
    text = ask.render(r)
    assert "Sources:" in text and "Gaps:" in text and "Removed 3 sentence(s)" in text


def test_ask_extractive_without_model_and_empty(bracket):
    r = bracket.ask("bracket fillet C3D10M", as_dict=True)
    assert r["model"] == "extractive" and "[D-0001]" in r["answer"]
    none = bracket.ask("write a haiku about cats", as_dict=True)
    assert none["answer"] == "" and "nothing" in none["gaps"][0]


def test_ask_respects_classification_and_as_of(bracket):
    from fieldbook_memory import ask
    m = bracket
    _set(m, "D-0001", level="restricted")
    srcs, _ = ask.sources(m, "bracket fillet C3D10M")
    assert "D-0001" not in [e.id for e in srcs]
    _set(m, "D-0001", level="", valid_from="2026-05-01")
    srcs, _ = ask.sources(m, "bracket fillet C3D10M", as_of="2026-01-01")
    assert "D-0001" not in [e.id for e in srcs]


def test_server_ask_and_timeline_tools(bracket):
    from fieldbook_memory import server
    server._MEM = bracket
    try:
        assert "[D-0001]" in server.memory_ask("bracket fillet C3D10M")
        assert "D-0001" in server.memory_timeline("part-bracket-rev-c")
        assert "D-0001" in server.memory_search("bracket fillets", as_of="2099-01-01")
    finally:
        server._MEM = None
