import json

import pytest

from fieldbook_memory.store import KINDS, Entry, parse, parse_front

V01 = """---
id: "D-0003"
kind: "decision"
title: "Use SQLite for the job queue"
status: "accepted"
tags: ["storage"]
created: "2026-01-02T10:00:00+01:00"
updated: "2026-01-02T10:00:00+01:00"
---

# Use SQLite for the job queue

## Decision

SQLite with WAL. See [[P-0001]] and [[part-bracket-rev-c|the bracket]].
"""


@pytest.mark.parametrize("kind", [k for k in KINDS if k != "entity"])
def test_round_trip_per_kind(mem, kind):
    spec = KINDS[kind]
    body = "\n\n".join(f"## {s}\n\ntext for {s}" for s in spec.sections)
    e = mem.store.create(kind, f"A {kind} entry", body, ["T1"], "proposed",
                         signatures=["sig one"] if kind == "lesson" else [],
                         quantities=[{"name": "q", "value": 1.5, "unit": "mm"}] if kind == "verification" else [],
                         exportable=kind != "assumption")
    assert e.id == f"{spec.prefix}-0001"
    assert e.path.parent.name == spec.folder
    back = parse(e.path)
    assert (back.id, back.kind, back.title, back.status, back.tags) == (e.id, kind, e.title, "proposed", ["t1"])
    assert back.section(spec.sections[0]) == f"text for {spec.sections[0]}"
    assert back.exportable == (kind != "assumption")
    if kind == "lesson":
        assert back.signatures == ["sig one"]
    if kind == "verification":
        assert back.quantities[0]["unit"] == "mm"


def test_v01_file_loads_unchanged(mem):
    d = mem.store.mem_dir / "decisions"
    d.mkdir(parents=True)
    p = d / "D-0003-use-sqlite-for-the-job-queue.md"
    p.write_text(V01, encoding="utf-8")
    e = mem.store.get("D-0003")
    assert e.kind == "decision" and e.links == [] and e.evidence == [] and e.exportable
    assert e.summary().startswith("SQLite with WAL")
    assert e.body_wikilinks() == [("P-0001", ""), ("part-bracket-rev-c", "the bracket")]
    # Re-saving a v0.1 entry adds no empty v0.2 keys
    mem.store.save(e)
    text = p.read_text(encoding="utf-8")
    for key in ("links:", "evidence:", "signatures:", "quantities:", "exportable:", "aliases:"):
        assert key not in text


def test_kind_inferred_from_folder_without_kind_key(mem):
    d = mem.store.mem_dir / "lessons"
    d.mkdir(parents=True)
    (d / "L-0009-x.md").write_text('---\ntitle: "X"\n---\n\n# X\n\n## Symptom\n\nboom\n', encoding="utf-8")
    e = mem.store.get("L-0009")
    assert e.kind == "lesson" and e.id == "L-0009"


def test_obsidian_yaml_properties_are_read():
    meta = parse_front("""id: L-0007
kind: lesson
title: Contact chatter
tags:
  - contact
  - convergence
links:
  - rel: applies_to
    to: model_file-bracket-static-inp
  - rel: fixed_by
    to: D-0012
    note: stabilization
exportable: false""")
    assert meta["id"] == "L-0007"
    assert meta["tags"] == ["contact", "convergence"]
    assert meta["links"][1] == {"rel": "fixed_by", "to": "D-0012", "note": "stabilization"}
    assert meta["exportable"] is False


def test_links_section_uses_resolvable_wikilinks(bracket):
    text = bracket.store.get("D-0001").path.read_text(encoding="utf-8")
    assert "## Links" in text
    assert "- verified_by [[V-0001-mesh-convergence-at-fillet|V-0001]]" in text
    assert "- applies_to [[part-bracket-rev-c]]" in text
    # the generated section is not re-read as extra `related` wikilinks
    assert bracket.store.get("D-0001").body_wikilinks() == []
    # front-matter values are JSON (valid YAML)
    line = next(l for l in text.splitlines() if l.startswith("links:"))
    assert json.loads(line.split(":", 1)[1])[0] == {"rel": "applies_to", "to": "part-bracket-rev-c"}


