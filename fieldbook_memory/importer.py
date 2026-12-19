"""Import existing agent memory and instruction files as proposals to review.

    fieldbook import claude-memory [--apply] [--from DIR]
    fieldbook import claude-md | agents-md | cursor-rules [--apply] [--from PATH]

Sources:
    claude-memory   Claude Code's auto-memory for this project
                    (~/.claude/projects/<project path>/memory/: MEMORY.md and the
                    topic files it links). Notes of type "user" (facts about a
                    person, not the project) are skipped.
    claude-md       CLAUDE.md and .claude/rules/*.md
    agents-md       AGENTS.md, without the block FieldBook itself writes there
    cursor-rules    .cursor/rules/*.md(c) and .cursorrules

Nothing becomes memory directly: every item is a proposal (kind guessed from
the wording, the source line quoted as evidence, secrets redacted) that you
accept or reject with /review-memory. Without --apply nothing is written.

Re-running is safe: `.agent-memory/imports.json` records the hash of every item
already proposed, so only new or changed text is proposed again, and items
whose source line changed or disappeared are listed.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import redact
from .agents_md import BLOCK_RE

SOURCES = ("claude-memory", "claude-md", "agents-md", "cursor-rules")
MIN_WORDS = 4
_FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)
_BULLET = re.compile(r"^(\s{0,3})(?:[-*+]|\d+[.)])\s+(.*)$")
_HEADING = re.compile(r"^#{1,6}\s+(.*)$")
_LINK_ONLY = re.compile(r"^\s*(?:\[[^\]]*\]\([^)]*\)\s*[-—–:]?\s*)+$")
_MD = re.compile(r"\*\*|__|`|~~")
LESSON = re.compile(r"\b(error|errors|fails?|failed|failing|crash(?:es|ed)?|bug|broke|broken|workaround|gotcha|"
                    r"flaky|if you see|watch out|caused)\b", re.I)
DECISION = re.compile(r"\b(we (?:chose|decided|picked|went with|use|moved to|switched to)|decided|decision|"
                      r"instead of|rather than|in favou?r of)\b", re.I)
IMPERATIVE = re.compile(r"^(always|never|don'?t|do not|must|should|prefer|avoid|use|run|keep|make sure|"
                        r"ensure|put|write|add|check)\b", re.I)


@dataclass
class Item:
    source: str
    path: str                  # shown and stored: relative to the project, or ~/…
    line: int
    text: str
    heading: str = ""
    kind: str = "practice"
    title: str = ""
    rationale: str = ""
    hash: str = ""
    status: str = "new"        # new | known | in-memory | duplicate | skipped
    note: str = ""
    tags: list = field(default_factory=list)


# ---- locating sources --------------------------------------------------------
def claude_memory_dir(root: Path) -> Path:
    enc = re.sub(r"[^A-Za-z0-9]", "-", str(Path(root).resolve()))
    return Path.home() / ".claude" / "projects" / enc / "memory"


def _files(root: Path, source: str, src: Path | None) -> list[Path]:
    root = Path(root)
    if source == "claude-memory":
        d = src or claude_memory_dir(root)
        return [d / "MEMORY.md"] if (d / "MEMORY.md").is_file() else []
    if src is not None:
        return sorted(src.rglob("*.md*")) if src.is_dir() else ([src] if src.is_file() else [])
    if source == "claude-md":
        out = [root / "CLAUDE.md", root / ".claude" / "CLAUDE.md"]
        out += sorted((root / ".claude" / "rules").glob("*.md")) if (root / ".claude" / "rules").is_dir() else []
    elif source == "agents-md":
        out = [root / "AGENTS.md"]
    elif source == "cursor-rules":
        out = [root / ".cursorrules"]
        rd = root / ".cursor" / "rules"
        out += sorted(p for p in rd.rglob("*") if p.suffix in (".md", ".mdc")) if rd.is_dir() else []
    else:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")
    return [p for p in out if p.is_file()]


def _show(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        try:
            return "~/" + path.resolve().relative_to(Path.home().resolve()).as_posix()
        except ValueError:
            return path.as_posix()


# ---- parsing ---------------------------------------------------------------------
def _clean(text: str) -> str:
    return " ".join(_MD.sub("", text).split())


def split_markdown(text: str) -> list[tuple[int, str, str]]:
    """(line number, text, heading) for each bullet item or prose paragraph.
    Front matter, code blocks and FieldBook's own AGENTS.md block are skipped."""
    m = _FRONT.match(text)
    offset = text[:m.end()].count("\n") if m else 0
    body = text[m.end():] if m else text
    # blank out the managed block but keep line numbers
    body = BLOCK_RE.sub(lambda mm: "\n" * mm.group(0).count("\n"), body)
    out: list[tuple[int, str, str]] = []
    heading, cur, start, in_code = "", [], 0, False

    def flush():
        nonlocal cur
        if cur:
            t = _clean(" ".join(cur))
            if len(t.split()) >= MIN_WORDS and not _LINK_ONLY.match(t):
                out.append((start, t, heading))
        cur = []

    for i, raw in enumerate(body.splitlines(), offset + 1):
        line = raw.rstrip()
        if line.lstrip().startswith("```"):
            flush()
            in_code = not in_code
            continue
        if in_code:
            continue
        h = _HEADING.match(line)
        if h:
            flush()
            heading = _clean(h.group(1))
            continue
        b = _BULLET.match(line)
        if b and len(b.group(1)) <= 1:
            flush()
            cur, start = [b.group(2)], i
            continue
        if not line.strip():
            flush()
            continue
        if line.startswith((" ", "\t")) and cur:
            cur.append(line.strip())
            continue
        if line.lstrip().startswith(("<!--", "|", ">")):
            flush()
            continue
        if not cur:
            start = i
        cur.append(line.strip())
    flush()
    return out


