import csv
import io
import json


def test_export_presets_and_formats(bracket):
    m = bracket
    md = m.export(preset="assumptions")
    assert md.startswith("### Modeling assumptions")
    assert "| A-0001 | Fixed support at bolt holes | Bolt holes are fully fixed. | preloaded bolts | part-bracket-rev-c |" in md
    rows = list(csv.DictReader(io.StringIO(m.export(["verification"], "csv"))))
    assert rows[0]["id"] == "V-0001" and "412.3 MPa" in rows[0]["basis"] and "pass" in rows[0]["basis"]
    js = json.loads(m.export(["decision"], "json"))
    assert js[0]["verified_by"] == "V-0001" and js[0]["evidence"] == "current"


def test_export_respects_exportable_and_entity_filter(bracket):
    m = bracket
    m.entity_upsert("part", "Hinge plate")
    m.record_assumption("Confidential customer load spectrum", "Spectrum from customer",
                        exportable=False, applies_to=["part-bracket-rev-c"])
    m.record_assumption("Hinge plate is rigid", "rigid", applies_to=["part-hinge-plate"])
    out = m.export(["assumption"], "json")
    ids = [r["id"] for r in json.loads(out)]
    assert "A-0002" not in ids and {"A-0001", "A-0003"} <= set(ids)
    only = [r["id"] for r in json.loads(m.export(["assumption"], "json", entity="part-hinge-plate"))]
    assert only == ["A-0003"]
    assert "Confidential" not in (m.root / "AGENTS.md").read_text(encoding="utf-8") \
        if (m.root / "AGENTS.md").exists() else True
    m.agents_update("block", write=True)
    assert "Confidential" not in (m.root / "AGENTS.md").read_text(encoding="utf-8")


def test_cli_export(bracket, capsys):
    from fieldbook_memory.__main__ import main
    assert main(["--root", str(bracket.root), "export", "--kinds", "assumption,verification", "--fmt", "md"]) == 0
    out = capsys.readouterr().out
    assert "A-0001" in out and "V-0001" in out


def test_agents_block_sections(bracket):
    m = bracket
    m.agents_update("block", write=True)
    t = (m.root / "AGENTS.md").read_text(encoding="utf-8")
    assert "**Project constants:** units N, mm, s, tonne, MPa | solver Abaqus 2024" in t
    assert "## Modelling assumptions" in t and "A-0001 · Fixed support at bolt holes" in t
    assert "## Lessons (solver / CAD)" in t and "fix — add contact stabilization" in t
    assert "Memory is injected automatically" in t or "injected automatically" in t
    # links are part of the hash
    assert m.check_report()["agents_md"]["recommendation"] == "ok"
    m.link("A-0001", "depends_on", "D-0001")
    assert m.check_report()["agents_md"]["recommendation"] == "sync"


def test_version_watch(bracket):
    m = bracket
    assert m.version_watch() == []
    toml = m.store.mem_dir / "project.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace("Abaqus 2024", "Abaqus 2025"), encoding="utf-8")
    m2 = type(m)(m.root)
    out = "\n".join(m2.version_watch())
    assert "Solver changed from 'Abaqus 2024' to 'Abaqus 2025'" in out
    assert "L-0001" in out and "abaqus-2024" in out


def test_review_list_and_link_review(bracket):
    m = bracket
    m.entity_upsert("part", "Bracket revision C housing")   # dedupe → existing
    m.store.create_entity("part", "Bracket C")              # a real duplicate written by hand
    m.record_lesson("Pinned hinge diverges", "diverges", status="proposed", applies_to=["part-bracket-rev-c"])
    r = m.review_list()
    assert "L-0002" in r and "L-0002 applies_to part-bracket-rev-c" in r
    assert ("part-bracket-rev-c (Bracket Rev C) ≈ part-bracket-c" in r
            or "part-bracket-c (Bracket C) ≈ part-bracket-rev-c (Bracket Rev C)" in r)
    assert m.set_status("L-0002", "accepted").endswith("Accepted its links: applies_to part-bracket-rev-c.")
    assert "status" not in m.store.get("L-0002").links[0]
    m.link("A-0001", "related", "L-0002")
    m.set_status("L-0002", "proposed")
    m.link("V-0001", "related", "L-0002")
    assert "proposed" in m.store.get("V-0001").path.read_text(encoding="utf-8")
    assert m.link_status("V-0001", "related", "L-0002", "reject").startswith("rejected")
    assert m.store.get("V-0001").links == [{"rel": "applies_to", "to": "part-bracket-rev-c"}]
