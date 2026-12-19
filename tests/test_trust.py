"""v0.4 R7: classification, guard, forget, provenance, retention."""
import os
import shutil
import subprocess
import sys

import pytest

from fieldbook_memory import forget, guard
from fieldbook_memory.observer import pipeline
from fieldbook_memory.observer.proposals import Proposal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _set(m, eid, **kw):
    e = m.store.get(eid)
    for k, v in kw.items():
        setattr(e, k, v)
    m.store.save(e)


def _git(cwd, *args, env=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_precommit_blocks_restricted_entry(bracket):
    m = bracket
    root = m.root
    shutil.rmtree(root / ".git")
    assert _git(root, "init", "-q").returncode == 0
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    assert "Installed" in guard.install(root)
    assert "already" in guard.install(root)
    env = {**os.environ, "PYTHONPATH": ROOT + os.pathsep + os.environ.get("PYTHONPATH", "")}
    _git(root, "add", "-A")
    ok = _git(root, "commit", "-q", "-m", "memory", env=env)
    assert ok.returncode == 0, ok.stderr
    # a restricted entry is refused …
    _set(m, "A-0001", level="restricted")
    _git(root, "add", "-A")
    bad = _git(root, "commit", "-q", "-m", "restricted", env=env)
    assert bad.returncode != 0 and "A-0001 is restricted" in bad.stderr
    # … and so is another file quoting its ID
    _set(m, "A-0001", level="public")
    _git(root, "add", "-A")
    lowered = _git(root, "commit", "-q", "-m", "lowered", env=env)
    assert lowered.returncode == 0, lowered.stdout + lowered.stderr
    _set(m, "A-0001", level="confidential")
    (root / "report.md").write_text("Support per A-0001.\n", encoding="utf-8")
    _git(root, "add", "report.md")
    problems = guard.check(m, guard.staged(root))
    assert problems == ["report.md: mentions A-0001 (confidential)"]
    assert _git(root, "commit", "-q", "-m", "report", env=env).returncode != 0


def test_classification_caps_agents_md_and_global(bracket):
    m = bracket
    _set(m, "D-0001", level="restricted")
    assert "D-0001" not in [e.id for e in m._agents_entries()]
    msg = m._record("practice", "Secret practice", [("Rule", "x")], scope="global", level="restricted")
    assert msg.startswith("Not saved: a restricted entry cannot go to the global vault")


def test_observer_restricted_level_never_auto_accepted(bracket):
    m = bracket
    _set(m, "part-bracket-rev-c", level="restricted")
    m.cfg.observer.auto_accept = ("lesson",)
    c = {"kind": "lesson", "title": "Bracket contact chatter", "statement": "chatter", "rationale": "",
         "cause": "", "fix": "stabilize", "links": [{"rel": "applies_to", "to": "part-bracket-rev-c"}],
         "quantities": [], "signatures": [], "tags": [], "evidence": [], "rationale_evidence": []}
    assert pipeline.level_for(m, c) == "restricted"
    stats = pipeline.materialise(m, [{"c": c, "action": "create", "score": 0.9}],
                                 {"type": "session", "session": "ses_1", "model": "obs-model"})
    assert stats["created"] and not stats["auto_accepted"]
    p = m.proposals.get(stats["created"][0])
    assert p.source["level"] == "restricted"
    msg = m.review_decide(p.id, "accept")
    e = m.store.get(msg.split()[1])
    assert e.level == "restricted" and e.origin == "observer:ses_1" and e.origin_model == "obs-model"
    got = m.get(e.id)
    assert "origin: observer:ses_1  model: obs-model" in got and "restricted" in got


def test_forget_entry_unlinks_and_tombstones(bracket):
    m = bracket
    m.usage.injected("s", ["V-0001"], "", "q")
    r = forget.forget_entry(m, "V-0001", "wrong run")
    assert r["forgotten"] == ["V-0001"] and "D-0001" in r["unlinked"]
    assert m.store.get("V-0001") is None
    assert not any(ln["to"] == "V-0001" for ln in m.store.get("D-0001").links)
    assert "V-0001" not in m.usage.summary()["ids"]
    assert m.tombstones.title_forgotten("Mesh convergence at fillet")
    assert "wrong run" in (m.store.mem_dir / "tombstones.jsonl").read_text()       # the reason is kept …
    assert "Mesh convergence" not in (m.store.mem_dir / "tombstones.jsonl").read_text()  # … the content not
    assert "purge them from git history" in forget.render(r)


def test_forget_entity_takes_entries_only_about_it(bracket):
    m = bracket
    r = forget.forget_entity(m, "BRK-C")
    assert set(r["forgotten"]) >= {"part-bracket-rev-c", "A-0001", "D-0001"}
    assert m.store.get("L-0001") is not None          # applies to the model file, not only the part


def test_forget_session_and_observer_drop(bracket):
    m = bracket
    m.inbox.append("ses_x", [{"mid": "m1", "role": "user", "text": "hello"}], "idle", "ses_x")
    p = m.proposals.create(Proposal(id="", kind="lesson", title="From ses_x", statement="s",
                                    source={"type": "session", "session": "ses_x"}))
    r = forget.forget_session(m, "ses_x")
    assert r["inbox"] and p.id in r["proposals_closed"] and not m.inbox.path("ses_x").exists()
    from fieldbook_memory.daemon import Daemon
    d = Daemon(m.root)
    assert d.observe_append("ses_x", [{"mid": "m2", "role": "user", "text": "again"}])["forgotten"]
    # a candidate titled like a forgotten entry is dropped by the observer
    forget.forget_entry(m, "A-0001")
    stats = {}
    from fieldbook_memory.observer.preprocess import Batch
    out = pipeline.evaluate(m, [{"kind": "assumption", "title": "Fixed support at bolt holes",
                                 "statement": "x"}], Batch([], 0), "s", None, "off", stats)
    assert out == [] and stats["dropped"]["forgotten"] == 1


def test_retention_sweep(bracket):
    m = bracket
    m.cfg.retention.rejected_days = 0
    p = m.proposals.create(Proposal(id="", kind="lesson", title="Old", statement="s"))
    m.proposals.move(p, "rejected", "wrong")
    p = m.proposals.get(p.id)
    p.decided = "2020-01-01T00:00:00+00:00"
    m.proposals.save(p)
    out = forget.sweep(m)
    assert out["rejected"] == 1 and m.proposals.list("rejected") == []
