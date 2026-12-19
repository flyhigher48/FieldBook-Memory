"""Turn inbox rows into numbered, cleaned batches for the observer (no LLM).

1. Remove <project_memory>/<memory> blocks injected by the plugin, so the
   observer never re-extracts memory it was shown.
2. Replace results of memory_* tool calls with a marker ("[recorded D-0012]").
3. Tool output: keep error/warning lines plus the last 30 lines, ≤ 2,000 chars.
4. Redact secrets.
5. Number messages m1…mn with speaker tags; the last 3 already-processed
   messages come first as context-only (citable, not extractable by themselves).
6. Split slices larger than max_chars at user-message boundaries.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from ..redact import REDACTED, redact  # noqa: F401  (re-exported; rules live in fieldbook_memory/redact.py)

INJECTED = re.compile(r"<(project_memory|memory)>.*?</\1>", re.S | re.I)
INJECTED_OPEN = re.compile(r"<(project_memory|memory)>.*\Z", re.S | re.I)   # truncated block
MEMORY_TOOL = re.compile(r"(?:^|_)memory_[a-z_]+$|^agents_md_", re.I)
RECORDED_ID = re.compile(r"\b(?:Saved|Linked|Created entity|Existing entity|Merged|Attached \S+ to)\s+"
                         r"((?:G?[A-Z]{1,2}-\d{3,})|[a-z_]+-[\w-]+)")
ERR_LINE = re.compile(r"\*\*\*(?:ERROR|WARNING)|\berror\b|\bwarning\b|traceback|exception|failed|"
                      r"too many attempts|excessive distortion|negative eigenvalue|zero pivot|"
                      r"singularit|did not converge|not been completed|aborted|terminated", re.I)

TOOL_TAIL_LINES = 30
TOOL_MAX_CHARS = 2000
CONTEXT_ONLY = 3


def strip_injected(text: str) -> str:
    text = INJECTED.sub("", text)
    return INJECTED_OPEN.sub("", text).strip()


def trim_output(text: str) -> str:
    lines = text.splitlines()
    keep_idx = {i for i, ln in enumerate(lines) if ERR_LINE.search(ln)}
    keep_idx |= set(range(max(0, len(lines) - TOOL_TAIL_LINES), len(lines)))
    out, last = [], -2
    for i in sorted(keep_idx):
        if i != last + 1 and out:
            out.append("…")
        out.append(lines[i])
        last = i
    s = "\n".join(out)
    if len(s) > TOOL_MAX_CHARS:
        errs = [ln for ln in out if ERR_LINE.search(ln)]
        head = "\n".join(errs)[: TOOL_MAX_CHARS // 2]
        s = (head + "\n…\n" + s[-(TOOL_MAX_CHARS - len(head) - 3):]) if head else s[-TOOL_MAX_CHARS:]
    return s


def _input_summary(v) -> str:
    if v is None or v == "":
        return ""
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s[:300]


@dataclass
class Msg:
    ref: str
    seq: int
    mid: str
    speaker: str          # user | assistant | tool | document
    text: str
    context_only: bool = False
    tool: str = ""
    status: str = ""


@dataclass
class Batch:
    msgs: list[Msg] = field(default_factory=list)
    first_seq: int = 0
    last_seq: int = 0

    def get(self, ref: str) -> Msg | None:
        ref = str(ref).strip().lower()
        return next((m for m in self.msgs if m.ref == ref), None)

    def index(self, ref: str) -> int:
        ref = str(ref).strip().lower()
        return next((i for i, m in enumerate(self.msgs) if m.ref == ref), -1)

    @property
    def user_count(self) -> int:
        return sum(1 for m in self.msgs if m.speaker in ("user", "document") and not m.context_only)

    def render(self) -> str:
        out = []
        for m in self.msgs:
            tag = m.speaker if m.speaker != "tool" else f"tool {m.tool}" + (f" · {m.status}" if m.status else "")
            if m.context_only:
                tag += " · context-only"
            out.append(f"[{m.ref} {tag}]\n{m.text}")
        return "\n\n".join(out)

    def chars(self) -> int:
        return sum(len(m.text) + 24 for m in self.msgs)


def _row_messages(row: dict) -> list[tuple[str, str, str, str]]:
    """(speaker, text, tool, status) items for one inbox row."""
    role = row.get("role", "unknown")
    text = strip_injected(str(row.get("text") or ""))
    items = []
    tools = row.get("tools") or []
    if role == "tool" or (role != "assistant" and tools and not text):
        for t in tools:
            name = str(t.get("name") or "tool")
            status = str(t.get("status") or "")
            out = strip_injected(str(t.get("output") or ""))
            if MEMORY_TOOL.search(name):
                ids = RECORDED_ID.findall(out)
                body = f"[recorded {', '.join(dict.fromkeys(ids))}]" if ids else f"[memory tool {name}]"
            else:
                body = trim_output(out) or "(no output)"
            items.append(("tool", body, name, status))
        if text:
            items.append(("tool", trim_output(text), "", ""))
        return items
    if role == "assistant":
        calls = [f"[calls {t.get('name')}({_input_summary(t.get('input'))})]"
                 for t in tools if t.get("name") and not MEMORY_TOOL.search(str(t.get("name")))]
        # results that arrived on the assistant row (some harnesses) become tool messages
        results = [t for t in tools if t.get("output") is not None and str(t.get("output")) != ""]
        body = "\n".join(([text] if text else []) + calls)
        if body:
            items.append(("assistant", body, "", ""))
        for t in results:
            name = str(t.get("name") or "tool")
            if MEMORY_TOOL.search(name):
                ids = RECORDED_ID.findall(str(t.get("output")))
                items.append(("tool", f"[recorded {', '.join(dict.fromkeys(ids))}]" if ids else f"[memory tool {name}]",
                              name, str(t.get("status") or "")))
            else:
                items.append(("tool", trim_output(strip_injected(str(t.get("output")))), name,
                              str(t.get("status") or "")))
        return items
    if role in ("user", "system"):
        return [("user", text, "", "")] if text and role == "user" else []
    return [(role, text, "", "")] if text else []


def to_messages(rows: list[dict], context_rows: list[dict] | None = None) -> list[Msg]:
    out: list[Msg] = []
    for rows_, ctx in ((context_rows or [], True), (rows, False)):
        for row in rows_:
            for speaker, text, tool, status in _row_messages(row):
                text = redact(text).strip()
                if not text:
                    continue
                out.append(Msg("", int(row.get("seq", 0)), str(row.get("mid", "")), speaker, text, ctx, tool, status))
    if out and all(m.context_only for m in out):
        return []
    # keep only the last CONTEXT_ONLY context messages
    ctx_msgs = [m for m in out if m.context_only][-CONTEXT_ONLY:]
    out = ctx_msgs + [m for m in out if not m.context_only]
    return out


def batches(rows: list[dict], context_rows: list[dict] | None = None, max_chars: int = 40000) -> list[Batch]:
    msgs = to_messages(rows, context_rows)
    if not msgs:
        return []
    ctx = [m for m in msgs if m.context_only]
    body = [m for m in msgs if not m.context_only]
    groups: list[list[Msg]] = []
    cur: list[Msg] = []
    size = sum(len(m.text) for m in ctx)
    for m in body:
        if cur and m.speaker == "user" and size + len(m.text) > max_chars:
            groups.append(cur)
            cur, size = [], 0
        cur.append(m)
        size += len(m.text) + 24
    if cur:
        groups.append(cur)
    out = []
    prev_tail: list[Msg] = ctx
    for g in groups:
        b_msgs = [Msg(m.ref, m.seq, m.mid, m.speaker, m.text, True, m.tool, m.status) for m in prev_tail] + g
        for i, m in enumerate(b_msgs, 1):
            m.ref = f"m{i}"
        out.append(Batch(b_msgs, g[0].seq, g[-1].seq))
        prev_tail = g[-CONTEXT_ONLY:]
    return out


def document_batch(text: str, max_chars: int = 40000) -> list[Batch]:
    """Notes, reports, OCR text: paragraphs become 'document' messages."""
    text = redact(strip_injected(text))
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    rows, out, cur, size = [], [], [], 0
    for p in paras:
        while len(p) > 4000:
            cut = p.rfind(". ", 0, 4000)
            cut = cut + 1 if cut > 1000 else 4000
            rows.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            rows.append(p)
    for i, p in enumerate(rows, 1):
        if cur and size + len(p) > max_chars:
            out.append(cur)
            cur, size = [], 0
        cur.append(Msg("", i, f"doc-{i}", "document", p))
        size += len(p)
    if cur:
        out.append(cur)
    result = []
    for g in out:
        for j, m in enumerate(g, 1):
            m.ref = f"m{j}"
        result.append(Batch(g, g[0].seq, g[-1].seq))
    return result
