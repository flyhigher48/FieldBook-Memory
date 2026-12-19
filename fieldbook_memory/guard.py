"""Pre-commit guard: memory above the repository's classification never gets committed.

  fieldbook guard --staged      check the staged files (exit 1 on a violation)
  fieldbook guard --install     add the check to .git/hooks/pre-commit

Violations:
  * a staged memory entry or proposal whose level is above `[classification]
    repo_max` (default "internal");
  * a secret (API key, token, password, credentials in a URL) in a staged
    memory file or AGENTS.md (see redact.py; `fieldbook scan-secrets --fix`);
  * any other staged text file (AGENTS.md, exports, reports) that quotes the ID of
    such an entry.

The staged blob is read (`git show :path`), so what is checked is what would be
committed, not the working copy.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from pathlib import Path

from . import redact
from .store import _FRONT, parse_front

MAX_BYTES = 2_000_000
TEXT_SUFFIXES = (".md", ".txt", ".csv", ".json", ".toml", ".yaml", ".yml", ".html", ".tex", ".rst")
MARK = "# fieldbook guard"


def _git(root: Path, *args: str, text: bool = True):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=text,
                          encoding="utf-8" if text else None, errors="replace" if text else None)


def staged(root: Path) -> list[str]:
    r = _git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "git diff failed")
    return [p for p in r.stdout.split("\0") if p]


def _blob(root: Path, path: str) -> str | None:
    r = _git(root, "show", f":{path}")
    if r.returncode != 0 or len(r.stdout) > MAX_BYTES:
        return None
    return r.stdout


def _level(text: str) -> tuple[str, str]:
    """(entry id, level) from front matter; proposals carry source.level."""
    m = _FRONT.match(text)
    if not m:
        return "", ""
    meta = parse_front(m.group(1))
    lv = str(meta.get("level") or "")
    if not lv and isinstance(meta.get("source"), dict):
        lv = str(meta["source"].get("level") or "")
    return str(meta.get("id") or ""), lv


def check(mem, paths: list[str], read=None) -> list[str]:
    root = mem.root
    read = read or (lambda p: _blob(root, p))
    cl = mem.cfg.classification
    cap = cl.repo_max
    mem_rel = mem.store.mem_dir.resolve().relative_to(Path(root).resolve()).as_posix() \
        if str(mem.store.mem_dir.resolve()).startswith(str(Path(root).resolve())) else ".agent-memory"
    restricted = {e.id: e.level for e in mem.store.all()
                  if not e.vault and cl.rank(e.level) > cl.rank(cap)}
    id_re = re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, sorted(restricted, key=len, reverse=True)))
                       + r")(?![\w-])") if restricted else None
    problems = []
    for p in paths:
        if not p.lower().endswith(TEXT_SUFFIXES):
            continue
        text = read(p)
        if text is None:
            continue
        if p.startswith(mem_rel + "/") or p.rsplit("/", 1)[-1] == "AGENTS.md":
            found = redact.find(text)
            if found:
                problems.append(f"{p}: looks like a secret ("
                                + ", ".join(f"{name} line {ln}" for name, ln in found[:5]) + ")")
                continue
        if p.startswith(mem_rel + "/") and p.endswith(".md"):
            eid, lv = _level(text)
            if lv and cl.rank(lv) > cl.rank(cap):
                problems.append(f"{p}: {eid or 'entry'} is {lv}; this repository allows up to {cap}")
                continue
        if id_re is not None:
            hits = sorted(set(id_re.findall(text)))
            own = _level(text)[0] if p.startswith(mem_rel + "/") else ""
            hits = [h for h in hits if h != own]
            if hits:
                problems.append(f"{p}: mentions {', '.join(f'{h} ({restricted[h]})' for h in hits)}")
    return problems


def run_staged(mem) -> int:
    try:
        paths = staged(mem.root)
    except Exception as exc:
        print(f"fieldbook guard: {exc}", file=sys.stderr)
        return 2
    problems = check(mem, paths)
    if not problems:
        return 0
    print("fieldbook guard: commit blocked — secrets, or memory above this repository's classification:",
          file=sys.stderr)
    for x in problems:
        print(f"  {x}", file=sys.stderr)
    print("Run `fieldbook scan-secrets --fix`, lower the entry's level, unstage the file, or keep it out of git. "
          "(Bypass once with git commit --no-verify.)", file=sys.stderr)
    return 1


def install(root: Path) -> str:
    r = _git(root, "rev-parse", "--git-path", "hooks")
    if r.returncode != 0:
        return "Not a git repository."
    hooks = (Path(root) / r.stdout.strip()).resolve()
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / "pre-commit"
    py = Path(sys.executable).as_posix()
    line = f'"{py}" -m fieldbook_memory guard --staged || exit 1'
    if hook.exists():
        text = hook.read_text(encoding="utf-8")
        if MARK in text:
            return f"{hook} already runs the guard."
        hook.write_text(text.rstrip() + f"\n\n{MARK}\n{line}\n", encoding="utf-8", newline="\n")
        msg = f"Added the guard to the existing {hook}."
    else:
        hook.write_text(f"#!/bin/sh\n{MARK}\n{line}\n", encoding="utf-8", newline="\n")
        msg = f"Installed {hook}."
    if os.name != "nt":
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return msg
