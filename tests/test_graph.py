import os
import time

from fieldbook_memory.graph import Graph


def test_edges_from_links_wikilinks_and_supersedes(bracket):
    m = bracket
    m.record_decision("Use C3D10M with hourglass control", "x", supersedes="D-0001", force=True)
    e = m.store.get("A-0001")
    e.body += "\n\nSee also [[V-0001-mesh-convergence-at-fillet|the convergence study]]."
    m.store.save(e)
    g = m.graph
    rels = {(x.src, x.rel, x.dst, x.origin) for xs in g.out.values() for x in xs}
    assert ("D-0001", "verified_by", "V-0001", "links") in rels
    assert ("D-0002", "supersedes", "D-0001", "supersedes") in rels
    assert ("A-0001", "related", "V-0001", "wikilink") in rels
    assert g.latest("D-0001") == "D-0002"


def test_resolve_by_leading_id_and_stem(bracket):
    g = bracket.graph
    assert g.resolve("D-0001") == "D-0001"
    assert g.resolve("d-0001-old-title-that-was-renamed") == "D-0001"
    assert g.resolve("[[V-0001-mesh-convergence-at-fillet|V-0001]]") == "V-0001"
    assert g.resolve("part-bracket-rev-c") == "part-bracket-rev-c"
    assert g.resolve("part-unknown") is None


def test_neighbors(bracket):
    g = bracket.graph
    verified = g.neighbors("D-0001", rels=["verified_by"])
    assert [n["id"] for n in verified] == ["V-0001"]
    on_part = {n["id"] for n in g.neighbors("part-bracket-rev-c") if n["direction"] == "in"}
    assert on_part == {"D-0001", "V-0001", "A-0001"}
    deep = {n["id"]: n["depth"] for n in g.neighbors("part-bracket-rev-c", depth=2)}
    assert deep["L-0001"] == 2


def test_lint_clean_on_good_graph(bracket):
    assert bracket.lint() == []


def test_lint_finds_problems(bracket):
    m = bracket
    e = m.store.get("A-0001")
    e.links.append({"rel": "applies_to", "to": "part-missing"})
    e.links.append({"rel": "explains", "to": "V-0001"})
    m.store.save(e)
    v = m.store.get("V-0001")
    v.quantities.append({"name": "displacement", "value": 0.3})
    m.store.save(v)
    m.entity_upsert("load_case", "Drop test 1 m")
    m.set_status("L-0001", "deprecated")
    m.record_decision("Mesh bracket with 0.5 mm seeds", "x", links=[{"rel": "depends_on", "to": "L-0001"}])
    # supersedes cycle written by hand
    for a, b in (("D-0003", "D-0004"), ("D-0004", "D-0003")):
        p = m.store.mem_dir / "decisions" / f"{a}-cyc.md"
        p.write_text(f'---\nid: "{a}"\nkind: "decision"\ntitle: "{a}"\nsupersedes: "{b}"\n---\n\n# {a}\n', encoding="utf-8")
    issues = "\n".join(m.lint())
    assert "dangling link applies_to → 'part-missing'" in issues
    assert "unknown relation 'explains'" in issues
    assert "quantity 'displacement' has no unit" in issues
    assert "orphan entity" in issues and "load_case-drop-test-1-m" in issues
    assert "D-0002: accepted entry links depends_on → deprecated L-0001" in issues
    assert "supersedes cycle" in issues


def test_cli_lint_fail(bracket, capsys):
    from fieldbook_memory.__main__ import main
    assert main(["--root", str(bracket.root), "lint", "--fail"]) == 0
    e = bracket.store.get("A-0001")
    e.links.append({"rel": "applies_to", "to": "part-missing"})
    bracket.store.save(e)
    assert main(["--root", str(bracket.root), "lint", "--fail"]) == 1


def test_graph_cache_picks_up_hand_edits(bracket):
    m = bracket
    g1 = m.graph
    assert m.graph is g1                      # cached while nothing changed
    p = m.store.get("V-0001").path
    text = p.read_text(encoding="utf-8").replace("Mesh convergence at fillet", "Mesh study at fillet", 1)
    time.sleep(0.01)
    p.write_text(text, encoding="utf-8")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    g2 = m.graph
    assert g2 is not g1 and g2.nodes["V-0001"].title == "Mesh study at fillet"


def test_build_speed():
    from fieldbook_memory.store import Entry
    es = [Entry(id=f"D-{i:04d}", kind="decision", title=f"t{i}",
                links=[{"rel": "related", "to": f"D-{(i * 7) % 3000:04d}"}]) for i in range(3000)]
    t0 = time.perf_counter()
    Graph.build(es)
    assert time.perf_counter() - t0 < 1.0


def test_sample_vault_lints_clean(monkeypatch):
    from conftest import ROOT
    from fieldbook_memory.__main__ import main
    monkeypatch.setenv("MEMORY_GLOBAL_DIR", "")
    monkeypatch.delenv("MEMORY_PROJECT_DIR", raising=False)
    assert main(["--root", str(ROOT / "tests" / "fixtures" / "sample-project"), "lint", "--fail", "--strict"]) == 0


def test_throttled_cache_sees_own_writes_at_once(bracket):
    m = bracket
    m.graphs.ttl = 60.0
    g1 = m.graph
    assert m.graph is g1
    m.record_assumption("Symmetric about the YZ plane", "Half model about YZ", force=True)
    assert "A-0002" in m.graph.nodes
