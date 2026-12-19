import shutil
from pathlib import Path

from fieldbook_memory.core import Memory

SAMPLE = Path(__file__).resolve().parent / "fixtures" / "sample-project"


def _mem(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_GLOBAL_DIR", "")
    monkeypatch.setenv("FIELDBOOK_EMBED", "none")
    root = tmp_path / "p"
    shutil.copytree(SAMPLE, root)
    (root / ".git").mkdir(exist_ok=True)
    return Memory(root)


def test_build_agent_gets_decisions_for_why_questions(tmp_path, monkeypatch):
    m = _mem(tmp_path, monkeypatch)
    pack = m.context_pack("Why do we use C3D10M for the bracket fillet?", agent="build")
    assert "D-0001" in pack.ids
    assert "is in the pack" in m.why("D-0001", "Why do we use C3D10M for the bracket fillet?", agent="build")


def test_build_agent_profile_still_applies_otherwise(tmp_path, monkeypatch):
    m = _mem(tmp_path, monkeypatch)
    pack = m.context_pack("mesh the bracket fillet with C3D10M", agent="build")
    kinds = {m.graph.nodes[i].kind for i in pack.ids if i in m.graph.nodes}
    assert "decision" not in kinds
