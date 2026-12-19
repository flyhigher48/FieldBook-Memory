"""v0.4 R9: migrate (v1–v3 → schema 4), doctor, rebuild, backup, report."""
import zipfile

import pytest

from fieldbook_memory import migrate, ops
from fieldbook_memory.store import SCHEMA, SchemaError

V1 = """---
id: D-0001
kind: decision
title: Use ruff for lint
status: superseded
tags: [tooling]
created: 2025-02-01T09:00:00+00:00
updated: 2025-06-01T09:00:00+00:00
superseded_by: D-0002
---

# Use ruff for lint

## Decision

ruff, not flake8.
"""

V2 = """---
id: "D-0002"
kind: "decision"
title: "Use ruff format too"
status: "accepted"
tags: ["tooling"]
created: "2025-06-01T09:00:00+00:00"
updated: "2025-06-01T09:00:00+00:00"
supersedes: "D-0001"
---

# Use ruff format too

## Decision

ruff format replaces black.
"""

V3 = """---
id: "L-0001"
kind: "lesson"
title: "Pytest collects the vault folder"
status: "deprecated"
tags: []
created: "2026-03-01T09:00:00+00:00"
updated: "2026-04-01T09:00:00+00:00"
signatures: ["ERROR collecting"]
---

# Pytest collects the vault folder

## Symptom

pytest errors on .agent-memory.

## Evidence

Proposed as PR-20260301-001 (session, session ses_1); accepted 2026-03-01.
"""

NEWER = V2.replace('"D-0002"', '"D-0009"').replace('kind: "decision"', 'kind: "decision"\nschema: 9') \
    .replace("Use ruff format too", "From the future")


@pytest.fixture
def old_vault(mem):
    d = mem.store.mem_dir
    (d / "decisions").mkdir(parents=True)
    (d / "lessons").mkdir(parents=True)
    (d / "decisions" / "D-0001-use-ruff-for-lint.md").write_text(V1, encoding="utf-8")
    (d / "decisions" / "D-0002-use-ruff-format-too.md").write_text(V2, encoding="utf-8")
    (d / "lessons" / "L-0001-pytest-collects-the-vault-folder.md").write_text(V3, encoding="utf-8")
    return mem


def test_migrate_dry_run_then_write(old_vault, tmp_path):
    m = old_vault
    before = {p: p.read_text(encoding="utf-8") for p in m.store.mem_dir.rglob("*.md")}
    dry = migrate.run(m)
    assert "+schema: 4" in dry and '+valid_until: "2025-06-01"' in dry and '+origin: "observer"' in dry
    assert "3 file(s) would change" in dry
    assert {p: p.read_text(encoding="utf-8") for p in before} == before        # dry run wrote nothing
    out = migrate.run(m, write=True, backup_dir=tmp_path / "bk")
    assert "Backed up" in out and "Migrated 3 file(s)" in out
    d1, d2, l1 = (m.store.get(i) for i in ("D-0001", "D-0002", "L-0001"))
    assert all(e.schema == SCHEMA for e in (d1, d2, l1))
    assert d1.valid_until == "2025-06-01" and d1.tags == ["tooling"] and d1.updated.startswith("2025-06-01")
    assert d2.valid_from == "2025-06-01" and d2.origin == "manual"
    assert l1.valid_until == "2026-04-01" and l1.origin == "observer"
    assert m.graph.latest("D-0001") == "D-0002"
    assert migrate.run(m).startswith("All 3 entries are at schema 4")
    assert list((tmp_path / "bk").glob("*.zip"))


def test_newer_schema_is_refused(old_vault):
    m = old_vault
    (m.store.mem_dir / "decisions" / "D-0009-from-the-future.md").write_text(NEWER, encoding="utf-8")
    assert "Refusing 1 file(s) with a schema newer" in migrate.run(m)
    e = m.store.get("D-0009")
    with pytest.raises(SchemaError):
        m.store.save(e)
    text, code = ops.doctor(m)
    assert code == 1 and "newer than schema" in text


def test_doctor_rebuild_backup_report(bracket, tmp_path):
    m = bracket
    text, code = ops.doctor(m)
    assert code == 0 and "context latency" in text and "packs" in text
    (m.store.mem_dir / ".cache").mkdir(exist_ok=True)
    (m.store.mem_dir / ".cache" / "embeddings.json").write_text("{}", encoding="utf-8")
    m.usage.injected("s", ["D-0001"], "", "q")
    m.usage.flush(force=True)
    assert "dropped embeddings.json" in ops.rebuild(m)
    msg = ops.backup(m, tmp_path)
    z = zipfile.ZipFile(next(tmp_path.glob("*.zip")))
    names = z.namelist()
    assert any(n.startswith(".agent-memory/decisions/D-0001") for n in names)
    assert not any("/.cache/" in n or "/.inbox/" in n for n in names) and "Backed up" in msg
    r = ops.report(m)
    assert "## Entries" in r and "## Confidence" in r and "| decision | 1 |" in r


def test_context_latency_at_scale(mem):
    """Plan target: 5k entries, context < 200 ms warm (generous bound for slow CI)."""
    import time
    from fieldbook_memory.store import Entry, now
    d = mem.store.mem_dir / "assumptions"
    d.mkdir(parents=True)
    words = "bracket fillet mesh contact bolt preload weld shell solid beam plate shaft gear rib".split()
    ts = now()
    for i in range(5000):
        w = [words[(i * k) % len(words)] for k in (1, 3, 7)]
        e = Entry(id=f"A-{i + 1:04d}", kind="assumption", title=f"{' '.join(w)} assumption {i}", created=ts,
                  updated=ts, body=f"## Statement\n\n{' '.join(w)} value {i} applies.", schema=SCHEMA,
                  path=d / f"A-{i + 1:04d}.md")
        e.path.write_text(e.to_markdown(), encoding="utf-8")
    mem.context_pack("bracket fillet mesh")                 # cold: parse + index
    t0 = time.perf_counter()
    for q in ("bracket fillet mesh", "bolt preload weld", "gear shaft contact"):
        mem.context_pack(q)
    ms = (time.perf_counter() - t0) * 1000 / 3
    assert ms < 600, f"{ms:.0f} ms"