def classify(text: str, kinds) -> str:
    """Guess the kind from the wording; instruction files are mostly practices."""
    if LESSON.search(text) and not IMPERATIVE.match(text) and "lesson" in kinds:
        return "lesson"
    if DECISION.search(text) and not IMPERATIVE.match(text) and "decision" in kinds:
        return "decision"
    return "practice" if "practice" in kinds else kinds[0]


def _title(text: str, n: int = 80) -> str:
    first = re.split(r"(?<=[.!?])\s|\s[—–-]\s|:\s", text, maxsplit=1)[0].strip()
    return first if len(first) <= n else first[: n - 1].rstrip() + "…"


def _claude_topic(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    m = _FRONT.match(text)
    meta: dict = {}
    if m:
        for ln in m.group(1).splitlines():
            if ":" in ln and not ln.startswith(" "):
                k, v = ln.split(":", 1)
                meta[k.strip()] = v.strip().strip('"')
            elif ln.strip().startswith("type:"):
                meta["type"] = ln.split(":", 1)[1].strip()
    return meta, (text[m.end():] if m else text).strip()


TYPE_KIND = {"feedback": "practice", "project": "decision", "reference": "practice"}


def collect(mem, source: str, src: Path | None = None) -> list[Item]:
    root = mem.root
    kinds = mem.packs.proposable()
    items: list[Item] = []
    for f in _files(root, source, src):
        shown = _show(f, root)
        if source == "claude-memory":
            text = f.read_text(encoding="utf-8", errors="replace")
            for i, raw in enumerate(text.splitlines(), 1):
                lm = re.search(r"\]\(([^)]+\.md)\)", raw)
                if not lm:
                    continue
                topic = (f.parent / lm.group(1)).resolve()
                if not topic.is_file() or f.parent.resolve() not in topic.parents:
                    continue
                meta, body = _claude_topic(topic)
                typ = meta.get("type", "")
                why = re.search(r"\*\*Why:?\*\*:?\s*(.+)", body)
                main = re.split(r"\n\s*\*\*(?:Why|How to apply):?\*\*", body)[0]
                it = Item(source, _show(topic, root), 1, _clean(main)[:1200],
                          heading=meta.get("name", ""), title=_title(meta.get("description") or _clean(main)),
                          rationale=_clean(why.group(1)) if why else "", tags=["imported"])
                if typ == "user":
                    it.status, it.note = "skipped", "about a person, not the project"
                it.kind = TYPE_KIND.get(typ) or classify(it.text, kinds)
                if it.kind not in kinds:
                    it.kind = classify(it.text, kinds)
                items.append(it)
            continue
        for line, text, heading in split_markdown(f.read_text(encoding="utf-8", errors="replace")):
            items.append(Item(source, shown, line, text, heading, classify(text, kinds), _title(text),
                              tags=["imported"]))
    for it in items:
        it.text = redact.redact(it.text)
        it.title = redact.redact(it.title)
        it.rationale = redact.redact(it.rationale)
        it.hash = hashlib.sha1(" ".join(it.text.lower().split()).encode()).hexdigest()[:12]
    return items


# ---- registry and dedupe -------------------------------------------------------------
def _registry_path(mem) -> Path:
    return mem.store.mem_dir / "imports.json"


def load_registry(mem) -> dict:
    try:
        return json.loads(_registry_path(mem).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _candidate(it: Item) -> dict:
    from .observer import checks
    c = checks.normalise({"kind": it.kind, "title": it.title, "statement": it.text, "rationale": it.rationale,
                          "tags": it.tags, "state": "decided"})
    if it.kind == "lesson":
        c["statement"] = it.text
    c["evidence"] = [{"session": f"import:{it.source}", "msg": f"{it.path}:L{it.line}", "speaker": "file",
                      "quote": it.text[:600]}]
    return c


def run(mem, source: str, apply: bool = False, src: Path | None = None) -> str:
    if source not in SOURCES:
        return f"Unknown source {source!r}; use one of {', '.join(SOURCES)}."
    src = Path(src).expanduser() if src else None
    items = collect(mem, source, src)
    if not items:
        where = src or (claude_memory_dir(mem.root) if source == "claude-memory" else mem.root)
        return f"Nothing to import from {source} (looked in {where})."
    reg = load_registry(mem)
    mine = reg.setdefault(source, {})
    from .observer import dedupe
    open_props = mem.proposals.list("open")
    seen_now: set[str] = set()
    for it in items:
        seen_now.add(it.hash)
        if it.status == "skipped":
            continue
        if it.hash in mine:
            it.status, it.note = "known", f"imported before ({mine[it.hash].get('proposal', '')})"
            continue
        place = dedupe.place(mem, _candidate(it), None, open_props)
        if place["action"] == "add_evidence":
            it.status, it.note = "in-memory", f"already in memory as {place['target']}"
        elif place["action"] == "merge":
            it.status, it.note = "duplicate", f"same as open proposal {place['target']}"
    gone = [v for h, v in mine.items() if h not in seen_now]
    new = [it for it in items if it.status == "new"]
    lines = [f"{source}: {len(items)} item(s), {len(new)} new"
             + ("" if apply else " (preview: nothing written; add --apply to create proposals)")]
    for it in items:
        mark = {"new": "+", "known": "=", "in-memory": "=", "duplicate": "=", "skipped": "-"}[it.status]
        lines.append(f"  {mark} {it.kind:<12} {it.title}  [{it.path}:{it.line}]"
                     + (f" — {it.note}" if it.note else ""))
    if gone:
        lines.append(f"Changed or removed since the last import ({len(gone)}); review these entries/proposals:")
        lines += [f"  ~ {v.get('proposal', '?')} from {v.get('path', '?')}:{v.get('line', '?')}" for v in gone]
    if not apply or not new:
        return "\n".join(lines)
    from .observer.proposals import Proposal
    created = []
    for it in new:
        c = _candidate(it)
        p = Proposal(id="", action="create", kind=it.kind, title=c["title"], statement=c["statement"],
                     rationale=c["rationale"], tags=c["tags"], evidence=c["evidence"], score=0.5,
                     source={"type": "import", "origin": f"import:{source}:{it.path}#L{it.line}",
                             "file": it.path, "line": it.line, "hash": it.hash},
                     checks={"source": "import", "quotes": "file"},
                     note=f"Imported from {it.path} line {it.line}" + (f" (section “{it.heading}”)" if it.heading else "")
                     + ". Kind guessed from the wording: change it when you accept if it is wrong.")
        p = mem.proposals.create(p, mem.cfg.observer.proposal_ttl_days * 2)
        mine[it.hash] = {"proposal": p.id, "path": it.path, "line": it.line}
        created.append(p.id)
    for h in [h for h in mine if h not in seen_now]:
        mine[h]["gone"] = True
    _registry_path(mem).parent.mkdir(parents=True, exist_ok=True)
    _registry_path(mem).write_text(json.dumps(reg, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    lines.append(f"Created {len(created)} proposal(s): {', '.join(created)}. Review them with /review-memory "
                 "or `fieldbook review`.")
    return "\n".join(lines)
