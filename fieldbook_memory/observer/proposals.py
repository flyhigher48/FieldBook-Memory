"""Proposals: every LLM-originated knowledge item lands here first.

.agent-memory/proposals/
  open/PR-20261207-003.md      awaiting review
  rejected/…                   kept for metrics and negative examples
  archived/…                   expired unreviewed

Accepting materialises a normal entry (status accepted) whose body keeps the
## Evidence section for provenance. Front matter is JSON per line, like entries.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..store import _FRONT, _locked, now, parse_front, set_section, get_section
from .metrics import REJECT_REASONS, Metrics, atomic_write

STATES = ("open", "rejected", "archived")
ACTIONS = ("create", "add_evidence", "supersede", "conflict")
# Non-entry actions (entity pages, consolidation) register here:
#   HANDLERS[action] = {"accept": fn(mem, p) -> str, "render": fn(mem, p) -> list[str], "order": int}
HANDLERS: dict[str, dict] = {}
ORDER = {"conflict": 0, "supersede": 2, "create": 4, "add_evidence": 6}


def register_action(action: str, accept_fn, render_fn=None, order: int = 5) -> None:
    HANDLERS[action] = {"accept": accept_fn, "render": render_fn, "order": order}
    ORDER[action] = order


def _load_handlers() -> None:
    from .. import consolidate, entity_pages  # noqa: F401  (they register their actions)


def order_key(p: "Proposal"):
    _load_handlers()
    return (ORDER.get(p.action, 9), -p.score, p.id)
SECTIONS = {  # proposal fields → entry body sections per kind
    "decision": [("Decision", "statement"), ("Rationale", "rationale")],
    "practice": [("Rule", "statement"), ("Why", "rationale")],
    "assumption": [("Statement", "statement"), ("Basis", "rationale")],
    "lesson": [("Symptom", "statement"), ("Cause", "cause"), ("Fix", "fix")],
    "verification": [("Conclusion", "statement"), ("Method", "rationale")],
}
EDITABLE = ("title", "statement", "rationale", "kind", "tags", "links", "cause", "fix", "quantities")


@dataclass
class Proposal:
    id: str
    action: str = "create"
    kind: str = ""
    target: str = ""
    title: str = ""
    statement: str = ""
    rationale: str = ""
    cause: str = ""
    fix: str = ""
    links: list = field(default_factory=list)
    quantities: list = field(default_factory=list)
    signatures: list = field(default_factory=list)
    tags: list = field(default_factory=list)
    evidence: list = field(default_factory=list)          # [{session, msg, speaker, quote, mid, seq}]
    rationale_evidence: list = field(default_factory=list)
    score: float = 0.0
    source: dict = field(default_factory=dict)
    created: str = ""
    expires: str = ""
    checks: dict = field(default_factory=dict)
    note: str = ""                                         # e.g. conflict explanation
    reason: str = ""                                       # reject reason
    decided: str = ""
    status: str = "open"                                   # derived from the folder
    path: Path | None = None

    KEYS = ("id", "action", "kind", "target", "title", "statement", "rationale", "cause", "fix", "links",
            "quantities", "signatures", "tags", "score", "source", "created", "expires", "checks", "note",
            "reason", "decided", "evidence", "rationale_evidence")

    def to_markdown(self) -> str:
        lines = ["---"]
        for k in self.KEYS:
            v = getattr(self, k)
            if v in ("", [], {}) and k not in ("id", "action", "kind", "title", "statement"):
                continue
            lines.append(f"{k}: {json.dumps(v, ensure_ascii=False)}")
        lines.append("---")
        body = [f"# {self.title}", "",
                f"**{self.action}** {self.kind}" + (f" → {self.target}" if self.target else "")
                + f" · score {self.score:.2f}", ""]
        if self.note:
            body += [f"> {self.note}", ""]
        if self.action in HANDLERS or self.kind in ("entity_page",):
            body += ["## Proposed change", "", self.statement or "(see front matter)", ""]
            return "\n".join(lines) + "\n\n" + "\n".join(body).rstrip() + "\n"
        body += ["## Evidence", "", render_evidence(self.evidence)]
        if self.rationale_evidence:
            body += ["", "Rationale evidence:", "", render_evidence(self.rationale_evidence)]
        body += ["", "## Proposed entry", ""]
        for sec, attr in SECTIONS.get(self.kind, []):
            v = getattr(self, attr)
            if v:
                body += [f"### {sec}", "", v, ""]
        if self.quantities:
            body += ["### Quantities", ""] + [f"- {json.dumps(q, ensure_ascii=False)}" for q in self.quantities] + [""]
        if self.links:
            body += ["### Links", ""] + [f"- {ln['rel']} [[{ln['to']}]]" for ln in self.links] + [""]
        if self.checks:
            body += ["## Checks", "", ", ".join(f"{k}: {v}" for k, v in self.checks.items()), ""]
        return "\n".join(lines) + "\n\n" + "\n".join(body).rstrip() + "\n"

    @classmethod
    def parse(cls, path: Path) -> "Proposal | None":
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None
        m = _FRONT.match(text)
        if not m:
            return None
        meta = parse_front(m.group(1))
        p = cls(id=str(meta.get("id") or path.stem))
        for k in cls.KEYS:
            if k in meta and k != "id":
                v = meta[k]
                default = getattr(p, k)
                if isinstance(default, list) and not isinstance(v, list):
                    continue
                if isinstance(default, dict) and not isinstance(v, dict):
                    continue
                if isinstance(default, float):
                    try:
                        v = float(v)
                    except (TypeError, ValueError):
                        v = 0.0
                setattr(p, k, v)
        p.status = path.parent.name if path.parent.name in STATES else "open"
        p.path = path
        return p


def render_evidence(ev: list[dict]) -> str:
    out = []
    for e in ev:
        where = " · ".join(x for x in (str(e.get("session") or ""), str(e.get("msg") or ""),
                                       str(e.get("speaker") or "")) if x)
        q = " ".join(str(e.get("quote") or "").split())
        out.append(f"- {where}: “{q}”")
    return "\n".join(out) or "- (none)"


class ProposalStore:
    def __init__(self, mem_dir: Path):
        self.mem_dir = mem_dir
        self.dir = mem_dir / "proposals"
        self.metrics = Metrics(mem_dir)

    def _sub(self, state: str) -> Path:
        d = self.dir / state
        d.mkdir(parents=True, exist_ok=True)
        return d

    def list(self, state: str = "open") -> list[Proposal]:
        d = self.dir / state
        if not d.is_dir():
            return []
        out = [p for p in (Proposal.parse(f) for f in sorted(d.glob("PR-*.md"))) if p]
        return out

    def get(self, pid: str) -> Proposal | None:
        pid = pid.strip().upper()
        for st in STATES:
            f = self.dir / st / f"{pid}.md"
            if f.exists():
                return Proposal.parse(f)
        return None

    def save(self, p: Proposal) -> None:
        from .. import redact
        redact.proposal(p)
        atomic_write(p.path, p.to_markdown())

    def create(self, p: Proposal, ttl_days: int = 14) -> Proposal:
        d = self._sub("open")
        self.dir.mkdir(parents=True, exist_ok=True)
        day = dt.date.today().strftime("%Y%m%d")
        with _locked(self.dir):
            nums = [int(m.group(1)) for st in STATES for f in (self.dir / st).glob(f"PR-{day}-*.md")
                    if (m := re.match(rf"PR-{day}-(\d+)", f.name))]
            p.id = f"PR-{day}-{(max(nums) if nums else 0) + 1:03d}"
            p.created = p.created or now()
            p.expires = p.expires or (dt.datetime.now().astimezone() + dt.timedelta(days=ttl_days)) \
                .isoformat(timespec="seconds")
            p.status, p.path = "open", d / f"{p.id}.md"
            self.save(p)
        self.metrics.proposed(p.kind, p.action)
        return p

    def merge_evidence(self, p: Proposal, evidence: list[dict]) -> int:
        have = {(e.get("session"), e.get("msg"), " ".join(str(e.get("quote")).split())) for e in p.evidence}
        new = [e for e in evidence if (e.get("session"), e.get("msg"), " ".join(str(e.get("quote")).split()))
               not in have]
        if new:
            p.evidence += new
            self.save(p)
            self.metrics.merged(1)
        return len(new)

    def move(self, p: Proposal, state: str, reason: str = "") -> Proposal:
        dst = self._sub(state) / p.path.name
        p.reason = reason or p.reason
        p.decided = now()
        old = p.path
        p.path, p.status = dst, state
        self.save(p)
        if old != dst:
            old.unlink(missing_ok=True)
        return p

    def remove(self, p: Proposal) -> None:
        if p.path:
            p.path.unlink(missing_ok=True)

    def expire(self) -> int:
        now_ = dt.datetime.now().astimezone()
        n = 0
        for p in self.list("open"):
            try:
                exp = dt.datetime.fromisoformat(p.expires)
            except (TypeError, ValueError):
                continue
            if exp.tzinfo is None:
                exp = exp.astimezone()
            if exp < now_:
                self.move(p, "archived", "expired")
                n += 1
        self.metrics.expired(n)
        return n

    def created_today(self) -> int:
        day = dt.date.today().strftime("%Y%m%d")
        return sum(1 for st in STATES for _ in (self.dir / st).glob(f"PR-{day}-*.md"))


# ---- decisions (need a Memory: entries are written through it) --------------------------------
def _sections(p: Proposal) -> list[tuple[str, str]]:
    secs = [(name, getattr(p, attr)) for name, attr in SECTIONS.get(p.kind, [])]
    if p.kind == "verification" and p.quantities:
        secs.insert(0, ("Results", "; ".join(
            f"{q.get('name', '')}: {q.get('value', '')} {q.get('unit', '')}".strip() for q in p.quantities)))
    return secs


def _provenance(p: Proposal) -> str:
    src = p.source or {}
    head = f"Proposed as {p.id} ({src.get('type', 'unknown')}"
    head += f", session {src['session']}" if src.get("session") else ""
    head += f", {src['doc']}" if src.get("doc") else ""
    head += f", trigger {src['trigger']}" if src.get("trigger") else ""
    return head + f"); accepted {now()[:10]}.\n\n" + render_evidence(p.evidence + p.rationale_evidence)


def _links_for(mem, p: Proposal) -> list[dict]:
    lk = [dict(ln) for ln in p.links]
    j = (p.source or {}).get("journal")
    if j and mem.graph.resolve(j):
        lk.append({"rel": "derived_from", "to": j})
    doc = (p.source or {}).get("doc_entity")
    if doc and mem.graph.resolve(doc):
        lk.append({"rel": "derived_from", "to": doc, **({"note": f"p. {p.source['page']}"}
                                                         if p.source.get("page") else {})})
    built, _errs = mem._build_links("accepted", lk)
    return built


def _cited(p: Proposal) -> list[str]:
    ids = [p.target] if p.target else []
    ids += [ln.get("to", "") for ln in p.links]
    for e in p.evidence:
        ids += re.findall(r"\b(?:[A-Z]{2,8}:)?G?[A-Z]{1,2}-\d{3,}\b", str(e.get("quote", "")))
    return [i for i in dict.fromkeys(ids) if i]


def accept(mem, p: Proposal) -> str:
    """Materialise an open proposal. Returns a report line."""
    try:
        mem.usage.used(None, _cited(p), "accepted proposal")
    except Exception:
        pass
    _load_handlers()
    h = HANDLERS.get(p.action)
    if h is not None:
        msg = h["accept"](mem, p)
        if not msg.startswith("Not "):
            mem.proposals.remove(p)
            mem.proposals.metrics.accepted(p.kind or p.action)
        return msg
    if p.action == "add_evidence":
        t = mem.store.get(p.target)
        if not t:
            return f"Target {p.target} no longer exists; use edit_accept with action create instead."
        old = get_section(t.body, "Evidence")
        t.body = set_section(t.body, "Evidence", (old + "\n" + render_evidence(p.evidence)).strip())
        if p.signatures and t.kind == "lesson":
            t.signatures = list(dict.fromkeys(t.signatures + p.signatures))
        mem.store.save(t)
        mem.proposals.remove(p)
        mem.proposals.metrics.accepted(t.kind)
        return f"Added {len(p.evidence)} quote(s) as evidence to {t.id}."
    supersedes = p.target if p.action in ("supersede", "conflict") else ""
    if supersedes and not mem.store.get(supersedes):
        supersedes = ""
    secs = _sections(p) + [("Evidence", _provenance(p))]
    extra = {}
    if p.kind == "lesson":
        extra["signatures"] = list(p.signatures)
    if p.kind == "verification":
        extra["quantities"] = list(p.quantities)
    tags = list(p.tags)
    if p.kind == "lesson":
        st = mem._solver_tag()
        if st and st not in tags:
            tags.append(st)
    src = p.source or {}
    if src.get("type") == "session" and src.get("session"):
        extra["origin"] = f"observer:{src['session']}"
    elif src.get("type") == "document":
        extra["origin"] = "extract:" + str(src.get("doc") or "document") + (
            f"#{src['page']}" if src.get("page") not in (None, "") else "")
    else:
        extra["origin"] = str(src.get("origin") or "observer")
    if src.get("model"):
        extra["origin_model"] = str(src["model"])
    if src.get("level"):
        extra["level"] = str(src["level"])
    msg = mem._record(p.kind, p.title, secs, tags, "accepted", supersedes, True, _links_for(mem, p), **extra)
    if not msg.startswith("Saved"):
        return f"Not accepted: {msg}"
    mem.proposals.remove(p)
    mem.proposals.metrics.accepted(p.kind)
    return msg + (f"\nSupersedes {supersedes}." if supersedes else "")


def decide(mem, pid: str, action: str, reason: str = "", edits: dict | None = None) -> str:
    p = mem.proposals.get(pid)
    if not p:
        return f"No proposal {pid}."
    if p.status != "open":
        return f"{p.id} is already {p.status}."
    action = (action or "").strip().lower()
    if action == "reject":
        reason = (reason or "other").strip().lower()
        if reason not in REJECT_REASONS:
            return f"reason must be one of {', '.join(REJECT_REASONS)}."
        mem.proposals.move(p, "rejected", reason)
        mem.proposals.metrics.rejected(reason, p.title, p.kind)
        return f"Rejected {p.id} ({reason})."
    if action == "edit_accept":
        for k, v in (edits or {}).items():
            if k not in EDITABLE:
                return f"Cannot edit {k!r}; editable: {', '.join(EDITABLE)}."
            if k == "kind" and v not in SECTIONS:
                return f"kind must be one of {list(SECTIONS)}."
            setattr(p, k, v)
        if p.action == "add_evidence" and (edits or {}).get("statement"):
            p.action, p.target = "create", ""
        return accept(mem, p)
    if action == "accept":
        return accept(mem, p)
    return "action must be accept, reject or edit_accept."


def review_text(mem, limit: int = 10) -> str:
    """Open proposals, conflicts first, then by score; with the metrics header."""
    mem.proposals.expire()
    ps = mem.proposals.list("open")
    ps.sort(key=order_key)
    head = mem.proposals.metrics.render().splitlines()[0]
    if not ps:
        return head + "\nNo open proposals."
    out = [head, f"{len(ps)} open proposal(s); showing {min(limit, len(ps))}.", ""]
    for p in ps[:limit]:
        target = mem.store.get(p.target) if p.target else None
        line = f"### {p.id} · {p.action} {p.kind} · score {p.score:.2f} · expires {p.expires[:10]}"
        h = HANDLERS.get(p.action)
        if h is not None and h.get("render"):
            out += [line] + h["render"](mem, p) + [""]
            continue
        out += [line, f"**{p.title}**: {p.statement}"]
        if p.rationale:
            out.append(f"Rationale: {p.rationale}")
        if p.kind == "lesson" and (p.cause or p.fix):
            out.append(f"Cause: {p.cause or '—'} · Fix: {p.fix or '—'}")
        if p.quantities:
            out.append("Quantities: " + "; ".join(f"{q.get('name')} = {q.get('value')} {q.get('unit')}"
                                                   for q in p.quantities))
        if target:
            out.append(f"Target {target.id} ({target.status}): {target.title} — {target.summary()}")
        if p.note:
            out.append(f"Note: {p.note}")
        out.append("Evidence:\n" + render_evidence(p.evidence))
        if p.links:
            out.append("Links: " + ", ".join(f"{ln['rel']} {ln['to']}" for ln in p.links))
        out.append("Checks: " + ", ".join(f"{k} {v}" for k, v in p.checks.items()))
        out.append("")
    out.append("Decide with memory_review_decide(id, action=accept|reject|edit_accept, "
               "reason=not_decided|wrong|duplicate|trivial|sensitive|other, edits={...}).")
    return "\n".join(out)


def as_dict(p: Proposal) -> dict:
    d = asdict(p)
    d["path"] = str(p.path) if p.path else ""
    return d
