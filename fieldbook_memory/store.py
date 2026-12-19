"""Markdown-backed store for the engineering knowledge graph.

Every entry is one Markdown file with a small front-matter header, so the
memory is reviewable in diffs, editable by hand and openable as an Obsidian
vault. Values in the header are JSON-encoded, which is also valid YAML; simple
YAML written by Obsidian's property editor (block lists, list-of-maps) is read
back too.

Markdown is the source of truth: every index (graph, embeddings) is derived
and can be rebuilt.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class KindSpec:
    prefix: str            # "" for entities (the file stem is the id)
    folder: str
    sections: tuple[str, ...]   # body template, in order
    summary_from: tuple[str, ...] = ()


KINDS: dict[str, KindSpec] = {
    "decision": KindSpec("D", "decisions",
                         ("Context", "Decision", "Rationale", "Alternatives considered", "Consequences"),
                         ("Decision",)),
    "practice": KindSpec("P", "practices", ("Rule", "Why", "Example"), ("Rule",)),
    "assumption": KindSpec("A", "assumptions",
                           ("Statement", "Applies to", "Validity range", "Basis"), ("Statement",)),
    "verification": KindSpec("V", "verifications",
                             ("Objective", "Method", "Results", "Conclusion"), ("Conclusion", "Results")),
    "lesson": KindSpec("L", "lessons",
                       ("Symptom", "Cause", "Fix", "How to detect early"), ("Symptom",)),
    "entity": KindSpec("", "entities", ("Description",), ("Description",)),
    # session journals: written by the observer, never proposed/exported/in AGENTS.md
    "journal": KindSpec("J", "journal", ("Goal", "Work done", "Runs & results", "Files & parts touched",
                                         "Open questions", "Not proposed"), ("Goal", "Work done")),
}
# facts: short dated statements the observer extracts from sessions when [observer] facts is on;
# like journals, written automatically and never proposed, exported or put in AGENTS.md
KINDS["fact"] = KindSpec("F", "facts", ("Fact", "Source"), ("Fact",))
AUTO_KINDS = ("journal", "fact")     # written by the observer, not reviewed
FOLDER_KIND = {spec.folder: kind for kind, spec in KINDS.items()}
SCHEMA = 4          # front-matter schema written by this version (see migrate.py)


class SchemaError(RuntimeError):
    pass


class ReadOnlyVault(PermissionError):
    pass


def register_kind(name: str, spec: KindSpec) -> None:
    """Add a kind contributed by a domain pack (data only)."""
    KINDS[name] = spec
    FOLDER_KIND[spec.folder] = name
STATUSES = ("proposed", "accepted", "superseded", "deprecated")
RELATIONS = ("applies_to", "depends_on", "verified_by", "supersedes", "caused_by",
             "fixed_by", "derived_from", "contradicts", "related")
DEFAULT_ENTITY_TYPES = ("part", "model_file", "load_case", "material", "component", "source_doc")

# Written in this order; keys in OPTIONAL_KEYS are omitted when empty so v0.1
# files keep their shape when re-saved.
META_KEYS = ("id", "kind", "title", "status", "tags", "created", "updated",
             "supersedes", "superseded_by", "entity_type", "aliases", "attrs",
             "links", "evidence", "signatures", "quantities",
             "valid_from", "valid_until", "applies_to_revision", "level", "origin", "origin_model",
             "exportable", "schema")
OPTIONAL_KEYS = {"supersedes", "superseded_by", "entity_type", "aliases", "attrs",
                 "links", "evidence", "signatures", "quantities",
                 "valid_from", "valid_until", "applies_to_revision", "level", "origin", "origin_model", "schema"}

_FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?(.*)\Z", re.S)
ID_RE = re.compile(r"^((?:[A-Z][A-Z0-9]{1,7}:)?G?[A-Z]{1,2}-\d{3,})", re.I)
NS_SEP = ":"        # shared-vault namespace separator: ENG:P-0012
WIKILINK = re.compile(r"\[\[([^\]|#\n]+)(?:#[^\]|\n]*)?(?:\|([^\]\n]+))?\]\]")
LINKS_HEADING = "Links"
LINKS_MARKER = "<!-- generated from front-matter `links`; edit them there or with memory_link -->"
# Only a Links section carrying the marker is ours: the heading, the marker and
# the list lines right after it. Text after the list (and a hand-written
# "## Links" section without the marker) is never touched.
_GEN_LINKS = re.compile(r"^##[ \t]+Links[ \t]*\r?\n(?:[ \t]*\r?\n)*" + re.escape(LINKS_MARKER)
                        + r"[ \t]*(?:\r?\n|\Z)(?:[ \t]*-[ \t].*(?:\r?\n|\Z))*", re.M)
GITIGNORE = ".cache/\n.lock\n"
# Lines every vault's .gitignore must contain (appended to existing files too).
# .inbox holds raw transcripts: never commit it.
GITIGNORE_LINES = (".cache/", ".lock", "*.lock", ".inbox/", "observer/paused", "proposals/.lock")


def ensure_gitignore(base: Path) -> None:
    gi = base / ".gitignore"
    try:
        have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    except OSError:
        return
    missing = [ln for ln in GITIGNORE_LINES if ln not in have]
    if missing:
        base.mkdir(parents=True, exist_ok=True)
        text = "\n".join(have + missing).strip() + "\n"
        gi.write_text(text, encoding="utf-8", newline="\n")


def now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def today() -> str:
    return _dt.date.today().isoformat()


def slugify(text: str, maxlen: int = 48) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s[:maxlen].rstrip("-") or "entry"


def entity_id(etype: str, name: str) -> str:
    return f"{slugify(etype, 24).replace('-', '_')}-{slugify(name, 60)}"


@dataclass
class Entry:
    id: str
    kind: str
    title: str
    status: str = "accepted"
    tags: list[str] = field(default_factory=list)
    created: str = ""
    updated: str = ""
    supersedes: str = ""
    superseded_by: str = ""
    body: str = ""
    links: list[dict] = field(default_factory=list)       # [{"rel","to","note"?,"status"?}]
    evidence: list[dict] = field(default_factory=list)    # [{"path","sha256","size","mode","recorded"}]
    signatures: list[str] = field(default_factory=list)   # lesson error signatures
    quantities: list[dict] = field(default_factory=list)  # verification numbers
    exportable: bool = True
    valid_from: str = ""            # date the entry became valid (defaults to created)
    valid_until: str = ""           # set on supersede/deprecate
    applies_to_revision: dict = field(default_factory=dict)   # {"part-x": "C", "solver": "Abaqus 2024"}
    level: str = ""                 # classification; "" = the project default
    origin: str = ""                # manual | observer:<session> | extract:<doc#page> | consolidation | …
    origin_model: str = ""          # model that wrote LLM-originated text
    schema: int = 0                 # 0 = written before v0.4
    entity_type: str = ""
    aliases: list[str] = field(default_factory=list)
    attrs: dict = field(default_factory=dict)
    scope: str = "project"          # "project", "global" or "shared:<NS>"; not stored in file
    vault: str = ""                 # shared-vault namespace (ids are shown as NS:ID); not stored
    path: Path | None = None

    # ---- serialisation ------------------------------------------------
    def to_markdown(self, stem_of=None) -> str:
        """stem_of(id) -> file stem, used to render the Links section with
        Obsidian-resolvable wikilinks. Without it, the bare id is used."""
        lines = ["---"]
        for k in META_KEYS:
            v = getattr(self, k)
            if k in OPTIONAL_KEYS and not v:
                continue
            if k == "exportable" and v is True:
                continue
            lines.append(f"{k}: {json.dumps(v, ensure_ascii=False)}")
        lines.append("---")
        body = strip_links(self.body).strip()
        if self.links:
            body += ("\n\n" if body else "") + render_links_section(self.links, stem_of)
        return "\n".join(lines) + f"\n\n# {self.title}\n\n{body}\n"

    # ---- body helpers ---------------------------------------------------
    def section(self, name: str) -> str:
        return get_section(self.body, name)

    def summary(self, limit: int = 220) -> str:
        spec = KINDS.get(self.kind)
        text = ""
        for name in (spec.summary_from if spec else ()) + ("Decision", "Rule"):
            text = self.section(name)
            if text:
                break
        if not text:
            text = re.sub(r"^#.*$", "", strip_links(self.body), flags=re.M).strip()
        text = " ".join(text.split())
        first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
        return first if len(first) <= limit else first[: limit - 1] + "…"

    def body_wikilinks(self) -> list[tuple[str, str]]:
        """(target, label) for every [[wikilink]] in the body outside the
        generated Links section."""
        text = strip_links(self.body)
        return [(m.group(1).strip(), (m.group(2) or "").strip()) for m in WIKILINK.finditer(text)]

    @property
    def active(self) -> bool:
        return self.status == "accepted"

    @property
    def stem(self) -> str:
        return self.path.stem if self.path else self.id


def strip_links(body: str) -> str:
    """Remove the generated Links block (see LINKS_MARKER)."""
    return re.sub(r"\n{3,}", "\n\n", _GEN_LINKS.sub("", body)).strip()


def get_section(body: str, name: str) -> str:
    m = re.search(rf"^##\s+{re.escape(name)}\s*\n(.*?)(?=^##\s|\Z)", body, re.S | re.M | re.I)
    return m.group(1).strip() if m else ""


def strip_section(body: str, name: str) -> str:
    return re.sub(rf"^##\s+{re.escape(name)}\s*\n.*?(?=^##\s|\Z)", "", body,
                  flags=re.S | re.M | re.I).rstrip()


def set_section(body: str, name: str, text: str) -> str:
    """Replace (or append) one '## name' section."""
    new = f"## {name}\n\n{text.strip()}\n\n"
    pat = re.compile(rf"^##\s+{re.escape(name)}\s*\n.*?(?=^##\s|\Z)", re.S | re.M | re.I)
    if pat.search(body):
        return pat.sub(lambda _: new, body, count=1).rstrip()
    return (body.rstrip() + "\n\n" + new).strip()


def render_links_section(links: list[dict], stem_of=None) -> str:
    out = [f"## {LINKS_HEADING}", "", LINKS_MARKER]
    for ln in links:
        to = str(ln.get("to", ""))
        stem = stem_of(to) if stem_of else None
        target = f"[[{stem}|{to}]]" if stem and stem != to else f"[[{to}]]"
        extra = ""
        if ln.get("status") == "proposed":
            extra += " _(proposed)_"
        if ln.get("note"):
            extra += f" — {ln['note']}"
        out.append(f"- {ln.get('rel', 'related')} {target}{extra}")
    return "\n".join(out)


# ---- front-matter parsing -----------------------------------------------
def _scalar(v: str):
    v = v.strip()
    if not v:
        return ""
    try:
        return json.loads(v)
    except (ValueError, TypeError):
        pass
    if v in ("true", "True"):
        return True
    if v in ("false", "False"):
        return False
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    if v.startswith("[") and v.endswith("]"):   # tolerate `[a, b]`
        return [t.strip(" '\"") for t in v[1:-1].split(",") if t.strip()]
    return v


def parse_front(text: str) -> dict:
    """JSON-per-line header, plus the YAML subset Obsidian writes:
    `key:` followed by `  - item` lines, where an item may be `k: v` pairs."""
    meta: dict = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip() or line.lstrip().startswith("#") or line[:1].isspace() or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        if v.strip():
            meta[k] = _scalar(v)
            continue
        items: list = []
        while i < len(lines) and (lines[i][:1].isspace() or lines[i].startswith("-")) and lines[i].strip():
            s = lines[i].strip()
            i += 1
            if s.startswith("- ") or s == "-":
                s = s[1:].strip()
                m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", s)
                if m and not s.startswith(("http:", "https:")):
                    items.append({m.group(1): _scalar(m.group(2))})
                else:
                    items.append(_scalar(s))
            elif items and isinstance(items[-1], dict):
                m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", s)
                if m:
                    items[-1][m.group(1)] = _scalar(m.group(2))
        meta[k] = items
    return meta


def _str_list(v) -> list[str]:
    if not v:
        return []
    if isinstance(v, str):
        v = [t.strip(" '\"") for t in v.strip("[]").split(",")]
    return [str(t) for t in v if str(t).strip()]


def _dict_list(v) -> list[dict]:
    return [d for d in (v or []) if isinstance(d, dict)] if isinstance(v, list) else []


def _kind_from_path(path: Path) -> str:
    for part in reversed(path.parts[:-1]):
        if part in FOLDER_KIND:
            return FOLDER_KIND[part]
    return "practice"


def parse(path: Path) -> Entry | None:
    text = path.read_text(encoding="utf-8")
    m = _FRONT.match(text)
    if not m:
        return None
    meta = parse_front(m.group(1))
    body = m.group(2).lstrip()
    if body.startswith("# "):
        body = body.split("\n", 1)[1] if "\n" in body else ""
    kind = str(meta.get("kind") or _kind_from_path(path))
    if kind == "entity":
        default_id = path.stem
    else:
        mid = ID_RE.match(path.stem)
        default_id = mid.group(1).upper() if mid else path.stem
    etype = str(meta.get("entity_type") or (path.parent.name if kind == "entity" else ""))
    exportable = meta.get("exportable", True)
    links = []
    for ln in _dict_list(meta.get("links")):
        if ln.get("to"):
            ln = {k: v for k, v in ln.items() if v not in (None, "")}
            ln["rel"] = str(ln.get("rel") or "related")
            ln["to"] = str(ln["to"]).strip("[]")
            links.append(ln)
    attrs = meta.get("attrs")
    rev = meta.get("applies_to_revision")
    try:
        schema = int(meta.get("schema") or 0)
    except (TypeError, ValueError):
        schema = 0
    return Entry(
        id=str(meta.get("id") or default_id),
        kind=kind,
        title=str(meta.get("title") or path.stem),
        status=str(meta.get("status") or "accepted"),
        tags=_str_list(meta.get("tags")),
        created=str(meta.get("created") or ""),
        updated=str(meta.get("updated") or ""),
        supersedes=str(meta.get("supersedes") or ""),
        superseded_by=str(meta.get("superseded_by") or ""),
        body=body.strip(),
        links=links,
        evidence=_dict_list(meta.get("evidence")),
        signatures=_str_list(meta.get("signatures")),
        quantities=_dict_list(meta.get("quantities")),
        exportable=exportable not in (False, "false", "no", 0),
        valid_from=str(meta.get("valid_from") or ""),
        valid_until=str(meta.get("valid_until") or ""),
        applies_to_revision={str(k): str(v) for k, v in rev.items()} if isinstance(rev, dict) else {},
        level=str(meta.get("level") or ""),
        origin=str(meta.get("origin") or ""),
        origin_model=str(meta.get("origin_model") or ""),
        schema=schema,
        entity_type=etype,
        aliases=_str_list(meta.get("aliases")),
        attrs=attrs if isinstance(attrs, dict) else {},
        path=path,
    )


@contextmanager
def _locked(d: Path, timeout: float = 10.0):
    """Cross-process lock (works on Windows) so parallel subagents don't
    hand out the same id."""
    lock = d / ".lock"
    start = time.monotonic()
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            if time.monotonic() - start > timeout:  # stale lock from a crash
                try:
                    lock.unlink()
                except FileNotFoundError:
                    pass
                start = time.monotonic()
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


def _walk_md(d: Path):
    """All *.md under d (recursive), skipping dot-dirs such as .obsidian."""
    if not d.is_dir():
        return
    stack = [d]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for de in it:
                    if de.name.startswith("."):
                        continue
                    if de.is_dir(follow_symlinks=False):
                        stack.append(Path(de.path))
                    elif de.name.endswith(".md"):
                        st = de.stat()
                        yield Path(de.path), (st.st_mtime_ns, st.st_size)
        except OSError:
            continue


@dataclass
class SharedVault:
    """A team vault: a git repo cloned locally whose root holds decisions/, practices/ …"""
    path: Path
    ns: str                                   # namespace: ENG:P-0012
    writable: bool = False
    levels: tuple[str, ...] = ()             # allowed classification levels ("" = all)
    sync: str = "manual"                      # manual | auto (fetch + fast-forward)
    merge_request: bool = False               # push with GitLab merge-request push options
    reviewers: tuple[str, ...] = ()


def _ns(raw: str, ns: str) -> str:
    raw = str(raw)
    return raw if (not raw or NS_SEP in raw) else f"{ns}{NS_SEP}{raw}"


def _strip_ns(raw: str, ns: str) -> str:
    raw = str(raw)
    pre = f"{ns}{NS_SEP}"
    return raw[len(pre):] if raw.upper().startswith(pre.upper()) else raw


def namespaced(e: Entry, ns: str) -> Entry:
    e.vault = ns
    e.id = _ns(e.id, ns)
    e.supersedes = _ns(e.supersedes, ns) if e.supersedes else ""
    e.superseded_by = _ns(e.superseded_by, ns) if e.superseded_by else ""
    e.links = [dict(ln, to=_ns(ln.get("to", ""), ns)) for ln in e.links]
    return e


class Store:
    def __init__(self, project_root: Path, global_root: Path | None = None):
        self.project_root = project_root
        self.mem_dir = project_root / ".agent-memory"
        self.global_dir = global_root
        self.shared: list[SharedVault] = []
        self.default_level = "internal"
        self.redact = True       # [security] redact: secrets in text fields are replaced on write
        self._cache: dict[Path, tuple[tuple[int, int], Entry | None]] = {}
        self.version = 0     # bumped on every write through this Store

    # ---- reading -------------------------------------------------------
    def _bases(self):
        yield self.mem_dir, "project"
        if self.global_dir:
            yield self.global_dir, "global"
        for sv in self.shared:
            yield sv.path, f"shared:{sv.ns}"

    def vault(self, scope_or_ns: str) -> SharedVault | None:
        ns = scope_or_ns.split(":", 1)[1] if scope_or_ns.startswith("shared:") else scope_or_ns
        return next((v for v in self.shared if v.ns.upper() == ns.upper()), None)

    def files(self):
        """(path, (mtime_ns, size), scope) for every entry file."""
        for base, scope in self._bases():
            for spec in list(KINDS.values()):
                for p, sig in _walk_md(base / spec.folder):
                    yield p, sig, scope

    def signature(self) -> tuple:
        """Cheap change detector for derived indexes (stat walk only)."""
        return tuple(sorted((str(p), sig) for p, sig, _ in self.files()))

    def all(self) -> list[Entry]:
        out: list[Entry] = []
        seen: set[Path] = set()
        for p, sig, scope in sorted(self.files(), key=lambda t: str(t[0])):
            seen.add(p)
            hit = self._cache.get(p)
            if hit and hit[0] == sig:
                e = hit[1]
            else:
                try:
                    e = parse(p)
                except (OSError, UnicodeDecodeError):
                    e = None
                if e is not None and scope.startswith("shared:"):
                    sv = self.vault(scope)
                    if sv and sv.levels and (e.level or self.default_level) not in sv.levels:
                        e = None                  # above the level this vault may hold here
                    elif sv:
                        namespaced(e, sv.ns)
                self._cache[p] = (sig, e)
            if e:
                e.scope = scope
                out.append(e)
        for p in list(self._cache):
            if p not in seen:
                del self._cache[p]
        return out

    def get(self, entry_id: str) -> Entry | None:
        want = entry_id.strip().strip("[]").split("|")[0]
        es = self.all()
        exact = next((e for e in es if e.id.upper() == want.upper()), None)
        if exact:
            return exact
        m = ID_RE.match(want)
        if m:
            return next((e for e in es if e.id.upper() == m.group(1).upper()), None)
        return next((e for e in es if e.stem == want), None)

    def stem_map(self) -> dict[str, str]:
        return {e.id: e.stem for e in self.all()}

    # ---- writing -------------------------------------------------------
    def _base(self, scope: str) -> Path:
        if scope.startswith("shared:"):
            sv = self.vault(scope)
            if sv is None:
                raise ValueError(f"unknown shared vault {scope.split(':', 1)[1]!r}")
            if not sv.writable:
                raise ReadOnlyVault(f"shared vault {sv.ns} is read-only (writable = false)")
            return sv.path
        base = self.global_dir if scope == "global" else self.mem_dir
        if base is None:
            raise ValueError("global memory is disabled (MEMORY_GLOBAL_DIR is empty)")
        return base

    def _dir(self, kind: str, scope: str, entity_type: str = "") -> Path:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {list(KINDS)}")
        base = self._base(scope)
        d = base / KINDS[kind].folder
        if kind == "entity":
            d = d / entity_type
        d.mkdir(parents=True, exist_ok=True)
        ensure_gitignore(base)
        return d

    def _write(self, e: Entry) -> None:
        if e.schema > SCHEMA:
            raise SchemaError(f"{e.id} has schema {e.schema}; this FieldBook writes schema {SCHEMA}. "
                              "Upgrade FieldBook before editing it.")
        if e.vault:
            sv = self.vault(e.vault)
            if sv is None or not sv.writable:
                raise ReadOnlyVault(f"shared vault {e.vault} is read-only")
        if self.redact:
            from . import redact as _redact
            _redact.entry(e)
        self.version += 1
        stems = self.stem_map()
        stems[e.id] = e.stem
        if e.vault:   # files inside a shared vault never carry their own namespace
            import copy
            out = copy.copy(e)
            out.id = _strip_ns(e.id, e.vault)
            out.supersedes = _strip_ns(e.supersedes, e.vault)
            out.superseded_by = _strip_ns(e.superseded_by, e.vault)
            out.links = [dict(ln, to=_strip_ns(ln.get("to", ""), e.vault)) for ln in e.links]
            stems = {_strip_ns(k, e.vault): v for k, v in stems.items()}
            text = out.to_markdown(stems.get)
        else:
            text = e.to_markdown(stems.get)
        e.path.write_text(text, encoding="utf-8", newline="\n")

    def create(self, kind: str, title: str, body: str, tags=None,
               status: str = "accepted", scope: str = "project",
               supersedes: str = "", **extra) -> Entry:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        if kind == "entity":
            raise ValueError("use create_entity for entities")
        d = self._dir(kind, scope)
        prefix = ("G" if scope == "global" else "") + KINDS[kind].prefix
        num_re = re.compile(rf"^{prefix}-(\d+)")
        sv = self.vault(scope) if scope.startswith("shared:") else None
        with _locked(d):
            nums = [int(m.group(1)) for p in d.glob(f"{prefix}-*.md") if (m := num_re.match(p.name))]
            eid = f"{prefix}-{(max(nums) if nums else 0) + 1:04d}"
            ts = now()
            extra.setdefault("schema", SCHEMA)
            extra.setdefault("valid_from", ts[:10])
            e = Entry(id=eid, kind=kind, title=title.strip(), status=status,
                      tags=[t.strip().lower() for t in (tags or []) if t.strip()],
                      created=ts, updated=ts, supersedes=supersedes, body=body,
                      scope=scope, **extra)
            e.path = d / f"{eid}-{slugify(title)}.md"
            if sv:
                namespaced(e, sv.ns)
                e.supersedes = supersedes
            self._write(e)
        if supersedes:
            old = self.get(supersedes)
            if old:
                old.status, old.superseded_by = "superseded", e.id
                if not old.valid_until:
                    old.valid_until = e.valid_from
                self.save(old)
        return e

    def create_entity(self, etype: str, name: str, aliases=None, attrs=None,
                      body: str = "", status: str = "accepted", tags=None, **extra) -> Entry:
        d = self._dir("entity", "project", etype)
        eid = entity_id(etype, name)
        with _locked(d):
            path = d / f"{eid}.md"
            n = 2
            while path.exists():   # same slug, different name: keep both, never rename
                path = d / f"{eid}-{n}.md"
                n += 1
            ts = now()
            extra.setdefault("schema", SCHEMA)
            e = Entry(id=path.stem, kind="entity", title=name.strip(), status=status,
                      tags=[t.strip().lower() for t in (tags or []) if t.strip()],
                      created=ts, updated=ts, body=body, entity_type=etype,
                      aliases=[a.strip() for a in (aliases or []) if a.strip()],
                      attrs=dict(attrs or {}), path=path, **extra)
            self._write(e)
        return e

    def save(self, e: Entry) -> None:
        if not e.path:
            raise ValueError("entry has no path")
        e.updated = now()
        self._write(e)

    def delete(self, e: Entry) -> None:
        if e.vault:
            sv = self.vault(e.vault)
            if sv is None or not sv.writable:
                raise ReadOnlyVault(f"shared vault {e.vault} is read-only")
        if e.path:
            e.path.unlink(missing_ok=True)
            self._cache.pop(e.path, None)
            self.version += 1
