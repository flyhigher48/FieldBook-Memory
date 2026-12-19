from fieldbook_memory import retrieval
from fieldbook_memory.retrieval import est_tokens


def test_pack_has_constants_and_graph_context(bracket):
    pack = bracket.context_pack("change the mesh at the bracket fillet")
    t = pack.text
    assert t.startswith("<project_memory>\nConstants: units N, mm, s, tonne, MPa | solver Abaqus 2024")
    assert t.rstrip().endswith("</project_memory>")
    assert "D-0001" in pack.ids
    assert "V-0001" in pack.ids          # verified_by neighbour
    assert "part-bracket-rev-c" in pack.ids
    assert "memory_get" in t


def test_relevance_floor_gives_constants_only(bracket):
    pack = bracket.context_pack("write a haiku about cats")
    assert pack.ids == []
    assert pack.text == ("<project_memory>\nConstants: units N, mm, s, tonne, MPa | solver Abaqus 2024\n"
                         "</project_memory>")
    assert "relevance floor" in pack.reason


def test_nothing_without_constants(mem):
    mem.record_decision("Use ruff", "ruff for lint")
    assert mem.context_pack("poem about the sea").text == ""


def test_literal_entity_seed(bracket):
    # "BRK-C" matches no entry text strongly, but it is an alias of the part
    sel, _ = retrieval.select("check BRK-C", bracket.graph, bracket.cfg)
    assert sel["part-bracket-rev-c"].score == 1.0 and sel["part-bracket-rev-c"].parent is None
    assert sel["A-0001"].parent == "part-bracket-rev-c"


def test_focus_path_seed(bracket):
    sel, _ = retrieval.select("abaqus_run_job {}", bracket.graph, bracket.cfg,
                              focus_paths=["models/bracket_static.inp"], root=bracket.root)
    assert sel["D-0001"].score == 1.0 and sel["D-0001"].why == "evidence path in tool input"


def test_expansion_weights_and_decay(bracket):
    sel, _ = retrieval.select("check BRK-C", bracket.graph, bracket.cfg)
    # part —(applies_to ←)— A-0001 at depth 1: 1.0 * 0.8 * 0.6
    assert abs(sel["A-0001"].score - 0.48) < 1e-9
    assert sel["A-0001"].direction == "in" and sel["A-0001"].rel == "applies_to"
    # depth 2: part ← D-0001 (applies_to .8) → V-0001 ... V is also directly on the part
    assert sel["V-0001"].depth == 1
    # L-0001 is two hops away: part ← D-0001 ← fixed_by L-0001 = .48 * .9 * .6
    assert abs(sel["L-0001"].score - 0.48 * 0.9 * 0.6) < 1e-9 and sel["L-0001"].depth == 2


def test_contradicts_always_surfaces(bracket):
    m = bracket
    m.record_assumption("Bolt holes are pinned, not fixed", "Pinned supports at holes", force=True,
                        links=[{"rel": "contradicts", "to": "A-0001"}])
    sel, _ = retrieval.select("check BRK-C", m.graph, m.cfg)
    assert "A-0002" in sel and sel["A-0002"].rel == "contradicts"
    assert "⚠ ←contradicts A-0002" in m.context_pack("check BRK-C").text


def test_superseded_seed_resolves_to_successor(bracket):
    m = bracket
    m.record_decision("Use C3D10HS for bracket fillets", "C3D10HS everywhere in the fillet", supersedes="D-0001")
    pack = m.context_pack("C3D10M bracket fillets volumetric locking")
    assert "D-0002" in pack.ids and "D-0001" not in pack.ids


def test_proposed_and_inactive_nodes_are_not_injected(bracket):
    m = bracket
    m.record_lesson("Proposed lesson about fillet mesh", "fillet mesh fails", status="proposed",
                    applies_to=["part-bracket-rev-c"])
    pack = m.context_pack("fillet mesh fails")
    assert "L-0002" not in pack.ids


def test_budget_cut_off(bracket):
    m = bracket
    for i in range(30):
        m.record_assumption(f"Fillet assumption number {i} about bracket mesh refinement",
                            "Fillet mesh refinement statement " + "x" * 200, force=True,
                            applies_to=["part-bracket-rev-c"])
    small = m.context_pack("bracket fillet mesh refinement", budget_tokens=250)
    big = m.context_pack("bracket fillet mesh refinement", budget_tokens=5000)
    assert est_tokens(small.text) <= 250
    assert 0 < len(small.ids) < len(big.ids)
    # a child line is never shown without its parent
    shown = set(small.ids)
    sel, _ = retrieval.select("bracket fillet mesh refinement", m.graph, m.cfg)
    assert all(sel[i].parent is None or sel[i].parent in shown for i in shown)


def test_stale_flag_in_pack(bracket):
    (bracket.root / "models" / "bracket_static.inp").write_text("*HEADING\nchanged\n", encoding="utf-8")
    t = bracket.context_pack("bracket fillet C3D10M").text
    assert "⚠ evidence changed since" in t


def test_memory_context_tool_text(bracket):
    from fieldbook_memory import server
    server._MEM = bracket
    try:
        assert server.memory_context("bracket fillet").startswith("<project_memory>")
        assert server.memory_context("cats", 100).startswith("<project_memory>")  # constants only
    finally:
        server._MEM = None
