"""Create / refresh AGENTS.md from project memory.

AGENTS.md has two parts:
  * a human/LLM-written part (overview, commands, conventions) — drafted by the
    LLM only when the file doesn't exist or when mode="full" is requested;
  * a managed block between markers, rendered deterministically from accepted
    memory entries. It is never written by the LLM, so it cannot drift.
"""
from __future__ import annotations

import difflib
import hashlib
import re
from pathlib import Path

from . import repo_scan
from .store import Entry

BEGIN_RE = re.compile(r"<!-- agent-memory:begin(?: hash=([0-9a-f]+))? -->")
END = "<!-- agent-memory:end -->"
BLOCK_RE = re.compile(r"<!-- agent-memory:begin[^>]*-->.*?<!-- agent-memory:end -->\n?", re.S)
MAX_DECISIONS = 40
MAX_PRACTICES = 40
MAX_ASSUMPTIONS = 15
MAX_LESSONS = 15

WORKFLOW = """## Project memory (FieldBook MCP tools)

- Relevant memory is injected automatically as a `<project_memory>` block. Call `memory_get <ID>` for an entry's full text and `memory_neighbors <ID>` for what it links to (verified_by, applies_to, fixed_by…).
- Before choosing a library, architecture, element type, solver setting or tooling, call `memory_search`; an earlier decision may already cover it.
- When you and the user settle a non-obvious choice, record it with `memory_record_decision`, including the rejected alternatives and why. Modelling assumptions go in `memory_record_assumption`, checks with numbers in `memory_record_verification`.
- After fixing a solver or CAD error, record a lesson with `memory_record_lesson` (or `/lesson`) so the next failure surfaces the fix.
- Link new entries to the part and model file they concern: `memory_entity_upsert` (it returns an existing entity instead of creating a duplicate), then `applies_to=[…]` or `memory_link`.
- When the user states a convention ("always…", "never…", "we prefer…"), save it with `memory_add_practice`.
- A background observer proposes entries from the session; the user accepts them with `/review-memory`. Use `/remember` (`memory_propose`) to propose something yourself; record directly only when the user explicitly asks.
- If a recorded entry looks wrong or outdated, say so to the user; once they agree, record the replacement with `supersedes` instead of silently diverging."""

DRAFT_SYSTEM = """You write AGENTS.md files: concise operating instructions for AI coding agents working in a repository.
Include only what an agent could not trivially infer:
- what the project is (1-3 sentences) and its layout (key directories and what lives there);
- exact build / test / lint / run commands, taken from the files provided;
- code style and conventions evidenced by config files;
- gotchas (platform constraints, generated files not to edit, slow tests, secrets handling).
Rules: no marketing, no generic advice such as "write clean code"; never invent commands, paths or tools the evidence doesn't support — if unsure, omit; keep under 120 lines; Markdown starting with "# AGENTS.md".
Do NOT include a section listing project decisions or best practices: that block is appended automatically."""


def _active(entries: list[Entry]) -> list[Entry]:
    return [e for e in entries if e.active and e.kind not in ("journal", "fact")]


def fingerprint(entries: list[Entry], cfg=None, stale=None) -> str:
    parts = []
    for e in _active(entries):
        links = ",".join(sorted(f"{l.get('rel')}>{l.get('to')}" for l in e.links if l.get("status") != "proposed"))
        ev = stale.entry_state(e)[0] if (stale is not None and e.evidence) else ""
        parts.append(f"{e.scope}|{e.id}|{e.updated}|{e.title}|{links}|{ev}|{int(e.exportable)}")
    if cfg is not None and cfg.constants:
        parts.append("constants|" + cfg.constants_line())
    return hashlib.sha1("\n".join(sorted(parts)).encode()).hexdigest()[:12]


def _flag(e: Entry, stale) -> str:
    f = stale.flag(e) if stale is not None else ""
    return f" {f}" if f else ""


