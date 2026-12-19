"""Team vaults: shared git repositories of reviewed memory.

project.toml:
    shared = [{ path = "~/vaults/eng", namespace = "ENG", level_max = "internal",
                writable = false, sync = "manual" }]     # sync: manual | auto

vault.toml (in the vault repository):
    namespace = "ENG"
    merge_request = true                  # push with GitLab merge-request options
    [reviewers]                           # who reviews promotions, per kind
    "*" = ["alice"]
    decision = ["bob", "carol"]

Entries of a shared vault are read as ENG:P-0012 and never written in place
(unless writable = true). Knowledge moves into a vault by promotion:

    memory_promote(entry_id, vault)  →  a branch promote/<id>-<date> in a temporary
    git worktree of the vault, one commit with the entry under the vault's next ID,
    and a push (GitLab: -o merge_request.create, assigned to the reviewers). The
    merge request is the review. The local entry notes where it went.

`fieldbook vaults sync` fetches and fast-forwards (sync = "auto" vaults also hourly
from the daemon). `fieldbook resolve FILE` merges a conflicted memory file.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import redact
from .store import KINDS, Entry, now, parse, set_section, slugify


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def reviewers_for(sv, kind: str) -> list[str]:
    out = []
    for r in sv.reviewers:
        k, _, user = r.partition(":") if ":" in r else ("*", "", r)
        if k in ("*", kind):
            out.append(user)
    return list(dict.fromkeys(out))


def _upstream(path: Path) -> tuple[str, str]:
    """(remote, branch) of the vault checkout's upstream, or ("", current branch)."""
    r = _git(path, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if r.returncode == 0 and "/" in r.stdout.strip():
        remote, branch = r.stdout.strip().split("/", 1)
        return remote, branch
    cur = _git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "main"
    remote = "origin" if _git(path, "remote").stdout.split().count("origin") else ""
    return remote, cur


def _next_id(folder: Path, prefix: str) -> str:
    rx = re.compile(rf"^{prefix}-(\d+)")
    nums = [int(m.group(1)) for p in folder.glob(f"{prefix}-*.md") if (m := rx.match(p.name))]
    return f"{prefix}-{(max(nums) if nums else 0) + 1:04d}"


def promote(mem, entry_id: str, vault: str = "", push: bool = True) -> str:
    e = mem.store.get(entry_id)
    if e is None:
        return f"No entry {entry_id}."
    if e.vault:
        return f"{e.id} already lives in the shared vault {e.vault}."
    if e.status != "accepted" or e.kind in ("entity", "journal", "fact"):
        return f"Only accepted decisions, practices, assumptions, verifications and lessons can be promoted."
    vaults = mem.store.shared
    sv = mem.store.vault(vault) if vault else (vaults[0] if len(vaults) == 1 else None)
    if sv is None:
        names = ", ".join(v.ns for v in vaults) or "none configured"
        return f"Which vault? Pass vault= one of: {names}."
    cl = mem.cfg.classification
    lv = e.level or cl.default
    if sv.levels and lv not in sv.levels:
        return f"Not promoted: {e.id} is {lv}; vault {sv.ns} accepts {', '.join(sv.levels)}."
    if _git(sv.path, "rev-parse", "--show-toplevel").returncode != 0:
        return f"Vault {sv.ns} at {sv.path} is not a git checkout."
    remote, base_branch = _upstream(sv.path)
    if remote:
        _git(sv.path, "fetch", "--quiet", remote)          # offline is fine: base on what we have
        base = f"{remote}/{base_branch}"
        if _git(sv.path, "rev-parse", "--verify", "--quiet", base).returncode != 0:
            base = "HEAD"
    else:
        base = "HEAD"
    day = dt.date.today().strftime("%Y%m%d")
    branch, n = f"promote/{e.id.lower()}-{day}", 2
    while _git(sv.path, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
        branch, n = f"promote/{e.id.lower()}-{day}-{n}", n + 1
    wt = Path(tempfile.mkdtemp(prefix="fieldbook-promote-"))
    shutil.rmtree(wt)
    r = _git(sv.path, "worktree", "add", "--quiet", "-b", branch, str(wt), base)
    if r.returncode != 0:
        return f"Could not create a worktree of {sv.ns}: {r.stderr.strip()}"
    try:
        spec = KINDS[e.kind]
        folder = wt / spec.folder
        folder.mkdir(parents=True, exist_ok=True)
        new_id = _next_id(folder, spec.prefix)
        project = mem.root.name
        dropped = [f"{ln['rel']} {ln['to']}" for ln in e.links]
        out = Entry(id=new_id, kind=e.kind, title=e.title, status="accepted", tags=list(e.tags),
                    created=now(), updated=now(), body=e.body, signatures=list(e.signatures),
                    quantities=list(e.quantities), exportable=e.exportable, valid_from=e.valid_from,
                    applies_to_revision=dict(e.applies_to_revision), level=e.level,
                    origin=f"promoted:{project}/{e.id}", origin_model=e.origin_model, schema=e.schema,
                    path=folder / f"{new_id}-{slugify(e.title)}.md")
        out.body = set_section(out.body, "Origin", f"Promoted from `{project}` {e.id} on {now()[:10]}."
                               + (f" Local links: {'; '.join(dropped)}." if dropped else ""))
        redact.entry(out)          # a shared vault is read by other people: always redact
        out.path.write_text(out.to_markdown(), encoding="utf-8", newline="\n")
        rel = out.path.relative_to(wt).as_posix()
        _git(wt, "add", rel)
        msg = f"Promote {e.kind}: {e.title}\n\nFrom {project} {e.id}."
        c = _git(wt, "commit", "--quiet", "-m", msg)
        if c.returncode != 0:
            return f"Commit in {sv.ns} failed: {(c.stderr or c.stdout).strip()}"
        pushed = ""
        if push and remote:
            opts = []
            if sv.merge_request:
                opts += ["-o", "merge_request.create", "-o", f"merge_request.target={base_branch}",
                         "-o", f"merge_request.title=Promote {e.kind}: {e.title[:120]}",
                         "-o", "merge_request.remove_source_branch"]
                for u in reviewers_for(sv, e.kind):
                    opts += ["-o", f"merge_request.assign={u}"]
            p = _git(wt, "push", "--quiet", "-u", *opts, remote, branch)
            pushed = (f"pushed to {remote}" + (" with a merge request" if sv.merge_request else "")) \
                if p.returncode == 0 else f"push failed ({p.stderr.strip()[:200]}); the branch is local"
        else:
            pushed = "not pushed (no remote)" if not remote else "not pushed"
    finally:
        _git(sv.path, "worktree", "remove", "--force", str(wt))
    note = f"Promoted to {sv.ns}:{new_id} on branch {branch} ({now()[:10]}); pending review."
    old = e.section("Promoted")
    e.body = set_section(e.body, "Promoted", (old + "\n" + note).strip() if old else note)
    mem.store.save(e)
    who = reviewers_for(sv, e.kind)
    return (f"Promoted {e.id} → {sv.ns}:{new_id} on branch {branch}; {pushed}."
            + (f" Reviewers: {', '.join(who)}." if who else ""))


def sync(mem, vault: str = "", auto_only: bool = False) -> list[str]:
    out = []
    for sv in mem.store.shared:
        if vault and sv.ns.upper() != vault.upper():
            continue
        if auto_only and sv.sync != "auto":
            continue
        if _git(sv.path, "rev-parse", "--show-toplevel").returncode != 0:
            out.append(f"{sv.ns}: {sv.path} is not a git checkout")
            continue
        remote, branch = _upstream(sv.path)
        if not remote:
            out.append(f"{sv.ns}: no upstream to sync from")
            continue
        f = _git(sv.path, "fetch", "--quiet", remote)
        if f.returncode != 0:
            out.append(f"{sv.ns}: fetch failed ({f.stderr.strip()[:200]})")
            continue
        before = _git(sv.path, "rev-parse", "HEAD").stdout.strip()
        m = _git(sv.path, "merge", "--ff-only", "--quiet", f"{remote}/{branch}")
        if m.returncode != 0:
            out.append(f"{sv.ns}: cannot fast-forward (local changes or diverged); resolve in {sv.path}")
            continue
        after = _git(sv.path, "rev-parse", "HEAD").stdout.strip()
        if before == after:
            out.append(f"{sv.ns}: up to date")
        else:
            n = _git(sv.path, "rev-list", "--count", f"{before}..{after}").stdout.strip()
            out.append(f"{sv.ns}: fast-forwarded {n} commit(s)")
    return out or ["No shared vaults configured."]


def status(mem) -> str:
    if not mem.store.shared:
        return "No shared vaults configured (project.toml `shared = [...]`)."
    lines = []
    for sv in mem.store.shared:
        n = sum(1 for e in mem.store.all() if e.vault == sv.ns)
        lines.append(f"{sv.ns}: {sv.path} — {n} entries, {'writable' if sv.writable else 'read-only'}, "
                     f"sync {sv.sync}, levels {', '.join(sv.levels) or 'any'}"
                     + (", merge requests" if sv.merge_request else "")
                     + (f", reviewers {', '.join(sv.reviewers)}" if sv.reviewers else ""))
    return "\n".join(lines)


# ---- conflict resolution --------------------------------------------------------------------
_HUNK = re.compile(r"^<<<<<<< [^\n]*\n(.*?)^(?:\|\|\|\|\|\|\| [^\n]*\n.*?)?^=======\n(.*?)^>>>>>>> [^\n]*\n?",
                   re.S | re.M)


def _sides(text: str) -> tuple[str, str]:
    ours = _HUNK.sub(lambda m: m.group(1), text)
    theirs = _HUNK.sub(lambda m: m.group(2), text)
    return ours, theirs


def _merge_json(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: _merge_json(a.get(k), b.get(k)) if k in a and k in b else (a[k] if k in a else b[k])
                for k in {**a, **b}}
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return max(a, b)
    if isinstance(a, str) and isinstance(b, str):
        return max(a, b)                      # ISO dates: the later one
    return a if a is not None else b


FINAL = {"accepted": 0, "proposed": 0, "deprecated": 1, "superseded": 2}


def resolve_file(path: Path) -> str:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if not _HUNK.search(text):
        return f"{path}: no conflict markers."
    ours, theirs = _sides(text)
    if path.suffix == ".json":
        try:
            merged = _merge_json(json.loads(ours), json.loads(theirs))
        except ValueError as exc:
            return f"{path}: cannot parse a side as JSON ({exc}); resolve by hand."
        path.write_text(json.dumps(merged, indent=1, sort_keys=True), encoding="utf-8", newline="\n")
        return f"{path}: merged (counts and dates: the larger value)."
    if path.suffix != ".md":
        return f"{path}: not a memory file; resolve by hand."
    tmp = Path(tempfile.mkdtemp(prefix="fieldbook-resolve-"))
    try:
        sub = tmp / path.parent.name
        sub.mkdir()
        (sub / ("a_" + path.name)).write_text(ours, encoding="utf-8")
        (sub / ("b_" + path.name)).write_text(theirs, encoding="utf-8")
        a, b = parse(sub / ("a_" + path.name)), parse(sub / ("b_" + path.name))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if a is None or b is None:
        return f"{path}: a side is not a valid memory entry; resolve by hand."
    if a.id != b.id:
        return f"{path}: the two sides are different entries ({a.id} / {b.id}); resolve by hand."
    m = a if (a.updated or "") >= (b.updated or "") else b
    o = b if m is a else a
    notes = []
    m.links = m.links + [ln for ln in o.links if (ln.get("rel"), ln.get("to")) not in
                         {(x.get("rel"), x.get("to")) for x in m.links}]
    m.tags = list(dict.fromkeys(m.tags + o.tags))
    m.signatures = list(dict.fromkeys(m.signatures + o.signatures))
    m.aliases = list(dict.fromkeys(m.aliases + o.aliases))
    m.attrs = {**o.attrs, **m.attrs}
    ev = {x.get("path"): x for x in o.evidence}
    ev.update({x.get("path"): x for x in m.evidence if str(x.get("recorded", "")) >= str(ev.get(x.get("path"), {}).get("recorded", ""))})
    m.evidence = list(ev.values())
    if FINAL.get(o.status, 0) > FINAL.get(m.status, 0):
        m.status, m.superseded_by, m.valid_until = o.status, o.superseded_by or m.superseded_by, \
            o.valid_until or m.valid_until
        notes.append(f"status {o.status} kept")
    if " ".join(a.body.split()) != " ".join(b.body.split()):
        m.body = m.body.rstrip() + "\n\n## Conflicting text (other side)\n\n" + re.sub(
            r"^## ", "### ", o.body.strip(), flags=re.M)
        notes.append("bodies differed: the other side's text is kept under 'Conflicting text' — edit and remove it")
    if a.title != b.title:
        notes.append(f"titles differed; kept “{m.title}”")
    m.path = path
    redact.entry(m)
    path.write_text(m.to_markdown(), encoding="utf-8", newline="\n")
    return f"{path}: merged {m.id}" + (f" ({'; '.join(notes)})" if notes else " cleanly") + \
        ". Review, then `git add` it."
