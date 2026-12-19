import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """An empty project (git root) with global memory disabled."""
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("MEMORY_GLOBAL_DIR", "")
    monkeypatch.setenv("MEMORY_PROJECT_DIR", str(tmp_path))
    # never pick up a local embedding model downloaded on this machine
    monkeypatch.setenv("FIELDBOOK_MODEL_DIR", str(tmp_path / ".no-models"))
    for v in ("MEMORY_LLM_MODEL", "MEMORY_EMBED_MODEL", "MEMORY_AUTO_SYNC_AGENTS"):
        monkeypatch.delenv(v, raising=False)
    return tmp_path


@pytest.fixture
def mem(vault):
    from fieldbook_memory.core import Memory
    return Memory(vault)


PROJECT_TOML = """
[constants]
units = "N, mm, s, tonne, MPa"
solver = "Abaqus 2024"

[injection]
budget_tokens = 1500
"""


@pytest.fixture
def bracket(mem):
    """A small engineering graph around one bracket part."""
    v = mem.root
    (mem.store.mem_dir).mkdir(parents=True, exist_ok=True)
    (mem.store.mem_dir / "project.toml").write_text(PROJECT_TOML, encoding="utf-8")
    (v / "models").mkdir()
    (v / "models" / "bracket_static.inp").write_text("*HEADING\nbracket static\n", encoding="utf-8")
    assert "Created" in mem.entity_upsert("part", "Bracket Rev C", ["BRK-C"])
    assert "Created" in mem.entity_upsert("model_file", "bracket_static.inp")
    assert mem.record_decision("Use C3D10M for bracket fillets",
                               "Use C3D10M elements in the fillet region; avoids volumetric locking with contact.",
                               applies_to=["part-bracket-rev-c"], tags=["mesh"]).startswith("Saved D-0001")
    assert mem.record_verification("Mesh convergence at fillet", conclusion="Converged at 0.5 mm.",
                                   quantities=[{"name": "peak von Mises", "value": 412.3, "unit": "MPa",
                                                "criterion": "<2%", "passed": True}],
                                   applies_to=["part-bracket-rev-c"]).startswith("Saved V-0001")
    assert mem.link("D-0001", "verified_by", "V-0001").startswith("Linked")
    assert mem.record_lesson("Contact chatter at bolt head stalls Step-2",
                             "Step-2 stalls at the bolt head", cause="contact chatter",
                             fix="add contact stabilization, factor 1e-4",
                             signatures=["TOO MANY ATTEMPTS MADE FOR THIS INCREMENT"],
                             applies_to=["model_file-bracket-static-inp"],
                             fixed_by=["D-0001"]).startswith("Saved L-0001")
    assert mem.record_assumption("Fixed support at bolt holes", "Bolt holes are fully fixed.",
                                 validity_range="static loads < 5 kN", basis="preloaded bolts",
                                 applies_to=["part-bracket-rev-c"]).startswith("Saved A-0001")
    assert mem.attach_evidence("D-0001", "models/bracket_static.inp").startswith("Attached")
    return mem
