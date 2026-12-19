from fieldbook_memory import retrieval


def test_explain_rows_cover_the_pack(bracket):
    pack = bracket.context_pack("why C3D10M for the bracket fillets?")
    rows = retrieval.explain(pack)
    assert [r["id"] for r in rows] == pack.ids
    d = next(r for r in rows if r["id"] == "D-0001")
    assert d["path"].startswith("direct (") and d["depth"] == 0
    linked = [r for r in rows if r["depth"] > 0]
    assert linked and all("—" in r["path"] for r in linked)        # an edge is shown
    text = retrieval.explain_text(pack)
    assert text.startswith("Why these entries:") and "D-0001" in text


def test_chain_shows_link_direction():
    sel = {"part-x": retrieval.Scored("part-x", 1.0, why="entity named in query"),
           "D-0002": retrieval.Scored("D-0002", 0.5, 1, "part-x", "applies_to", "in"),
           "V-0003": retrieval.Scored("V-0003", 0.3, 2, "D-0002", "verified_by", "out")}
    assert retrieval.chain(sel, "V-0003") == (
        "part-x (entity named in query) ←applies_to— D-0002 —verified_by→ V-0003")


def test_why_in_pack_and_unknown(bracket):
    assert bracket.why("D-0001", "why C3D10M for the bracket fillets?").startswith("D-0001 is in the pack")
    assert "no such entry" in bracket.why("D-9999", "anything")


def test_why_superseded(bracket):
    r = bracket.record_decision("Use C3D10 for bracket fillets", "Use plain C3D10 tets in the fillets.",
                                supersedes="D-0001", applies_to=["part-bracket-rev-c"], force=True)
    new = r.split()[1]
    msg = bracket.why("D-0001", "which element for the bracket fillets?")
    assert "superseded" in msg and new in msg


def test_why_nothing_selected(bracket):
    msg = bracket.why("D-0001", "write a haiku about spring")
    assert "nothing was selected" in msg


def test_why_profile_filter(bracket):
    msg = retrieval.why("L-0001", retrieval.Pack("", []), bracket.graph, bracket.cfg,
                        {"name": "plan", "kinds": ["decision"]})
    assert "agent profile" in msg and "lesson" in msg


def test_factors_recorded(bracket):
    pack = bracket.context_pack("why C3D10M for the bracket fillets?")
    sc = pack.selected["D-0001"]
    assert "confidence" in sc.factors and "recency" in sc.factors
    prod = 1.0
    for v in sc.factors.values():
        prod *= v
    assert abs(sc.rank - sc.score * prod) < 1e-9 or bracket.cfg.reranker != "none"


def test_mcp_context_explain(bracket, monkeypatch):
    from fieldbook_memory import server
    monkeypatch.setattr(server, "_m", lambda: bracket)
    out = server.memory_context("why C3D10M for the bracket fillets?", explain=True)
    assert "<project_memory>" in out and "Why these entries:" in out
    assert "is in the pack" in server.memory_why("D-0001", "why C3D10M for the bracket fillets?")
