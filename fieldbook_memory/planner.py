"""Query planner: what the query names and asks for, before searching.

  entities  accepted entities whose id, name or alias occurs in the query, found by
            one pass over the query's tokens through a token trie (Aho-Corasick
            style: every start position, longest match wins); rebuilt per graph
  paths     path-like tokens (src/x.py, models/bracket.inp), used as focus paths
  time      as_of / history / before-revision, via temporal.parse_when
  intent    why | how | error | status | history | "" — from rules; an optional
            LLM call ([retrieval] llm_planner = true, model task `plan`) may refine
            intent and entities within 300 ms, else the rules stand
  offtopic  a request that is plainly not about the project (a haiku, a joke) and
            names no entity, id or path: the pack stays empty
"""
from __future__ import annotations

import concurrent.futures as cf
import re
from dataclasses import dataclass, field

from . import temporal

INTENT_RULES = [
    ("history", None),     # temporal.parse_when decides
    ("error", re.compile(r"\b(errors?|fail(?:s|ed|ing|ure)?|exception|traceback|abort(?:s|ed)?|crash(?:es|ed)?|"
                         r"diverg\w*|did not converge|not converg\w*|too many attempts|negative eigenvalues?|"
                         r"excessive distortion|warning|stack ?trace)\b", re.I)),
    ("status", re.compile(r"\b(status|converged|verified|validated|passing|passed|pass|done|"
                          r"up to date|checked)\b\??", re.I)),
    ("why", re.compile(r"\b(why|reason|rationale|assum\w*|justif\w*|which|what (?:material|element|boundary))\b", re.I)),
    ("how", re.compile(r"\b(how (?:do|should|to|can|does) (?:we|i|you)|steps?|procedure|practice|convention|"
                       r"before (?:submitting|committing|merging|running))\b", re.I)),
]
INTENT_KINDS = {
    "why": ("decision", "assumption"),
    "how": ("practice", "lesson", "decision"),
    "error": ("lesson",),
    "status": ("verification",),
    "history": ("decision", "assumption"),
}
OFFTOPIC = re.compile(
    r"\b(haiku|poem|poetry|limerick|sonnet|joke|riddle|song|lyrics|recipe|horoscope|"
    r"(?:bedtime |short )?story|name for (?:a|my) (?:cat|dog|pet|baby)|weather (?:today|tomorrow))\b", re.I)
PATH_RE = re.compile(r"(?<![\w@])((?:[\w.-]+[/\\])+[\w.-]+|[\w-]+\.(?:py|ts|js|inp|toml|json|yaml|yml|md|"
                     r"cfg|ini|c|cpp|h|rs|go|java|sh|ps1|f90|for|dat|csv))(?![\w/])")
ID_RE = re.compile(r"\b(?:[A-Z]{2,8}:)?G?[A-Z]{1,2}-\d{3,}\b")
_TOK = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*")


def _norm_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


@dataclass
class Plan:
    query: str
    entities: list[str] = field(default_factory=list)
    ids: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    as_of: str = ""
    history: bool = False
    before_revision: str = ""
    intent: str = ""
    offtopic: bool = False
    source: str = "rules"
    subqueries: list = field(default_factory=list)   # set when the question was decomposed

    @property
    def kinds(self) -> tuple[str, ...]:
        return INTENT_KINDS.get(self.intent, ())

    def as_dict(self) -> dict:
        return {"entities": self.entities, "ids": self.ids, "paths": self.paths, "as_of": self.as_of,
                "history": self.history, "before_revision": self.before_revision, "intent": self.intent,
                "offtopic": self.offtopic, "source": self.source}


class EntityMatcher:
    """Token trie over accepted entity names, aliases and ids."""
    MIN_CHARS = 3

    def __init__(self, entities):
        self.root: dict = {}
        for e in entities:
            for name in [e.title, *e.aliases, e.id]:
                toks = _norm_tokens(name)
                if not toks or len("".join(toks)) < self.MIN_CHARS:
                    continue
                node = self.root
                for t in toks:
                    node = node.setdefault(t, {})
                node.setdefault("$", set()).add(e.id)

    def find(self, text: str) -> list[str]:
        toks = _norm_tokens(text)
        out: list[str] = []
        i = 0
        while i < len(toks):
            node, j, last, last_j = self.root, i, None, i
            while j < len(toks) and toks[j] in node:
                node = node[toks[j]]
                j += 1
                if "$" in node:
                    last, last_j = node["$"], j
            if last:
                out.extend(sorted(last))
                i = last_j
            else:
                i += 1
        return list(dict.fromkeys(out))


