"""v0.4 R2: validity intervals, as_of, timelines, revision flags."""
import datetime as dt

from fieldbook_memory import temporal


def _set(m, eid, **kw):
    e = m.store.get(eid)
    for k, v in kw.items():
        setattr(e, k, v)
    m.store.save(e)


def test_supersede_sets_validity_and_as_of_resolves_chain(bracket):
    m = bracket
    _set(m, "D-0001", valid_from="2026-01-10")
    assert m.record_decision("Use C3D10 for bracket fillets", "Plain quadratic tets.", supersedes="D-0001",
                             applies_to=["part-bracket-rev-c"]).startswith("Saved D-0002")
    d1, d2 = m.store.get("D-0001"), m.store.get("D-0002")
    assert d1.status == "superseded" and d1.valid_until == d2.valid_from == temporal.today()
    _set(m, "D-0002", valid_from="2026-06-01")
    _set(m, "D-0001", valid_until="2026-06-01")
    assert m.record_decision("Use C3D10M again for bracket fillets", "Back to C3D10M.", supersedes="D-0002").startswith("Saved D-0003")
    _set(m, "D-0003", valid_from="2026-09-01")
    _set(m, "D-0002", valid_until="2026-09-01")
    g = m.graph
    assert temporal.latest_as_of(g, "D-0001", "2026-03-01") == "D-0001"
    assert temporal.latest_as_of(g, "D-0001", "2026-07-01") == "D-0002"
    assert temporal.latest_as_of(g, "D-0001", "2026-10-01") == "D-0003"
    assert g.latest("D-0001") == "D-0003"
    heads = lambda out: {ln.split("**")[1] for ln in out.splitlines() if ln.startswith("**")}
    assert heads(m.search("bracket fillets", kind="decision", as_of="2026-07-01")) == {"D-0002"}
    assert heads(m.search("bracket fillets", kind="decision", as_of="2026-02-01")) == {"D-0001"}
    assert "D-0003" in heads(m.search("bracket fillets", kind="decision"))


def test_deprecate_sets_valid_until_and_reaccept_clears(bracket):
    m = bracket
    m.set_status("A-0001", "deprecated")
    assert m.store.get("A-0001").valid_until == temporal.today()
    m.set_status("A-0001", "accepted")
    assert m.store.get("A-0001").valid_until == ""


def test_revision_pins_and_flags(mem):
    m = mem
    m.entity_upsert("part", "Hinge", attrs={"revision": "C"})
    (m.store.mem_dir / "project.toml").write_text('[constants]\nsolver = "Abaqus 2024"\n', encoding="utf-8")
    assert m.record_assumption("Hinge pin rigid", "rigid pin", applies_to=["part-hinge"]).startswith("Saved")
    m.record_lesson("Zero pivot at hinge", "zero pivot", fix="tie", signatures=["zero pivot"],
                    applies_to=["part-hinge"])
    a, l = m.store.get("A-0001"), m.store.get("L-0001")
    assert a.applies_to_revision == {"part-hinge": "C"}
    assert l.applies_to_revision == {"part-hinge": "C", "solver": "Abaqus 2024"}
    assert m.stale.flag(a) == ""
    m.entity_upsert("part", "Hinge", attrs={"revision": "D"})       # attrs update, same entity? no: key attr differs
    hinge = m.store.get("part-hinge")
    hinge.attrs["revision"] = "D"
    m.store.save(hinge)
    assert "⚠ revision changed (part-hinge C→D)" in m.stale.flag(m.store.get("A-0001"))
    (m.store.mem_dir / "project.toml").write_text('[constants]\nsolver = "Abaqus 2025"\n', encoding="utf-8")
    rep = m.stale_report()
    assert "A-0001" in rep and "solver Abaqus 2024→Abaqus 2025" in rep
    assert m.store.get("A-0001").status == "accepted"                    # never auto-deprecated
    pack = m.context_pack("hinge pin rigid")
    assert "revision changed" in pack.text


def test_timeline(bracket):
    m = bracket
    m.record_decision("Use C3D10 for bracket fillets", "x", supersedes="D-0001", applies_to=["part-bracket-rev-c"])
    m.reverify("D-0001", "checked")
    t = m.timeline("part-bracket-rev-c")
    assert t.startswith("## Timeline: Bracket Rev C")
    for s in ("D-0001", "D-0002", "superseded by D-0002", "V-0001", "A-0001", "entity created"):
        assert s in t, s
    assert "evidence recorded: models/bracket_static.inp" in t
    assert m.timeline("nope").startswith("No entity")


def test_parse_when():
    now = dt.date(2026, 12, 8)
    assert temporal.parse_when("what did we use on 2026-09-01?", now)["as_of"] == "2026-09-01"
    assert temporal.parse_when("status as of March 2026", now)["as_of"] == "2026-03-01"
    assert temporal.parse_when("what changed last week", now) == {"as_of": "2026-12-01", "history": True,
                                                                  "before_revision": ""}
    r = temporal.parse_when("mesh used before rev C", now)
    assert r["before_revision"] == "C" and r["history"]
    assert not temporal.parse_when("what was the fix for zero pivot", now)["history"]
