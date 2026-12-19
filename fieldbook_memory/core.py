"""Operations shared by the MCP server, the CLI and the daemon."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import agents_md, config, evidence, export, lessons, retrieval, temporal
from .graph import GraphCache
from .llm import LLM
from .observer.inbox import Inbox
from .observer.proposals import ProposalStore
from .usage import UsageLog
from .search import EmbedIndex, search, title_overlap
from .store import (KINDS, RELATIONS, STATUSES, Entry, Store, get_section, now,
                    set_section, slugify, today)


def project_root() -> Path:
    env = os.environ.get("MEMORY_PROJECT_DIR")
    if env:
        return Path(env).expanduser().resolve()
    cwd = Path.cwd().resolve()
    for p in (cwd, *cwd.parents):
        if (p / ".agent-memory").is_dir() or (p / ".git").exists():
            return p
    return cwd


def global_root() -> Path | None:
    v = os.environ.get("MEMORY_GLOBAL_DIR")
    if v is not None and not v.strip():
        return None  # explicitly disabled
    return Path(v).expanduser() if v else Path.home() / ".agent-memory-global"


class Memory:
    def __init__(self, root: Path | None = None):
        self.root = root or project_root()
        self.store = Store(self.root, global_root())
        self.graphs = GraphCache(self.store)
        self.proposals = ProposalStore(self.store.mem_dir)
        self.inbox = Inbox(self.store.mem_dir)
        from .forget import Tombstones
        self.tombstones = Tombstones(self.store.mem_dir)
        self.usage = UsageLog(self.store.mem_dir)
        self._cfg_sig = None
        self._cfg = None
        self._stale = None
        self._llm = None
        self._llm_fixed = False
        _ = self.cfg           # load packs now: they register kinds the store must read

    # ---- derived state (cached, refreshed on file change) ----------------
    @property
    def cfg(self) -> config.ProjectConfig:
        p = self.store.mem_dir / "project.toml"
        try:
            st = p.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        if self._cfg is None or sig != self._cfg_sig:
            self._cfg = config.load(self.store.mem_dir)
            self._cfg_sig = sig
            self._stale = evidence.StaleChecker(self.root, self._cfg)
            self._stale.revision = lambda e: temporal.revision_flag(e, self.graph, self._cfg)
            if not self._llm_fixed:
                self._llm = None          # [models.*] may have changed
            self.store.shared = list(self._cfg.shared)
            self.store.default_level = self._cfg.classification.default
            self.store.redact = self._cfg.redact
        return self._cfg

    @property
    def packs(self):
        return self.cfg.pack_set

    @property
    def llm(self) -> LLM:
        """The 'draft' model (AGENTS.md drafting) plus the 'embed' endpoint."""
        if self._llm is None:
            self._llm = LLM.for_task("draft", self.cfg.models)
        return self._llm

    @llm.setter
    def llm(self, value) -> None:
        self._llm, self._llm_fixed = value, True

    def llm_for(self, task: str) -> LLM:
        return LLM.for_task(task, self.cfg.models)

    @property
    def stale(self) -> evidence.StaleChecker:
        _ = self.cfg
        return self._stale

    @property
    def graph(self):
        return self.graphs.get()

    def _embed_index(self):
        """API embeddings, the local model, or None: see embed_local.provider."""
        from . import embed_local
        mode = embed_local.provider(self.cfg)
        if mode == "none":
            return None
        if mode in ("api", "auto") and self.llm.can_embed:
            return EmbedIndex(self.store.mem_dir / ".cache" / "index.sqlite", self.llm)
        if mode in ("local", "auto"):
            try:
                return embed_local.index_for(self)
            except embed_local.ModelMissing:
                return None
        return None

    def _cache_file(self, name: str) -> Path:
        d = self.store.mem_dir / ".cache"
        d.mkdir(parents=True, exist_ok=True)
        return d / name

    # ---- formatting ----------------------------------------------------
    def fmt(self, e: Entry, full: bool = False) -> str:
        flags = e.kind + (f":{e.entity_type}" if e.entity_type else "") + ", " + e.status \
            + (", global" if e.scope == "global" else "") + ("" if e.exportable else ", not exportable") \
            + (f", {e.level}" if e.level else "")
        head = f"**{e.id}** [{flags}] {e.title}"
        if e.tags:
            head += f"  (tags: {', '.join(e.tags)})"
        if e.superseded_by:
            head += f"  → superseded by {e.superseded_by}"
        flag = self.stale.flag(e)
        if flag:
            head += f"  {flag}"
        if not full:
            return f"{head}\n  {e.summary()}"
        meta = [f"file: {e.path}", f"created: {e.created}  updated: {e.updated}"]
        if e.origin or e.origin_model:
            meta.append(f"origin: {e.origin or 'manual'}" + (f"  model: {e.origin_model}" if e.origin_model else ""))
        if e.valid_from or e.valid_until:
            meta.append(f"valid: {e.valid_from[:10] or '…'} → {e.valid_until[:10] or 'now'}")
        if e.applies_to_revision:
            meta.append("applies to revision: " + json.dumps(e.applies_to_revision, ensure_ascii=False))
        if e.kind != "entity" and e.status != "proposed":
            from . import confidence
            meta.append(confidence.explain(e, self.graph))
        if e.aliases:
            meta.append(f"aliases: {', '.join(e.aliases)}")
        if e.attrs:
            meta.append("attrs: " + json.dumps(e.attrs, ensure_ascii=False))
        if e.signatures:
            meta.append("signatures: " + "; ".join(e.signatures))
        for q in e.quantities:
            meta.append("quantity: " + json.dumps(q, ensure_ascii=False))
        if e.evidence:
            for ev in e.evidence:
                state = self.stale.item_state(ev)
                meta.append(f"evidence: {ev.get('path')} [{state}] recorded {str(ev.get('recorded', ''))[:10]}")
        g = self.graph
        rels = [f"  {edge.rel} → {nb}" if d == "out" else f"  {nb} —{edge.rel}→ this"
                for edge, nb, d in g.edges(e.id)]
        if rels:
            meta.append("links:\n" + "\n".join(rels))
        return f"{head}\n" + "\n".join(meta) + f"\n\n{e.body}"

    # ---- queries -------------------------------------------------------
    def search(self, query: str, kind: str = "any", include_inactive: bool = False,
               limit: int = 8, as_of: str = "") -> str:
        """as_of=YYYY-MM-DD: only entries valid on that date (superseded ones included
        if they were current then)."""
        entries = [e for e in self.store.all()
                   if (e.kind == kind if kind not in ("any", "", None) else e.kind != "journal")
                   and (include_inactive or e.status in ("accepted", "proposed") or as_of)]
        if as_of:
            entries = temporal.entries_as_of(entries, as_of[:10])
        hits, note = search(query, entries, limit=limit, embed_index=self._embed_index())
        if not hits:
            return f"No memory entries match {query!r}." + (f" {note}" if note else "")
        body = "\n".join(self.fmt(e) for e, _ in hits)
        return body + (f"\n{note}" if note else "")

    def list(self, kind: str = "any", status: str = "accepted") -> str:
        es = [e for e in self.store.all()
              if (e.kind == kind if kind not in ("any", "") else e.kind != "journal")
              and (status in ("any", "") or e.status == status)]
        if not es:
            return "No entries."
        return "\n".join(self.fmt(e) for e in es)

    def get(self, entry_id: str) -> str:
        e = self.store.get(entry_id)
        return self.fmt(e, full=True) if e else f"No entry {entry_id}."

    def neighbors(self, entry_id: str, depth: int = 1, rels=None) -> str:
        g = self.graph
        nid = g.resolve(entry_id)
        if not nid:
            return f"No entry {entry_id}."
        bad = [r for r in (rels or []) if r not in RELATIONS]
        if bad:
            return f"Unknown relation(s) {bad}; allowed: {', '.join(RELATIONS)}."
        nbs = g.neighbors(nid, rels or None, max(1, min(int(depth), 4)))
        if not nbs:
            return f"{nid} has no linked entries" + (f" via {rels}" if rels else "") + "."
        lines = [f"Neighbours of {nid} ({g.nodes[nid].title}):"]
        for n in nbs:
            e = g.nodes[n["id"]]
            arrow = f"{n['via']} —{n['rel']}→ {n['id']}" if n["direction"] == "out" \
                else f"{n['id']} —{n['rel']}→ {n['via']}"
            extra = " (proposed link)" if n["proposed"] else ""
            flag = self.stale.flag(e)
            lines.append(f"{'  ' * (n['depth'] - 1)}- [{arrow}]{extra} {e.title} ({e.kind}, {e.status})"
                         + (f" {flag}" if flag else ""))
        return "\n".join(lines)

    # ---- context packs ---------------------------------------------------
    def context_pack(self, query: str, budget_tokens: int | None = None,
                     focus_paths=None, agent: str = "") -> retrieval.Pack:
        r = self.cfg.retrieval
        llm = self._task_llm("rerank") if r.reranker == "llm" else None
        plan_llm = self._task_llm("plan") if r.llm_planner else None
        dec_llm = self._task_llm("plan") if getattr(r, "decompose", False) else None
        return retrieval.context_pack(query, self.graph, self.cfg, self.stale, budget_tokens,
                                      focus_paths or [], self.root, self._embed_index(),
                                      agent=agent, usage=self.usage, llm=llm, plan_llm=plan_llm,
                                      decompose_llm=dec_llm)

    def vault_tokens(self) -> int:
        """Estimated tokens to paste every accepted entry (cached per graph build)."""
        g = self.graph
        v = getattr(g, "_vault_tokens", None)
        if v is None:
            from .search import doc_text
            v = sum((len(doc_text(e)) + 3) // 4 for e in g.nodes.values()
                    if e.status == "accepted" and e.kind not in ("entity", "journal", "fact"))
            try:
                g._vault_tokens = v
            except AttributeError:
                pass
        return v

    def log_pack(self, pack, agent: str, query: str) -> None:
        try:
            n = sum(1 for i in pack.ids if i in self.graph.nodes and self.graph.nodes[i].kind != "entity")
            self.usage.pack(agent, query, pack.tokens, n, self.vault_tokens())
        except Exception:
            pass                          # accounting must never break a pack

    def why(self, entry_id: str, query: str, agent: str = "", focus_paths=None) -> str:
        """Why an entry is, or is not, in the pack for this query."""
        pack = self.context_pack(query, None, focus_paths or [], agent=agent)
        profile = self.cfg.profile(agent) if agent else None
        return retrieval.why(entry_id, pack, self.graph, self.cfg, profile)

    def ask(self, question: str, as_of: str = "", max_sources: int = 12, as_dict: bool = False):
        from . import ask as _ask
        r = _ask.ask(self, question, as_of, max_sources)
        return r if as_dict else _ask.render(r)

    def _task_llm(self, task: str):
        """A cached per-task client (rerank/plan run on every context call)."""
        cache = self.__dict__.setdefault("_task_llms", {})
        if task not in cache:
            cache[task] = self.llm_for(task)
        return cache[task]

    # ---- writes --------------------------------------------------------
    def _duplicate_of(self, kind: str, title: str) -> Entry | None:
        best, score = None, 0.0
        for e in self.store.all():
            if e.kind == kind and e.status in ("accepted", "proposed"):
                s = title_overlap(title, e.title)
                if s > score:
                    best, score = e, s
        return best if score >= 0.6 else None

    def _after_write(self, e: Entry) -> str:
        msg = f"Saved {e.id} → {e.path}"
        if e.status != "accepted":
            return msg + f" (status {e.status}; promote with memory_set_status)."
        if os.environ.get("MEMORY_AUTO_SYNC_AGENTS", "") in ("1", "true", "yes") \
                and (self.root / "AGENTS.md").exists():
            report, changed = agents_md.update(self.root, self._agents_entries(), self.llm,
                                               mode="block", write=True, **self._agents_kw())
            if changed:
                msg += "\nAGENTS.md memory block refreshed."
        else:
            info = agents_md.check(self.root, self._agents_entries(), **self._agents_kw())
            if info["recommendation"] in ("sync", "create"):
                msg += "\nAGENTS.md is now behind memory — run agents_md_update when convenient."
        return msg

    def _agents_entries(self) -> list[Entry]:
        """Entries AGENTS.md may show ([classification] max_level_for.agents_md)."""
        cl = self.cfg.classification
        return [e for e in self.store.all() if cl.allows(e.level, "agents_md")]

    def _agents_kw(self) -> dict:
        return {"cfg": self.cfg, "stale": self.stale}

    def _build_links(self, src_status: str, links=None, **by_rel) -> tuple[list[dict], list[str]]:
        """Validate links given as [{"rel","to","note"}] and/or rel=[targets]."""
        out, errs = [], []
        items = [dict(x) for x in (links or []) if isinstance(x, dict)]
        for rel, targets in by_rel.items():
            for t in targets or []:
                if t:
                    items.append({"rel": rel, "to": t})
        g = self.graph
        for ln in items:
            rel = str(ln.get("rel") or "related")
            if rel not in RELATIONS:
                errs.append(f"unknown relation {rel!r}")
                continue
            tid = g.resolve(str(ln.get("to", "")))
            if not tid:
                errs.append(f"unknown link target {ln.get('to')!r} (create entities with memory_entity_upsert first)")
                continue
            item = {"rel": rel, "to": tid}
            if ln.get("note"):
                item["note"] = str(ln["note"])
            if src_status != "accepted" or g.nodes[tid].status != "accepted":
                item["status"] = "proposed"
            if not any(x["rel"] == rel and x["to"] == tid for x in out):
                out.append(item)
        return out, errs

    def _record(self, kind: str, title: str, sections, tags=None, status: str = "accepted",
                supersedes: str = "", force: bool = False, links=None, scope: str = "project",
                **extra) -> str:
        if status not in STATUSES:
            return f"status must be one of {STATUSES}."
        if kind not in self.packs.kinds:
            return (f"Not saved: kind {kind!r} is not enabled for this project (packs: "
                    f"{', '.join(self.packs.names)}). Add a pack that provides it to `packs` in project.toml.")
        extra.setdefault("origin", "manual")
        lv = str(extra.get("level") or "")
        if scope == "global" and lv and not self.cfg.classification.allows(lv, "global_vault"):
            return (f"Not saved: a {lv} entry cannot go to the global vault "
                    f"(max {self.cfg.classification.max_level_for.get('global_vault')}).")
        if links and "applies_to_revision" not in extra:
            pins = temporal.pins(self.graph, self.cfg, kind, links)
            if pins:
                extra["applies_to_revision"] = pins
        elif kind in temporal.PIN_SOLVER_KINDS and self.cfg.constants.get("solver"):
            extra.setdefault("applies_to_revision", {"solver": self.cfg.constants["solver"]})
        if not force and not supersedes:
            dup = self._duplicate_of(kind, title)
            if dup:
                return (f"Not saved: looks like a duplicate of {dup.id} ({dup.title}). "
                        "Use supersedes=<id> to replace it, or force=true to keep both.")
        if supersedes and not self.store.get(supersedes):
            return f"Not saved: supersedes={supersedes} does not exist."
        body = _sections(sections)
        e = self.store.create(kind, title, body, tags, status, scope, supersedes,
                              links=links or [], **extra)
        return self._after_write(e)

    def record_decision(self, title: str, decision: str, context: str = "",
                        rationale: str = "", alternatives: str = "", consequences: str = "",
                        tags=None, supersedes: str = "", status: str = "accepted",
                        force: bool = False, links=None, applies_to=None) -> str:
        lk, errs = self._build_links(status, links, applies_to=applies_to)
        if errs:
            return "Not saved: " + "; ".join(errs)
        return self._record("decision", title,
                            [("Context", context), ("Decision", decision), ("Rationale", rationale),
                             ("Alternatives considered", alternatives), ("Consequences", consequences)],
                            tags, status, supersedes, force, lk)

    def add_practice(self, title: str, rule: str, why: str = "", example: str = "",
                     tags=None, scope: str = "project", status: str = "accepted",
                     force: bool = False, supersedes: str = "") -> str:
        if scope not in ("project", "global"):
            return "scope must be 'project' or 'global'."
        return self._record("practice", title, [("Rule", rule), ("Why", why), ("Example", example)],
                            tags, status, supersedes, force, None, scope)

    def record_assumption(self, title: str, statement: str, applies_to_text: str = "",
                          validity_range: str = "", basis: str = "", tags=None,
                          applies_to=None, links=None, status: str = "accepted",
                          supersedes: str = "", force: bool = False, exportable: bool = True) -> str:
        lk, errs = self._build_links(status, links, applies_to=applies_to)
        if errs:
            return "Not saved: " + "; ".join(errs)
        at = applies_to_text or ", ".join(f"[[{x['to']}]]" for x in lk if x["rel"] == "applies_to")
        return self._record("assumption", title,
                            [("Statement", statement), ("Applies to", at),
                             ("Validity range", validity_range), ("Basis", basis)],
                            tags, status, supersedes, force, lk, exportable=exportable)

    def record_verification(self, title: str, objective: str = "", method: str = "",
                            results: str = "", conclusion: str = "", quantities=None, tags=None,
                            applies_to=None, links=None, status: str = "accepted",
                            supersedes: str = "", force: bool = False, exportable: bool = True) -> str:
        qs = [dict(q) for q in (quantities or []) if isinstance(q, dict)]
        missing = [q.get("name", "?") for q in qs if not str(q.get("unit", "")).strip()]
        lk, errs = self._build_links(status, links, applies_to=applies_to)
        if errs:
            return "Not saved: " + "; ".join(errs)
        msg = self._record("verification", title,
                           [("Objective", objective), ("Method", method), ("Results", results),
                            ("Conclusion", conclusion)],
                           tags, status, supersedes, force, lk, quantities=qs, exportable=exportable)
        if missing and msg.startswith("Saved"):
            msg += f"\nWarning: quantities without a unit: {', '.join(map(str, missing))}."
        return msg

    def record_lesson(self, title: str, symptom: str, cause: str = "", fix: str = "",
                      detect_early: str = "", signatures=None, log_text: str = "",
                      use_last_error: bool = False, applies_to=None, fixed_by=None,
                      caused_by=None, links=None, tags=None, status: str = "accepted",
                      supersedes: str = "", force: bool = False) -> str:
        sigs = [s.strip() for s in (signatures or []) if s and s.strip()]
        if log_text:
            sigs += [m["signature"] for m in self.packs.extract(log_text) if m["severity"] != "WARNING"][:5]
        if use_last_error and not log_text:
            last = self.last_error()
            sigs += last.get("signatures", [])[:5]
        sigs = list(dict.fromkeys(lessons.normalize(s) or s for s in sigs))
        lk, errs = self._build_links(status, links, applies_to=applies_to, fixed_by=fixed_by,
                                     caused_by=caused_by)
        if errs:
            return "Not saved: " + "; ".join(errs)
        tags = list(tags or [])
        solver_tag = self._solver_tag()
        if solver_tag and solver_tag not in tags:
            tags.append(solver_tag)
        msg = self._record("lesson", title,
                           [("Symptom", symptom), ("Cause", cause), ("Fix", fix),
                            ("How to detect early", detect_early)],
                           tags, status, supersedes, force, lk, signatures=sigs)
        if msg.startswith("Saved") and not sigs:
            msg += "\nNote: no error signatures recorded; pass signatures=[…] or log_text so match_error finds it."
        return msg

    def set_status(self, entry_id: str, status: str, superseded_by: str = "") -> str:
        if status not in STATUSES:
            return f"status must be one of {STATUSES}."
        e = self.store.get(entry_id)
        if not e:
            return f"No entry {entry_id}."
        e.status = status
        if superseded_by:
            e.superseded_by = superseded_by
        if status in ("deprecated", "superseded") and not e.valid_until:
            succ = self.store.get(e.superseded_by) if e.superseded_by else None
            e.valid_until = (succ.valid_from if succ and succ.valid_from else temporal.today())
        elif status == "accepted" and e.valid_until and not e.superseded_by:
            e.valid_until = ""          # re-accepted: valid again
        promoted = []
        if status == "accepted":
            # links that were proposed only because this entry was: accept them with it
            g = self.graph
            for ln in e.links:
                t = g.nodes.get(g.resolve(ln.get("to", "")) or "")
                if ln.get("status") == "proposed" and t is not None and t.status == "accepted":
                    ln.pop("status")
                    promoted.append(f"{ln['rel']} {ln['to']}")
        self.store.save(e)
        if status != "accepted":
            return f"{e.id} is now {status}."
        return self._after_write(e) + (f"\nAccepted its links: {', '.join(promoted)}." if promoted else "")

    # ---- graph writes ------------------------------------------------------
    def link(self, from_id: str, rel: str, to_id: str, note: str = "") -> str:
        if rel not in RELATIONS:
            return f"Unknown relation {rel!r}; allowed: {', '.join(RELATIONS)}."
        src, dst = self.store.get(from_id), self.store.get(to_id)
        if not src:
            return f"No entry {from_id}."
        if not dst:
            return f"No entry {to_id} (create entities with memory_entity_upsert first)."
        if src.id == dst.id:
            return "A link needs two different entries."
        if src.scope == "global":
            return f"{src.id} is a global entry; links are stored on project entries only."
        if rel == "supersedes":
            return "Use the supersedes= argument of the record tools (it also updates status)."
        for ln in src.links:
            if ln.get("rel") == rel and ln.get("to") == dst.id:
                return f"Link already exists: {src.id} {rel} {dst.id}."
        item = {"rel": rel, "to": dst.id}
        if note:
            item["note"] = note
        proposed = src.status != "accepted" or dst.status != "accepted"
        if proposed:
            item["status"] = "proposed"
        src.links.append(item)
        self.store.save(src)
        return f"Linked {src.id} {rel} {dst.id}" + (" (proposed: one side is not accepted)." if proposed else ".")

    def link_status(self, from_id: str, rel: str, to_id: str, action: str = "accept") -> str:
        src = self.store.get(from_id)
        dst = self.graph.resolve(to_id) or to_id
        if not src:
            return f"No entry {from_id}."
        for ln in list(src.links):
            if ln.get("rel") == rel and ln.get("to") == dst:
                if action == "accept":
                    ln.pop("status", None)
                elif action in ("reject", "remove"):
                    src.links.remove(ln)
                else:
                    return "action must be accept, reject or remove."
                self.store.save(src)
                return f"{action}ed link {src.id} {rel} {dst}."
        return f"No link {src.id} {rel} {dst}."

    def _entity_match(self, etype: str, name: str, aliases, exclude: str = "", attrs=None) -> Entry | None:
        """Default EntityResolver: name/alias fuzzy match within the type; entities whose
        key attributes (pack `key_attrs`, e.g. a part's revision) differ never match."""
        ps = self.packs
        etype = ps.canonical_type(etype)
        keys = ps.entity_type(etype).key_attrs
        names = [name, *(aliases or [])]
        best, score = None, 0.0
        for e in self.store.all():
            if e.kind != "entity" or ps.canonical_type(e.entity_type) != etype or e.status == "deprecated" \
                    or e.id == exclude:
                continue
            if attrs and any(k in attrs and k in e.attrs and str(attrs[k]) != str(e.attrs[k]) for k in keys):
                continue
            theirs = [e.title, *e.aliases, e.id]
            for a in names:
                al = a.lower().strip()
                for b in theirs:
                    bl = b.lower().strip()
                    if not al or not bl:
                        continue
                    if al == bl:
                        s = 1.0
                    else:
                        ta, tb = set(_ent_tokens(al)), set(_ent_tokens(bl))
                        s = len(ta & tb) / len(ta | tb) if ta and tb else 0.0
                        if s < 0.6 and b in e.aliases and len(al) >= 3 and len(bl) >= 3 \
                                and (al in bl or bl in al):
                            s = 0.6
                    if s > score:
                        best, score = e, s
        return best if score >= 0.6 else None

    def entity_upsert(self, etype: str, name: str, aliases=None, attrs=None,
                      description: str = "", status: str = "accepted") -> str:
        etype = etype.strip()
        allowed = self.cfg.entity_types
        et = self.packs.entity_type(etype)
        if et.ephemeral:
            return (f"Entity type {etype!r} is ephemeral (journal-only) in pack config; "
                    "it is not stored as a knowledge entity.")
        if etype not in allowed and et.name not in allowed:
            return f"Entity type {etype!r} is not allowed; use one of {list(allowed)} (set in project.toml)."
        etype = et.name if et.name in allowed else etype
        if not name.strip():
            return "name is required."
        found = self._entity_match(etype, name, aliases, attrs=attrs)
        if found:
            changed = []
            for a in [name, *(aliases or [])]:
                if a.strip() and a.strip().lower() not in {x.lower() for x in [found.title, *found.aliases]}:
                    found.aliases.append(a.strip())
                    changed.append(f"alias {a.strip()!r}")
            for k, v in (attrs or {}).items():
                if found.attrs.get(k) != v:
                    found.attrs[k] = v
                    changed.append(f"attr {k}")
            if changed:
                self.store.save(found)
            return (f"Existing entity {found.id} ({found.title})" +
                    (f"; added {', '.join(changed)}." if changed else "; nothing changed.") +
                    f"\nLink to it as [[{found.id}]] or with memory_link.")
        e = self.store.create_entity(etype, name, aliases, attrs,
                                     body=_sections([("Description", description)]), status=status,
                                     origin="manual")
        if et.evidence:     # model files, documents: track the file when the name/path is one
            cand = str((attrs or {}).get("path") or name)
            p = evidence.abs_path(self.root, cand)
            if p.is_file():
                e.evidence = [evidence.record(self.root, cand, self.cfg)]
                self.store.save(e)
        return f"Created entity {e.id} → {e.path}"

    def entity_merge(self, keep_id: str, merge_id: str) -> str:
        keep, gone = self.store.get(keep_id), self.store.get(merge_id)
        if not keep or not gone or keep.kind != "entity" or gone.kind != "entity":
            return "Both ids must be existing entities."
        if keep.id == gone.id:
            return "Nothing to merge."
        for a in [gone.title, *gone.aliases]:
            if a.lower() not in {x.lower() for x in [keep.title, *keep.aliases]}:
                keep.aliases.append(a)
        for k, v in gone.attrs.items():
            keep.attrs.setdefault(k, v)
        keep.links += [ln for ln in gone.links
                       if not any(x["rel"] == ln["rel"] and x["to"] == ln["to"] for x in keep.links)
                       and ln["to"] != keep.id]
        self.store.save(keep)
        moved = 0
        for e in self.store.all():
            changed = False
            for ln in e.links:
                if ln.get("to") == gone.id:
                    ln["to"] = keep.id
                    changed = True
            if changed and e.id != gone.id:
                self.store.save(e)
                moved += 1
        gone.status, gone.superseded_by, gone.links = "deprecated", keep.id, []
        self.store.save(gone)
        return f"Merged {gone.id} into {keep.id}; re-pointed links in {moved} entries; {gone.id} deprecated."

    # ---- evidence ------------------------------------------------------------
    def attach_evidence(self, entry_id: str, path: str) -> str:
        e = self.store.get(entry_id)
        if not e:
            return f"No entry {entry_id}."
        try:
            ev = evidence.record(self.root, path, self.cfg)
        except (OSError, FileNotFoundError) as exc:
            return str(exc)
        e.evidence = [x for x in e.evidence if x.get("path") != ev["path"]] + [ev]
        self.store.save(e)
        mode = {"full": "sha256", "partial": "sha256 of first/last 8 MB + size", "path": "path and size only"}
        return f"Attached {ev['path']} to {e.id} ({mode[ev['mode']]})."

    def reverify(self, entry_id: str, note: str = "") -> str:
        e = self.store.get(entry_id)
        if not e:
            return f"No entry {entry_id}."
        if not e.evidence:
            return f"{e.id} has no evidence to re-hash."
        new, missing = [], []
        for ev in e.evidence:
            try:
                new.append(evidence.record(self.root, ev["path"], self.cfg))
            except (OSError, FileNotFoundError):
                missing.append(ev.get("path"))
                new.append(ev)
        e.evidence = new
        log = get_section(e.body, "Verification log")
        entry = f"- verified_on {today()}" + (f": {note}" if note else "")
        e.body = set_section(e.body, "Verification log", (log + "\n" + entry).strip())
        self.store.save(e)
        return f"Re-hashed evidence of {e.id}; recorded verified_on {today()}." + (
            f" Still missing: {', '.join(missing)}." if missing else "")

    def stale_entries(self) -> list[tuple[Entry, list[str]]]:
        out = []
        g = self.graph
        for e in self.store.all():
            if e.status not in ("accepted", "proposed"):
                continue
            bad = []
            if e.evidence:
                state, bad = self.stale.entry_state(e)
                if state not in ("changed", "missing"):
                    bad = []
            bad += [f"revision changed: {x}" for x in temporal.revision_changes(e, g, self.cfg)]
            if bad:
                out.append((e, bad))
        return out

    def timeline(self, entity_id: str) -> str:
        return temporal.render_timeline(self, entity_id)

    def stale_report(self) -> str:
        rows = self.stale_entries()
        if not rows:
            return "No entries with changed or missing evidence."
        lines = ["Entries whose evidence or pinned revision changed (review, then memory_reverify "
                 "or supersede):"]
        for e, bad in rows:
            lines.append(f"- {e.id} [{e.kind}] {e.title}: {', '.join(bad)}")
        return "\n".join(lines)

    # ---- lint / check ----------------------------------------------------
    def lint(self) -> list[str]:
        out = self.graph.lint(self.cfg.entity_types, self.stale)
        if self.cfg.error:
            out.insert(0, f"ERROR {self.cfg.error}")
        return out

    def _solver_tag(self) -> str:
        s = self.cfg.constants.get("solver", "")
        return slugify(s, 32) if s else ""

    def version_watch(self) -> list[str]:
        """Lessons/decisions tagged with a different version of the configured solver."""
        solver = self.cfg.constants.get("solver", "")
        out = []
        snap = self._cache_file("constants.json")
        try:
            before = json.loads(snap.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            before = {}
        if before.get("solver") and solver and before["solver"] != solver:
            out.append(f"Solver changed from {before['solver']!r} to {solver!r}.")
        if solver != before.get("solver"):
            try:
                snap.write_text(json.dumps({"solver": solver, "seen": now()}), encoding="utf-8")
            except OSError:
                pass
        if not solver:
            return out
        name = slugify(solver.split()[0], 16)
        cur = slugify(solver, 32)
        pat = re.compile(rf"^{re.escape(name)}[-_ ]?(\d[\w.\-]*)$", re.I)
        for e in self.store.all():
            if e.kind not in ("lesson", "decision") or e.status != "accepted":
                continue
            old = [t for t in e.tags if pat.match(t) and slugify(t, 32) != cur]
            if old:
                out.append(f"- {e.id} [{e.kind}] {e.title}: tagged {', '.join(old)} (now {solver})")
        if len(out) > (1 if out and out[0].startswith("Solver changed") else 0):
            out.insert(1 if out[0].startswith("Solver changed") else 0,
                       "Review these for the current solver version:")
        return out

    def check_report(self) -> dict:
        info = agents_md.check(self.root, self._agents_entries(), **self._agents_kw())
        lint = self.lint()
        return {"agents_md": info, "agents_md_text": agents_md.describe_check(info),
                "lint_errors": sum(1 for x in lint if x.startswith("ERROR")),
                "lint_warnings": sum(1 for x in lint if x.startswith("WARN")),
                "stale": [e.id for e, _ in self.stale_entries()],
                "version_watch": self.version_watch()}

    # ---- solver errors -------------------------------------------------------
    def last_error(self) -> dict:
        try:
            return json.loads(self._cache_file("last_error.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def match_error(self, log_text: str = "", path: str = "") -> dict:
        if path and not log_text:
            p = evidence.abs_path(self.root, path)
            if not p.is_file():
                return {"text": "", "ids": [], "signatures": [], "error": f"no such file: {path}"}
            log_text = lessons.read_log(p)
        msgs = self.packs.extract(log_text)
        sigs = [m["signature"] for m in msgs if m["severity"] != "WARNING"] or [m["signature"] for m in msgs]
        try:
            self._cache_file("last_error.json").write_text(json.dumps(
                {"when": now(), "path": path, "signatures": sigs[:10],
                 "messages": [m["text"] for m in msgs[:10]]}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        hits = lessons.match(log_text, self.store.all(), bm25_floor=self.cfg.bm25_floor,
                             extractors=self.packs.extractors())
        if not hits:
            return {"text": "", "ids": [], "signatures": sigs[:10]}
        g = self.graph
        lines = ["<memory>", "This error matches recorded lessons:"]
        ids = []
        for h in hits:
            if len("\n".join(lines)) > MATCH_NOTE_CHARS:
                break
            e = h["entry"]
            ids.append(e.id)
            lines.append(f"- {e.id} {e.title} [{h['why']}]" + ("" if e.status == "accepted" else f" ({e.status})"))
            for sec in ("Cause", "Fix"):
                t = " ".join(e.section(sec).split())
                if t:
                    lines.append(f"  {sec}: {t[:400]}")
            for edge, nb, d in g.edges(e.id):
                if d == "out" and edge.rel in ("fixed_by", "caused_by", "applies_to"):
                    t = g.nodes[g.latest(nb)]
                    lines.append(f"  ↳ {edge.rel} {retrieval.describe(t, self.stale)}")
        lines += ["Check the fix still fits the current model before applying it.", "</memory>"]
        return {"text": "\n".join(lines), "ids": ids, "signatures": sigs[:10]}

    def match_error_text(self, log_text: str = "", path: str = "") -> str:
        r = self.match_error(log_text, path)
        if r.get("error"):
            return r["error"]
        if r["text"]:
            return r["text"]
        sig = "\n".join(f"- {s}" for s in r["signatures"]) or "(no solver messages recognised)"
        return ("No recorded lesson matches. Signatures found (saved for /lesson):\n" + sig)

    # ---- export ----------------------------------------------------------------
    def export(self, kinds=None, fmt: str = "md", entity: str | None = None, tags=None,
               preset: str = "", include_proposed: bool = False) -> str:
        title, columns = "", None
        if preset:
            p = self.packs.preset(preset)
            if not p:
                names = [s.get("alias") or t for t, s in self.packs.export_presets.items()]
                return f"Unknown preset {preset!r}; choose from {names}."
            kinds, title, columns = p["kinds"], p["title"], p.get("columns") or None
        kinds = kinds or [k for k in ("assumption", "verification") if k in self.packs.kinds] or ["decision"]
        bad = [k for k in kinds if k not in KINDS]
        if bad:
            return f"Unknown kind(s) {bad}."
        statuses = ("accepted", "proposed") if include_proposed else ("accepted",)
        try:
            rs = export.rows(self.graph, kinds, entity, tags, statuses, self.stale, cfg=self.cfg)
            return export.render(rs, fmt, title, columns)
        except ValueError as exc:
            return str(exc)

    # ---- review --------------------------------------------------------------
    def review_list(self, limit: int = 10) -> str:
        """Open observer proposals first, then legacy proposed entries/links and
        likely duplicate entities."""
        from .observer.proposals import review_text
        es = self.store.all()
        prop = [e for e in es if e.status == "proposed" and e.kind not in ("journal", "fact")]
        plinks = [(e, ln) for e in es if e.status != "deprecated" for ln in e.links
                  if ln.get("status") == "proposed"]
        dups = []
        ents = [e for e in es if e.kind == "entity" and e.status != "deprecated"]
        for i, a in enumerate(ents):
            for b in ents[i + 1:]:
                if a.entity_type != b.entity_type:
                    continue
                if self._entity_match(a.entity_type, b.title, b.aliases, exclude=b.id) is a or \
                        title_overlap(a.title, b.title) >= 0.6:
                    dups.append((a, b))
        out = []
        has_props = bool(self.proposals.list("open"))
        if has_props or not (prop or plinks or dups):
            out.append(review_text(self, limit))
        if prop:
            out.append("\nProposed entries (accept with memory_set_status status=accepted, or deprecate):")
            out += [f"- {self.fmt(e)}" for e in prop]
        if plinks:
            out.append("\nProposed links (memory_link_review action=accept|reject):")
            out += [f"- {e.id} {ln['rel']} {ln['to']}" + (f" — {ln['note']}" if ln.get("note") else "")
                    for e, ln in plinks]
        if dups:
            out.append("\nLikely duplicate entities (memory_entity_merge keep_id merge_id):")
            out += [f"- {a.id} ({a.title}) ≈ {b.id} ({b.title})" for a, b in dups]
        return "\n".join(out).strip() or "Nothing to review."

    def review_decide(self, proposal_id: str, action: str, reason: str = "", edits=None) -> str:
        from .observer.proposals import decide
        if isinstance(edits, str) and edits.strip():
            try:
                edits = json.loads(edits)
            except ValueError:
                return "edits must be a JSON object."
        if edits is not None and not isinstance(edits, dict):
            return "edits must be an object of field → new value."
        return decide(self, proposal_id, action, reason, edits or {})

    # ---- extraction (always through proposals) --------------------------------------
    def extract(self, text: str, save: bool = False, source=None) -> str:
        """Notes, reports or OCR text → quote-checked proposals (never entries).
        save=false previews the candidates that pass the checks."""
        from .observer import pipeline
        obs, judge_llm = pipeline.llms(self)
        if not obs.can_chat:
            return ("memory_extract needs an observer model: set [models.observer] in project.toml "
                    "or MEMORY_OBSERVER_MODEL / MEMORY_LLM_MODEL (and the BASE_URL).")
        if isinstance(source, str) and source.strip():
            source = {"doc": source}
        source = source if isinstance(source, dict) else {}
        if not save:
            from .observer.preprocess import document_batch
            from .observer import extract as _extract
            lines, stats = [], {}
            for b in document_batch(text, self.cfg.observer.max_chars):
                raw, _ = _extract.run(obs, b, kinds=self.packs.proposable())
                for it in pipeline.evaluate(self, raw, b, source.get("doc", "document"), judge_llm,
                                            self.cfg.observer.judge, stats):
                    c = it["c"]
                    lines.append(f"- {it['action'].upper()} {c['kind']}: {c['title']} — {c['statement'][:200]}"
                                 + (f" (target {it['target']})" if it.get("target") else ""))
            drop = stats.get("dropped") or {}
            tail = ("\nDropped by checks: " + ", ".join(f"{k} {v}" for k, v in drop.items())) if drop else ""
            if not lines:
                return "Nothing durable found that passes the quote checks." + tail
            return "Candidates (preview; save=true creates proposals):\n" + "\n".join(lines) + tail
        stats = pipeline.process_document(self, text, source, obs, judge_llm)
        if stats.get("skipped"):
            return f"Skipped: {stats['skipped']}."
        created = stats.get("created") or []
        drop = stats.get("dropped") or {}
        msg = f"Created {len(created)} proposal(s)" + (f": {', '.join(created)}" if created else "")
        if stats.get("merged"):
            msg += f"; merged quotes into {stats['merged']} open proposal(s)"
        if drop:
            msg += "; dropped by checks: " + ", ".join(f"{k} {v}" for k, v in drop.items())
        return msg + ". Review with /review-memory."

    def propose(self, kind: str, title: str, statement: str, quotes=None, rationale: str = "",
                session_id: str = "", links=None, cause: str = "", fix: str = "", quantities=None,
                tags=None) -> str:
        from .observer.pipeline import propose_manual
        return propose_manual(self, kind, title, statement, quotes, rationale, session_id, links,
                              cause, fix, quantities, tags)

    # ---- observer ------------------------------------------------------------------------
    def observer_status(self) -> dict:
        from .observer.pipeline import llms, paused
        obs, ver = llms(self)
        o = self.cfg.observer
        return {"enabled": o.enabled, "paused": paused(self),
                "observer_model": obs.model or None, "verify_model": ver.model or None,
                "inbox_depth": self.inbox.depth(), "pending_sessions": self.inbox.pending(),
                "open_proposals": len(self.proposals.list("open")),
                "metrics": self.proposals.metrics.summary(),
                "guardrail": self.proposals.metrics.guardrail()}

    def observer_status_text(self, extra: dict | None = None) -> str:
        st = self.observer_status()
        state = "paused" if st["paused"] else ("on" if st["enabled"] else "disabled in project.toml")
        fs = self.facts_state()
        lines = [f"Observer: {state}; model {st['observer_model'] or '(none configured)'}"
                 + (f", judge {st['verify_model']}" if st["verify_model"] and st["verify_model"] != st["observer_model"] else ""),
                 f"Inbox: {st['inbox_depth']} unprocessed message(s) in {len(st['pending_sessions'])} session(s); "
                 f"{st['open_proposals']} open proposal(s)"]
        lines.append(f"Facts: {'on' if fs['enabled'] else 'off'} ({fs['active']} active, {fs['superseded']} superseded)"
                     f" — /facts {'off' if fs['enabled'] else 'on'} to change")
        for k, v in (extra or {}).items():
            lines.append(f"{k}: {v}")
        lines.append(self.proposals.metrics.render())
        return "\n".join(lines)

    def observer_control(self, action: str) -> str:
        flag = self.store.mem_dir / "observer" / "paused"
        action = (action or "").strip().lower()
        if action == "pause":
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text(now() + "\n", encoding="utf-8")
            from .store import ensure_gitignore
            ensure_gitignore(self.store.mem_dir)
            return "Observer paused: new messages are not captured until /observer resume."
        if action == "resume":
            flag.unlink(missing_ok=True)
            return "Observer resumed."
        return "action must be pause or resume."

    def facts_state(self) -> dict:
        from . import models
        from .observer import facts
        env = os.environ.get("FIELDBOOK_FACTS", "").strip()
        es = [e for e in self.graph.nodes.values() if e.kind == "fact"]
        return {"enabled": facts.enabled(self.cfg), "setting": self.cfg.observer.facts, "env": env,
                "model": bool(models.resolve("observer", self.cfg.models)),
                "active": sum(1 for e in es if e.status == "accepted"),
                "superseded": sum(1 for e in es if e.status == "superseded")}

    def facts_control(self, action: str = "status") -> str:
        """on | off: set [observer] facts in project.toml. status: what is in effect and why."""
        from .config import set_setting
        action = (action or "status").strip().lower()
        if action in ("on", "off"):
            path = self.store.mem_dir / "project.toml"
            set_setting(path, "observer", "facts", "true" if action == "on" else "false")
            self.cfg.observer.facts = action == "on"
            msg = f"Fact extraction turned {action} ([observer] facts = {'true' if action == 'on' else 'false'})."
            st = self.facts_state()
            if st["env"]:
                msg += f" Note: FIELDBOOK_FACTS={st['env']} overrides this setting in the current environment."
            if action == "on" and not st["model"]:
                msg += " No observer model is configured yet, so nothing is extracted until one is ([models.observer])."
            return msg
        if action != "status":
            return "action must be on, off or status."
        st = self.facts_state()
        why = (f"FIELDBOOK_FACTS={st['env']}" if st["env"] else f"[observer] facts = {str(st['setting']).lower()}")
        state = "on" if st["enabled"] and st["model"] else ("on, but no observer model configured" if st["enabled"]
                                                            else "off")
        return (f"Fact extraction: {state} ({why}). {st['active']} active fact(s), {st['superseded']} superseded. "
                f"Turn it {'off' if st['enabled'] else 'on'} with `fieldbook facts {'off' if st['enabled'] else 'on'}` "
                f"or /facts {'off' if st['enabled'] else 'on'}.")

    # ---- AGENTS.md -----------------------------------------------------
    def agents_check(self) -> str:
        return agents_md.describe_check(agents_md.check(self.root, self._agents_entries(), **self._agents_kw()))

    def agents_update(self, mode: str = "block", write: bool = False) -> str:
        report, _ = agents_md.update(self.root, self._agents_entries(), self.llm, mode, write, **self._agents_kw())
        return report


MATCH_NOTE_CHARS = 2000   # ~500 tokens; the plugin caps tool notes at ~600

def _sections(parts) -> str:
    return "\n\n".join(f"## {name}\n\n{str(val).strip()}" for name, val in parts if val and str(val).strip())


def _ent_tokens(s: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", s.lower()) if t and t not in ("the", "a", "of")]
