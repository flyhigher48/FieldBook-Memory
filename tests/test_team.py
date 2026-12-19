"""v0.4 R8: shared team vaults — namespacing, read-only, promote, sync, resolve."""
import shutil
import subprocess

import pytest

from fieldbook_memory import team
from fieldbook_memory.store import ReadOnlyVault

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

PRACTICE = """---
id: "P-0001"
kind: "practice"
title: "Run a datacheck before every submit"
status: "accepted"
created: "2026-01-05T10:00:00+00:00"
updated: "2026-01-05T10:00:00+00:00"
---

# Run a datacheck before every submit

## Rule

abaqus datacheck first; it catches missing materials in seconds.
"""


def git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def shared(tmp_path, bracket):
    """A bare 'remote', a teammate clone that seeds it, and our clone used as the vault."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(remote), str(seed))
    for c in (("user.email", "t@example.invalid"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git(seed, "config", *c)
    (seed / "practices").mkdir()
    (seed / "practices" / "P-0001-run-a-datacheck.md").write_text(PRACTICE, encoding="utf-8")
    (seed / "vault.toml").write_text('namespace = "ENG"\n[reviewers]\n"*" = ["alice"]\npractice = ["bob"]\n',
                                     encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(seed, "push", "-q", "origin", "HEAD:main")
    vault = tmp_path / "vault"
    git(tmp_path, "clone", "-q", "-b", "main", str(remote), str(vault))
    for c in (("user.email", "t@example.invalid"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git(vault, "config", *c)
    toml = bracket.store.mem_dir / "project.toml"
    # top-level key: it must come before the first [table]
    toml.write_text(f'shared = [{{ path = "{vault.as_posix()}", level_max = "internal" }}]\n'
                    + toml.read_text(encoding="utf-8"), encoding="utf-8")
    return {"mem": bracket, "remote": remote, "seed": seed, "vault": vault}


def _fresh(mem):
    from fieldbook_memory.core import Memory
    return Memory(mem.root)


def test_namespaced_and_read_only(shared):
    m = _fresh(shared["mem"])
    sv = m.store.vault("ENG")
    assert sv is not None and not sv.writable and team.reviewers_for(sv, "practice") == ["alice", "bob"]
    e = m.store.get("ENG:P-0001")
    assert e is not None and e.vault == "ENG"
    assert "ENG:P-0001" in m.search("datacheck submit")
    assert "ENG:P-0001" in m.context_pack("run a datacheck before submit").ids
    with pytest.raises(ReadOnlyVault):
        m.store.save(e)
    assert "read-only" in team.status(m)


def test_promote_pushes_a_branch_with_the_entry(shared):
    m = _fresh(shared["mem"])
    msg = team.promote(m, "D-0001", "ENG")
    assert msg.startswith("Promoted D-0001 → ENG:D-0001 on branch promote/d-0001-"), msg
    assert "pushed to origin" in msg and "Reviewers: alice" in msg
    branch = msg.split("on branch ")[1].split(";")[0]
    files = git(shared["remote"], "ls-tree", "-r", "--name-only", branch)
    assert "decisions/D-0001-use-c3d10m-for-bracket-fillets.md" in files
    blob = git(shared["remote"], "show", f"{branch}:decisions/D-0001-use-c3d10m-for-bracket-fillets.md")
    assert '"origin": "promoted:' not in blob and 'origin: "promoted:' in blob and "## Origin" in blob
    assert "Promoted to ENG:D-0001" in m.store.get("D-0001").body
    # the local checkout of the vault is untouched (the worktree is gone)
    assert git(shared["vault"], "status", "--porcelain") == ""
    assert git(shared["vault"], "worktree", "list").count("\n") == 0
    # restricted entries are refused
    e = m.store.get("A-0001")
    e.level = "restricted"
    m.store.save(e)
    assert team.promote(m, "A-0001", "ENG").startswith("Not promoted: A-0001 is restricted")


def test_sync_fast_forwards(shared):
    m = _fresh(shared["mem"])
    seed = shared["seed"]
    (seed / "practices" / "P-0002-pin-solver.md").write_text(
        PRACTICE.replace("P-0001", "P-0002").replace("Run a datacheck before every submit", "Pin the solver version"),
        encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "p2")
    git(seed, "push", "-q", "origin", "HEAD:main")
    assert m.store.get("ENG:P-0002") is None
    assert team.sync(m) == ["ENG: fast-forwarded 1 commit(s)"]
    assert m.store.get("ENG:P-0002") is not None
    assert team.sync(m) == ["ENG: up to date"]


def test_resolve_conflicted_entry(tmp_path, bracket):
    e = bracket.store.get("D-0001")
    text = e.path.read_text(encoding="utf-8")
    ours = text.replace('"tags": ["mesh"]', '"tags": ["mesh", "fillet"]') if '"tags"' in text else text
    theirs = text.replace("Use C3D10M elements in the fillet region", "Use C3D10M elements in all fillets")
    conflicted = ("<<<<<<< HEAD\n" + ours + "=======\n" + theirs + ">>>>>>> other\n")
    f = tmp_path / "decisions" / e.path.name
    f.parent.mkdir()
    f.write_text(conflicted, encoding="utf-8")
    msg = team.resolve_file(f)
    assert "merged D-0001" in msg and "Conflicting text" in msg
    out = f.read_text(encoding="utf-8")
    assert "<<<<<<<" not in out and "## Conflicting text (other side)" in out and "all fillets" in out
    j = tmp_path / "usage_summary.json"
    j.write_text('<<<<<<< a\n{"ids": {"D-0001": {"injected": 3, "used": 1}}}\n=======\n'
                 '{"ids": {"D-0001": {"injected": 5, "used": 0}, "A-0001": {"injected": 1}}}\n>>>>>>> b\n',
                 encoding="utf-8")
    assert "merged" in team.resolve_file(j)
    import json
    data = json.loads(j.read_text(encoding="utf-8"))
    assert data["ids"]["D-0001"] == {"injected": 5, "used": 1} and "A-0001" in data["ids"]
