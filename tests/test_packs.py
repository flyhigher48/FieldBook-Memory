"""v0.4 R1: domain packs."""
import json
import os
import subprocess
import sys

import pytest

from conftest import ROOT

from fieldbook_memory import packs
from fieldbook_memory.packs import PackError


def _pack(tmp_path, name, body):
    d = tmp_path / "packs" / name
    d.mkdir(parents=True)
    (d / "pack.toml").write_text(body, encoding="utf-8")
    return tmp_path / "packs"


def test_builtin_packs_load_and_merge():
    ps = packs.load(["engineering", "software"])
    assert ps.names == ("base", "engineering", "software")
    assert "assumption" in ps.kinds and "repo" in ps.entity_types and "part" in ps.entity_types
    assert ps.canonical_type("component") == "part" and ps.canonical_type("library") == "dependency"
    assert "hpc_job" not in ps.allowed_types()                      # ephemeral
    assert "abaqus" in ps.tool_pattern and "pytest" in ps.tool_pattern
    assert ps.preset("assumptions")["title"] == "Modeling assumptions"
    assert ps.profile("plan")["budget"] == 1600                     # later pack wins
    assert ps.profile("subagent-x")["name"] == "*"


def test_unknown_kinds_and_conflicts_fail_clearly(tmp_path):
    d = _pack(tmp_path, "bad", '[agent_profiles]\nplan = { kinds = ["widget"] }\n')
    with pytest.raises(PackError, match="unknown kind"):
        packs.load(["bad"], [d])
    d = _pack(tmp_path, "clash", '[entity_types]\npart = { key_attrs = ["serial"] }\n')
    with pytest.raises(PackError, match="both define entity type 'part' differently"):
        packs.load(["engineering", "clash"], [d])
    d = _pack(tmp_path, "pref", '[kinds]\nrisk = { prefix = "D", sections = ["Risk"] }\n')
    with pytest.raises(PackError, match="prefix 'D'"):
        packs.load(["pref"], [d])
    with pytest.raises(PackError, match="unknown pack 'nope'"):
        packs.load(["nope"])


def test_new_kind_from_local_pack(vault):
    from fieldbook_memory.core import Memory
    md = vault / ".agent-memory"
    _pack(md, "risk", '[kinds]\nrisk = { prefix = "R", sections = ["Risk", "Mitigation"] }\n'
                      '[export_presets]\n"Risk register" = { alias = "risks", kinds = ["risk"] }\n')
    (md / "project.toml").write_text('packs = ["risk"]\n', encoding="utf-8")
    m = Memory(vault)
    assert m.cfg.error == "" and "risk" in m.packs.kinds
    assert m._record("risk", "Supplier delay", [("Risk", "Castings late"), ("Mitigation", "second source")]) \
        .startswith("Saved R-0001")
    assert "R-0001" in m.export(preset="risks")
    assert m.record_assumption("x", "y").startswith("Not saved: kind 'assumption' is not enabled")


def test_project_toml_pack_error_falls_back_to_base(vault):
    from fieldbook_memory.core import Memory
    (vault / ".agent-memory").mkdir()
    (vault / ".agent-memory" / "project.toml").write_text('packs = ["nope"]\n', encoding="utf-8")
    m = Memory(vault)
    assert "unknown pack" in m.cfg.error and m.packs.names == ("base",)
    assert any(x.startswith("ERROR") and "unknown pack" in x for x in m.lint())


def test_entity_types_aliases_key_attrs_ephemeral(mem):
    assert mem.entity_upsert("part", "Bracket", attrs={"revision": "C"}).startswith("Created")
    # same name, different revision: a different entity
    assert mem.entity_upsert("part", "Bracket", attrs={"revision": "D"}).startswith("Created")
    assert mem.entity_upsert("component", "Bracket", attrs={"revision": "D"}).startswith("Existing entity part-bracket-2")
    assert "ephemeral" in mem.entity_upsert("hpc_job", "job 4711")


def test_slurm_and_software_signatures():
    from fieldbook_memory.packs.engineering import slurm
    from fieldbook_memory.packs.software import signatures as sw
    s = slurm.extract("slurmstepd: error: *** JOB 4711 ON node12 CANCELLED AT 2026-12-01T10:00:00 DUE TO TIME LIMIT ***\n"
                      "slurmstepd: error: Detected 1 oom-kill event(s) in StepId=4712.batch")
    assert len(s) == 2 and all("4711" not in m["signature"] for m in s)
    tb = 'Traceback (most recent call last):\n  File "a.py", line 3, in <module>\n    f()\nKeyError: \'bracket_id\'\n'
    assert sw.python_traceback(tb)[0]["signature"] == "keyerror"
    pt = "FAILED tests/test_x.py::test_mesh - AssertionError: assert 3 == 4\nE       ValueError: bad seed 0.5\n"
    assert {m["signature"] for m in sw.pytest_failures(pt)} == {"assertionerror assert", "valueerror bad seed"}
    ci = "$ pytest -q\nERROR: Job failed: exit code 1\n"
    assert sw.gitlab_ci(ci)[0]["signature"] == "job failed exit code"


SOFTWARE_PROJECT = r'''
import json, sys
from pathlib import Path
from fieldbook_memory.core import Memory
root = Path(sys.argv[1])
(root / ".agent-memory").mkdir()
(root / ".agent-memory" / "project.toml").write_text('packs = ["software"]\n', encoding="utf-8")
m = Memory(root)
out = {}
out["types"] = list(m.cfg.entity_types)
out["upsert"] = m.entity_upsert("service", "billing-api", attrs={"version": "2"})
out["lesson"] = m.record_lesson("KeyError on missing bracket id", "Import crashes",
    fix="guard with .get", log_text='Traceback (most recent call last):\n  File "x.py", line 1\nKeyError: \'bracket_id\'\n')
out["match"] = m.match_error_text('Traceback (most recent call last):\n  File "y.py", line 9\nKeyError: \'bracket_id\'\n')
out["assumption"] = m.record_assumption("x", "y")
out["export"] = m.export(preset="lessons")
out["pack"] = m.context_pack("billing-api KeyError").ids
out["eng_loaded"] = [k for k in sys.modules if k.startswith("fieldbook_memory.packs.engineering")]
out["lint"] = m.lint()
print(json.dumps(out))
'''


def test_software_project_without_engineering_code(tmp_path):
    (tmp_path / ".git").mkdir()
    env = dict(os.environ, PYTHONPATH=str(ROOT), MEMORY_GLOBAL_DIR="")
    env.pop("MEMORY_PROJECT_DIR", None)
    r = subprocess.run([sys.executable, "-c", SOFTWARE_PROJECT, str(tmp_path)], cwd=tmp_path, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert "service" in out["types"] and "part" not in out["types"]
    assert out["upsert"].startswith("Created entity service-billing-api")
    assert out["lesson"].startswith("Saved L-0001") and "no error signatures" not in out["lesson"]
    assert "L-0001" in out["match"] and "signature" in out["match"]
    assert out["assumption"].startswith("Not saved")
    assert "L-0001" in out["export"]
    assert out["eng_loaded"] == []
    assert not any(x.startswith("ERROR") for x in out["lint"])
