import json

from fieldbook_memory import importer

CLAUDE_MD = """---
title: x
---
# Project rules

- Always run `pytest -q` before committing.
- Never edit files under generated/; they are rebuilt by make.
  This includes the protobuf stubs.
- See [docs](docs/x.md)

## Background

We chose PostgreSQL instead of MySQL because of JSONB support.

The nightly build fails with OOM when the cache is warm; workaround: clear it first.

```bash
rm -rf build/   # not an item
```

- token = abcd1234efgh in the staging config
"""


def test_split_markdown_items():
    items = importer.split_markdown(CLAUDE_MD)
    texts = [t for _, t, _ in items]
    assert texts[0].startswith("Always run pytest -q")
    assert any("protobuf stubs" in t for t in texts)            # continuation joined
    assert not any("rm -rf" in t for t in texts)                # code skipped
    assert not any(t.startswith("See [docs]") for t in texts)   # link-only skipped
    heading = next(h for _, t, h in items if t.startswith("We chose"))
    assert heading == "Background"
    line = next(n for n, t, _ in items if t.startswith("Always run"))
    assert line == 6


def test_classify():
    kinds = ("decision", "practice", "lesson")
    assert importer.classify("Always run pytest before committing", kinds) == "practice"
    assert importer.classify("We chose PostgreSQL instead of MySQL", kinds) == "decision"
    assert importer.classify("The nightly build fails with OOM; workaround: clear it", kinds) == "lesson"
    assert importer.classify("Never ignore errors from the linter", kinds) == "practice"


def test_agents_md_skips_own_block(mem):
    (mem.root / "AGENTS.md").write_text(
        "# Agents\n\n- Use uv for every Python install.\n\n<!-- agent-memory:begin hash=abc -->\n"
        "- D-0001 Use C3D10M for the fillets of the bracket\n<!-- agent-memory:end -->\n", encoding="utf-8")
    items = importer.collect(mem, "agents-md")
    assert [i.text for i in items] == ["Use uv for every Python install."]


def test_preview_apply_rerun_and_change(mem):
    f = mem.root / "CLAUDE.md"
    f.write_text(CLAUDE_MD, encoding="utf-8")
    out = importer.run(mem, "claude-md")
    assert "preview" in out and not mem.proposals.list("open")
    out = importer.run(mem, "claude-md", apply=True)
    props = mem.proposals.list("open")
    assert "Created" in out and len(props) == 5
    kinds = {p.title[:12]: p.kind for p in props}
    assert kinds["Always run p"] == "practice" and kinds["We chose Pos"] == "decision"
    secret = next(p for p in props if p.title.startswith("token"))
    assert "abcd1234efgh" not in secret.path.read_text(encoding="utf-8")
    assert all(p.source.get("type") == "import" for p in props)
    reg = json.loads((mem.store.mem_dir / "imports.json").read_text(encoding="utf-8"))
    assert len(reg["claude-md"]) == 5
    again = importer.run(mem, "claude-md", apply=True)
    assert "0 new" in again and len(mem.proposals.list("open")) == 5
    f.write_text(CLAUDE_MD.replace("Always run `pytest -q`", "Always run `pytest -x`"), encoding="utf-8")
    changed = importer.run(mem, "claude-md")
    assert "Changed or removed since the last import (1)" in changed
    assert "same as open proposal" in changed                  # the edited line matches its open proposal


def test_existing_entry_is_not_proposed_again(mem):
    mem.add_practice("Always run pytest -q before committing", "Always run pytest -q before committing.",
                     force=True)
    (mem.root / "CLAUDE.md").write_text("- Always run pytest -q before committing.\n", encoding="utf-8")
    out = importer.run(mem, "claude-md")
    assert "already in memory as P-0001" in out and "0 new" in out


def test_claude_memory_topics(mem, tmp_path):
    d = tmp_path / "memory"
    d.mkdir()
    (d / "MEMORY.md").write_text("- [Deploys](deploys.md) — how we deploy\n- [Me](me.md) — who\n"
                                 "- [Outside](../evil.md) — x\n", encoding="utf-8")
    (d / "deploys.md").write_text("---\nname: deploys\ndescription: Staging deploys use blue-green\n"
                                  "metadata:\n  type: project\n---\n\nStaging deploys use blue-green switching.\n\n"
                                  "**Why:** zero downtime for the demo environment.\n", encoding="utf-8")
    (d / "me.md").write_text("---\nname: me\ndescription: The user is a data scientist\nmetadata:\n  type: user\n"
                             "---\n\nThe user is a data scientist who prefers short answers.\n", encoding="utf-8")
    (tmp_path / "evil.md").write_text("---\nname: x\n---\noutside the memory dir entirely\n", encoding="utf-8")
    items = importer.collect(mem, "claude-memory", d)
    assert len(items) == 2                                   # ../evil.md is outside the folder
    dep = next(i for i in items if i.heading == "deploys")
    assert dep.kind == "decision" and dep.title == "Staging deploys use blue-green"
    assert dep.rationale.startswith("zero downtime")
    me = next(i for i in items if i.heading == "me")
    assert me.status == "skipped"
    out = importer.run(mem, "claude-memory", apply=True, src=d)
    assert "Created 1 proposal" in out


def test_claude_memory_dir_encoding(tmp_path):
    p = importer.claude_memory_dir(tmp_path / "My_Project")
    assert p.parts[-1] == "memory" and "-My-Project" in p.parts[-2]