def render_block(entries: list[Entry], cfg=None, stale=None) -> str:
    act = [e for e in _active(entries) if e.exportable]
    by_kind = lambda k: [e for e in act if e.kind == k]
    decisions = sorted(by_kind("decision"), key=lambda e: e.created, reverse=True)
    practices = sorted(by_kind("practice"), key=lambda e: (e.scope != "global", e.id))
    assumptions = sorted(by_kind("assumption"), key=lambda e: e.created, reverse=True)
    lessons = sorted(by_kind("lesson"), key=lambda e: e.created, reverse=True)
    out = [f"<!-- agent-memory:begin hash={fingerprint(entries, cfg, stale)} -->",
           "<!-- Managed by FieldBook. Edit entries in .agent-memory/ or via the memory_* tools; manual edits inside this block are overwritten. -->",
           ""]
    if cfg is not None and cfg.constants:
        out += [f"**Project constants:** {cfg.constants_line()}", ""]
    out.append(WORKFLOW)
    if practices:
        out += ["", "## Best practices", ""]
        for e in practices[:MAX_PRACTICES]:
            tag = " (global)" if e.scope == "global" else ""
            out.append(f"- **{e.title}**{tag}: {e.summary()} `[{e.id}]`")
        if len(practices) > MAX_PRACTICES:
            out.append(f"- …and {len(practices) - MAX_PRACTICES} more; use `memory_list kind=practice`.")
    if assumptions:
        out += ["", "## Modelling assumptions", ""]
        for e in assumptions[:MAX_ASSUMPTIONS]:
            out.append(f"- **{e.id} · {e.title}**: {e.summary()}{_flag(e, stale)}")
        if len(assumptions) > MAX_ASSUMPTIONS:
            out.append(f"- …and {len(assumptions) - MAX_ASSUMPTIONS} more; use `memory_list kind=assumption`.")
    if lessons:
        out += ["", "## Lessons (solver / CAD)", ""]
        for e in lessons[:MAX_LESSONS]:
            fix = " ".join(e.section("Fix").split())
            fix = (fix[:157] + "…") if len(fix) > 160 else fix
            out.append(f"- **{e.id} · {e.title}**" + (f": fix — {fix}" if fix else "") + _flag(e, stale))
        if len(lessons) > MAX_LESSONS:
            out.append(f"- …and {len(lessons) - MAX_LESSONS} more; use `memory_list kind=lesson`.")
    if decisions:
        out += ["", "## Key decisions", ""]
        for e in decisions[:MAX_DECISIONS]:
            out.append(f"- **{e.id} · {e.title}**: {e.summary()}{_flag(e, stale)}")
        if len(decisions) > MAX_DECISIONS:
            out.append(f"- …and {len(decisions) - MAX_DECISIONS} older decisions; use `memory_search`.")
    out += ["", END]
    return "\n".join(out) + "\n"


def check(root: Path, entries: list[Entry], cfg=None, stale=None) -> dict:
    path = root / "AGENTS.md"
    n_active = len(_active(entries))
    n_proposed = sum(1 for e in entries if e.status == "proposed")
    info = {"path": str(path), "exists": path.exists(), "has_block": False,
            "stale": False, "active_entries": n_active, "proposed_entries": n_proposed}
    if stale is not None:
        info["changed_evidence"] = [e.id for e in _active(entries) if e.evidence
                                    and stale.entry_state(e)[0] in ("changed", "missing")]
    if not path.exists():
        n_src = repo_scan.source_file_count(root)
        info["source_files"] = n_src
        info["recommendation"] = "create" if (n_src >= 3 or n_active) else "not-needed-yet"
        return info
    m = BEGIN_RE.search(path.read_text(encoding="utf-8", errors="replace"))
    info["has_block"] = bool(m)
    info["stale"] = (not m) or (m.group(1) != fingerprint(entries, cfg, stale))
    info["recommendation"] = "sync" if info["stale"] and (n_active or m) else "ok"
    return info


