from fieldbook_memory import graph_rank as gr

# a, b are seeds; x is linked to both, y only to a; z is two hops from b
EDGES = {"a": [("x", 1.0), ("y", 1.0)], "b": [("x", 1.0), ("w", 1.0)], "x": [("a", 1.0), ("b", 1.0)],
         "y": [("a", 1.0)], "w": [("b", 1.0), ("z", 1.0)], "z": [("w", 1.0)]}
nb = lambda n: EDGES.get(n, [])


def test_multi_hit_beats_single_hit():
    r = gr.ppr({"a": 1.0, "b": 1.0}, nb)
    assert r["x"] > r["y"] and r["x"] > r["z"]
    assert max(r.values()) == 1.0


def test_deterministic_and_local():
    r1 = gr.ppr({"a": 1.0}, nb, radius=1)
    assert gr.ppr({"a": 1.0}, nb, radius=1) == r1
    assert "z" not in r1 and "w" not in r1             # outside the radius


def test_empty_and_dead_ends():
    assert gr.ppr({}, nb) == {}
    assert gr.ppr({"q": 1.0}, lambda n: []) == {"q": 1.0}


def test_retrieval_modes(bracket):
    for mode in ("bfs", "ppr", "both"):
        bracket.cfg.retrieval.graph = mode
        pack = bracket.context_pack("why C3D10M for the bracket fillets?")
        assert "D-0001" in pack.ids, mode


def test_config_parses_graph(vault):
    from fieldbook_memory.core import Memory
    (vault / ".agent-memory").mkdir()
    (vault / ".agent-memory" / "project.toml").write_text('[retrieval]\ngraph = "both"\n', encoding="utf-8")
    assert Memory(vault).cfg.retrieval.graph == "both"
    (vault / ".agent-memory" / "project.toml").write_text('[retrieval]\ngraph = "nonsense"\n', encoding="utf-8")
    assert Memory(vault).cfg.retrieval.graph == "bfs"
