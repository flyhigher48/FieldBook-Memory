from fieldbook_memory import evidence
from fieldbook_memory.config import ProjectConfig


def test_attach_and_staleness(bracket):
    m = bracket
    ev = m.store.get("D-0001").evidence[0]
    assert ev["path"] == "models/bracket_static.inp" and ev["mode"] == "full" and len(ev["sha256"]) == 64
    assert m.stale_entries() == []
    (m.root / "models" / "bracket_static.inp").write_text("*HEADING\nedited\n", encoding="utf-8")
    rows = m.stale_entries()
    assert [e.id for e, _ in rows] == ["D-0001"]
    assert "⚠ evidence changed" in m.get("D-0001")
    assert "D-0001" in m.check_report()["stale"]
    # staleness is computed, never written
    assert "changed" not in m.store.get("D-0001").path.read_text(encoding="utf-8").split("---")[1]
    r = m.reverify("D-0001", "re-ran convergence")
    assert r.startswith("Re-hashed")
    assert m.stale_entries() == []
    assert "verified_on" in m.store.get("D-0001").section("Verification log")


def test_missing_evidence(bracket):
    (bracket.root / "models" / "bracket_static.inp").unlink()
    assert "⚠ evidence missing" in bracket.get("D-0001")


def test_partial_hash_and_skip_ext(tmp_path):
    cfg = ProjectConfig(hash_max_mb=1 / 1024)       # 1 KiB
    big = tmp_path / "big.inp"
    big.write_bytes(b"a" * 5000)
    assert evidence.fingerprint(big, cfg)["mode"] == "partial"
    odb = tmp_path / "res.odb"
    odb.write_bytes(b"x" * 10)
    fp = evidence.fingerprint(odb, cfg)
    assert fp == {"size": 10, "mode": "path"}
    # path-only evidence goes stale on size change
    sc = evidence.StaleChecker(tmp_path, cfg)
    assert sc.item_state({"path": "res.odb", "size": 10}) == "ok"
    odb.write_bytes(b"x" * 11)
    assert sc.item_state({"path": "res.odb", "size": 10}) == "changed"


def test_attach_missing_file(bracket):
    assert "not found" in bracket.attach_evidence("D-0001", "models/nope.inp")


def test_agents_md_goes_stale_when_evidence_changes(bracket):
    m = bracket
    m.agents_update("block", write=True)
    assert m.check_report()["agents_md"]["recommendation"] == "ok"
    (m.root / "models" / "bracket_static.inp").write_text("changed", encoding="utf-8")
    m2 = type(m)(m.root)   # fresh process view
    assert m2.check_report()["agents_md"]["recommendation"] == "sync"