def describe_check(info: dict) -> str:
    rec = info["recommendation"]
    lines = [f"AGENTS.md: {'present' if info['exists'] else 'missing'} ({info['path']})",
             f"Active memory entries: {info['active_entries']}; proposed awaiting review: {info['proposed_entries']}"]
    if rec == "create":
        lines.append("Recommendation: create it — run agents_md_update (mode=full, write=true after review).")
    elif rec == "sync":
        why = "has no managed memory block" if not info["has_block"] else "is out of date with memory"
        lines.append(f"Recommendation: AGENTS.md {why} — run agents_md_update (mode=block).")
    elif rec == "not-needed-yet":
        lines.append("Recommendation: nothing to write yet (few source files, no memory entries).")
    else:
        lines.append("Recommendation: up to date.")
    if info.get("changed_evidence"):
        lines.append("Evidence changed for: " + ", ".join(info["changed_evidence"])
                     + " — review them (/stale) and run memory_reverify.")
    return "\n".join(lines)


def _human_part(text: str) -> str:
    return BLOCK_RE.sub("", text).rstrip()


def _draft_human(root: Path, existing_human: str, entries: list[Entry], llm) -> str:
    mem = "\n".join(f"- {e.id} {e.title}: {e.summary()}" for e in _active(entries)) or "(none)"
    user = (
        f"Repository root: {root.name}\n\n## File tree\n```\n{repo_scan.tree(root)}\n```\n\n"
        f"## Key files\n{repo_scan.key_files(root) or '(none found)'}\n\n"
        f"## Recorded decisions/practices (context only; do not list them)\n{mem}\n\n"
    )
    if existing_human.strip():
        user += ("## Existing AGENTS.md (without the managed block)\n"
                 "Keep every rule it states unless the repository evidence contradicts it, "
                 "and keep the author's wording where possible.\n\n" + existing_human)
    draft = llm.chat(DRAFT_SYSTEM, user)
    draft = re.sub(r"^```(?:markdown|md)?\s*\n|\n```\s*$", "", draft.strip())
    return _human_part(draft)


def _template(root: Path) -> str:
    return (f"# AGENTS.md\n\n## Project overview\n\n_TODO: what {root.name} does, in 1-3 sentences._\n\n"
            "## Commands\n\n_TODO: build / test / lint / run._\n\n## Conventions\n\n_TODO_")


def update(root: Path, entries: list[Entry], llm, mode: str = "block",
           write: bool = False, cfg=None, stale=None) -> tuple[str, bool]:
    """Returns (report, changed). mode: 'block' refreshes only the managed
    block; 'full' also (re)drafts the rest with the LLM."""
    mode = (mode or "block").strip().lower()
    if mode not in ("block", "full"):
        raise ValueError("mode must be 'block' or 'full'")
    path = root / "AGENTS.md"
    old = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    block = render_block(entries, cfg, stale)
    notes = []

    if mode == "full" or not old:
        if llm.can_chat:
            human = _draft_human(root, _human_part(old), entries, llm)
            notes.append(f"Drafted the overview with {llm.model}. Review it: it may still be wrong about commands.")
        else:
            human = _human_part(old) or _template(root)
            notes.append("MEMORY_LLM_MODEL is not set, so the overview was not drafted"
                         + (" (template inserted)." if not old else "."))
        new = human + "\n\n" + block
    elif BLOCK_RE.search(old):
        new = BLOCK_RE.sub(lambda _: block, old, count=1)
    else:
        new = old.rstrip() + "\n\n" + block

    changed = new != old
    diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        "AGENTS.md (current)", "AGENTS.md (proposed)"))
    if write and changed:
        path.write_text(new, encoding="utf-8", newline="\n")
        notes.insert(0, f"Wrote {path}.")
    elif not changed:
        notes.insert(0, "AGENTS.md already up to date.")
    else:
        notes.insert(0, "Dry run — call again with write=true to apply.")
    report = "\n".join(notes)
    if changed:
        report += f"\n\n```diff\n{diff[:20000]}\n```"
    return report, changed