def test_entity_upsert_dedupes(mem):
    assert "Created entity part-bracket-rev-c" in mem.entity_upsert("part", "Bracket Rev C", ["BRK-C"])
    assert "Existing entity part-bracket-rev-c" in mem.entity_upsert("part", "bracket rev c")
    assert "Existing entity part-bracket-rev-c" in mem.entity_upsert("part", "Bracket Rev-C housing")  # Jaccard 0.75
    r = mem.entity_upsert("part", "BRK-C assy", attrs={"material": "7075-T6"})  # alias substring
    assert "Existing entity part-bracket-rev-c" in r and "attr material" in r
    assert "Created" in mem.entity_upsert("part", "Hinge plate")
    assert "not allowed" in mem.entity_upsert("widget", "x")
    e = mem.store.get("part-bracket-rev-c")
    assert e.attrs == {"material": "7075-T6"} and "BRK-C assy" in e.aliases
    assert e.path.parent.name == "part" and e.path.parent.parent.name == "entities"


def test_entity_merge(mem):
    mem.entity_upsert("material", "Al 7075-T6")
    mem.entity_upsert("material", "AA7075 T6 plate", )
    mem.record_assumption("Linear elastic aluminium", "E = 71.7 GPa",
                          applies_to=["material-aa7075-t6-plate"])
    r = mem.entity_merge("material-al-7075-t6", "material-aa7075-t6-plate")
    assert r.startswith("Merged")
    assert mem.store.get("A-0001").links[0]["to"] == "material-al-7075-t6"
    assert mem.store.get("material-aa7075-t6-plate").status == "deprecated"
    assert "AA7075 T6 plate" in mem.store.get("material-al-7075-t6").aliases


def test_supersedes_updates_old_entry(mem):
    mem.record_decision("Use C3D10 for fillets", "C3D10")
    r = mem.record_decision("Use C3D10M for fillets", "C3D10M", supersedes="D-0001")
    assert r.startswith("Saved D-0002")
    old = mem.store.get("D-0001")
    assert old.status == "superseded" and old.superseded_by == "D-0002"


def test_duplicate_guard(mem):
    mem.record_assumption("Fixed support at bolt holes", "fixed")
    assert mem.record_assumption("Fixed support at the bolt holes", "x").startswith("Not saved")


def test_unknown_link_target_is_refused(mem):
    r = mem.record_decision("Something", "x", applies_to=["part-nope"])
    assert r.startswith("Not saved") and "part-nope" in r


def test_text_after_generated_links_survives_save(bracket):
    """Notes added below the Links section (e.g. in Obsidian) must not be lost."""
    e = bracket.store.get("A-0001")
    p = e.path
    p.write_text(p.read_text(encoding="utf-8") + "\nAdded in Obsidian: see [[V-0001]].\n", encoding="utf-8")
    e = bracket.store.get("A-0001")
    assert ("V-0001", "") in e.body_wikilinks()
    bracket.store.save(e)
    bracket.store.save(bracket.store.get("A-0001"))
    text = p.read_text(encoding="utf-8")
    assert text.count("Added in Obsidian") == 1 and text.count("## Links") == 1


def test_handwritten_links_section_is_kept(mem):
    d = mem.store.mem_dir / "decisions"
    d.mkdir(parents=True)
    p = d / "D-0001-x.md"
    p.write_text('---\nid: "D-0001"\ntitle: "X"\n---\n\n# X\n\n## Links\n\n- [[P-0001]] my own note\n', encoding="utf-8")
    e = mem.store.get("D-0001")
    mem.store.save(e)
    assert "- [[P-0001]] my own note" in p.read_text(encoding="utf-8")
