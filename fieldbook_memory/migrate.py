"""Schema migration: vault files written by v0.1–v0.3 → schema 4.

  fieldbook migrate            dry run: a unified diff per file that would change
  fieldbook migrate --write    back up .agent-memory first, then rewrite the files

Schema 4 adds, per entry:
  schema: 4
  valid_from      = the creation date
  valid_until     = for superseded entries the successor's valid_from, for deprecated
                    ones the last update date
  origin          = "observer" when the body records an accepted proposal, else "manual"
and normalises the front matter to one JSON value per line (v0.1 wrote YAML-ish
scalars). The `updated` stamp is kept: migration is not an edit.

Files with a schema newer than this version are never rewritten (and Store refuses
to save them): upgrade FieldBook instead.
"""
from __future__ import annotations

import difflib

from .store import SCHEMA, Entry


def _successor_start(e: Entry, by_id: dict) -> str:
    s = by_id.get(e.superseded_by) if e.superseded_by else None
    return (s.valid_from or s.created or "")[:10] if s else ""


def upgraded(e: Entry, by_id: dict) -> Entry:
    import copy
    n = copy.deepcopy(e)
    n.schema = SCHEMA
    if not n.valid_from and n.kind not in ("entity",):
        n.valid_from = (n.created or "")[:10]
    if not n.valid_until and n.status == "superseded":
        n.valid_until = _successor_start(n, by_id) or (n.updated or "")[:10]
    if not n.valid_until and n.status == "deprecated":
        n.valid_until = (n.updated or "")[:10]
    if not n.origin:
        n.origin = "observer" if "Proposed as PR-" in (n.body or "") else "manual"
    return n


def plan(mem) -> dict:
    """{"changes": [(entry, new_entry, diff)], "newer": [ids], "current": n}"""
    entries = [e for e in mem.store.all() if not e.vault and e.scope == "project"]
    by_id = {e.id: e for e in entries}
    stems = mem.store.stem_map()
    out = {"changes": [], "newer": [], "current": 0}
    for e in entries:
        if e.schema > SCHEMA:
            out["newer"].append(e.id)
            continue
        old_text = e.path.read_text(encoding="utf-8")
        n = upgraded(e, by_id)
        new_text = n.to_markdown(stems.get)
        if new_text == old_text:
            out["current"] += 1
            continue
        rel = e.path.relative_to(mem.root).as_posix() if e.path.is_relative_to(mem.root) else str(e.path)
        diff = "".join(difflib.unified_diff(old_text.splitlines(True), new_text.splitlines(True),
                                            f"a/{rel}", f"b/{rel}"))
        out["changes"].append((e, n, diff))
    return out


def run(mem, write: bool = False, backup_dir=None) -> str:
    p = plan(mem)
    lines = []
    if p["newer"]:
        lines.append(f"Refusing {len(p['newer'])} file(s) with a schema newer than {SCHEMA} "
                     f"({', '.join(p['newer'][:10])}): upgrade FieldBook.")
    if not p["changes"]:
        lines.append(f"All {p['current']} entries are at schema {SCHEMA}.")
        return "\n".join(lines)
    if not write:
        lines += [d for _, _, d in p["changes"]]
        lines.append(f"{len(p['changes'])} file(s) would change; run with --write (a backup is made first).")
        return "\n".join(lines)
    from .ops import backup
    lines.append(backup(mem, backup_dir))
    for _, n, _ in p["changes"]:
        mem.store._write(n)
    lines.append(f"Migrated {len(p['changes'])} file(s) to schema {SCHEMA}.")
    return "\n".join(lines)