def matcher(graph) -> EntityMatcher:
    m = getattr(graph, "_entity_matcher", None)
    if m is None:
        m = EntityMatcher([e for e in graph.nodes.values() if e.kind == "entity" and e.status == "accepted"])
        try:
            graph._entity_matcher = m
        except AttributeError:
            pass
    return m


def _rules_intent(query: str, history: bool) -> str:
    if history:
        return "history"
    for name, rx in INTENT_RULES[1:]:
        if rx.search(query):
            return name
    return ""


def plan(query: str, graph, cfg=None, llm=None) -> Plan:
    when = temporal.parse_when(query)
    ents = matcher(graph).find(query) if graph is not None else []
    ids = [i for i in dict.fromkeys(ID_RE.findall(query)) if graph is None or graph.resolve(i)]
    paths = [m.group(1).replace("\\", "/") for m in PATH_RE.finditer(query)]
    p = Plan(query, ents, ids, paths, when["as_of"], when["history"], when["before_revision"],
             _rules_intent(query, when["history"]))
    p.offtopic = bool(OFFTOPIC.search(query)) and not (ents or ids or paths)
    if llm is not None and cfg is not None and getattr(cfg.retrieval, "llm_planner", False):
        _llm_refine(p, graph, llm)
    if p.before_revision and not p.as_of and graph is not None:
        p.as_of = temporal.before_revision_date(
            [e for e in graph.nodes.values() if e.kind != "entity"], set(p.entities), p.before_revision)
    return p


PLAN_SYSTEM = ("Classify a question to a project-memory store. intent is one of why, how, error, status, "
               "history or none. entities: names of parts, components or files the question is about, copied "
               "from the question. Return {\"intent\": ..., \"entities\": [...]}.")
_POOL = cf.ThreadPoolExecutor(max_workers=2, thread_name_prefix="oc-planner")


def _llm_refine(p: Plan, graph, llm, timeout: float = 0.3) -> None:
    if not getattr(llm, "can_chat", False):
        return
    fut = _POOL.submit(llm.chat_json, PLAN_SYSTEM, p.query, 120)
    try:
        data = fut.result(timeout=timeout)
    except Exception:
        return                       # too slow or failed: the rules stand
    intent = str(data.get("intent") or "").lower()
    if intent in INTENT_KINDS and not p.history:
        p.intent = intent
    m = matcher(graph)
    for name in data.get("entities") or []:
        for eid in m.find(str(name)):
            if eid not in p.entities:
                p.entities.append(eid)
    p.source = "llm"


DECOMPOSE_SYSTEM = (
    "You turn a question into search queries for a memory of past notes and conversations. If answering needs "
    "facts that are probably recorded in different places (different events, times, items or people), write one "
    "short search query per fact, at most 3. If one search is enough, return only the question. Use words from "
    "the question; do not answer it. Return JSON: {\"queries\": [\"...\"]}")
DECOMPOSE_MAX = 3
DECOMPOSE_TIMEOUT_S = 3.0       # live default: past this, search the question as one query


def decompose(query: str, llm, timeout: float | None = None) -> list[str]:
    """Sub-queries for a multi-part question ([] when the model is unavailable, slow or says one is
    enough). The caller always searches the original question too."""
    if llm is None or not getattr(llm, "can_chat", True):
        return []
    fut = _POOL.submit(llm.chat_json, DECOMPOSE_SYSTEM, query, 300)
    try:
        data = fut.result(timeout=timeout or getattr(llm, "decompose_timeout", DECOMPOSE_TIMEOUT_S))
    except Exception:
        return []
    out, seen = [], {query.strip().lower()}
    for q in (data.get("queries") or []) if isinstance(data, dict) else []:
        q = " ".join(str(q).split())[:200]
        if q and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out[:DECOMPOSE_MAX]
