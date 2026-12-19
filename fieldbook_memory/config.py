"""Project settings from .agent-memory/project.toml (all optional)."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .store import DEFAULT_ENTITY_TYPES

TEMPLATE = """# FieldBook project settings. Every key is optional.

# Domain packs (vocabulary, error signatures, checks, export presets, agent profiles).
# Built in: engineering, software, research. "base" is always on.
packs = ["engineering"]

[constants]
# Shown first in every memory pack and pinned at the top of the AGENTS.md block.
# units = "N, mm, s, tonne, MPa"
# solver = "Abaqus 2024"
# cad = "SolidWorks 2025"

# [entity_types]
# allowed = ["part", "model_file"]     # default: the selected packs' entity types

[injection]
budget_tokens = 1500
# tool_pattern = "abaqus|solidworks"   # default: the selected packs' patterns
# bm25_floor = 1.5
# cosine_floor = 0.35

[retrieval]
reranker = "none"            # none | llm | onnx | http — choose with `fieldbook bench knowledge`
# graph = "bfs"              # bfs | ppr | both: how link structure scores candidates
# llm_planner = false        # let the `plan` model refine intent/entities (≤ 300 ms, else rules)
# max_seeds = 20             # search hits that seed the graph walk
# rel_cutoff = 0.45          # drop entries ranked below this share of the best one
# decompose = false          # `plan` model splits multi-part questions into sub-queries (one call per prompt)
# decompose_timeout_s = 3.0  # past this, the question is searched as one query
# rerank_timeout_s = 1.5
# onnx_model = "~/.fieldbook/models/ms-marco-MiniLM-L-6-v2"
# http_url = "http://gpu-node:8002/v1/rerank"
# http_model = "mixedbread-ai/mxbai-rerank-base-v1"

# [agent_profiles]           # override the packs' per-agent pack settings
# plan = { kinds = ["decision", "assumption", "conflict", "entity_page"], budget = 1800, max_level = "internal" }

[classification]
levels = ["public", "internal", "restricted"]
default = "internal"
max_level_for = { agents_md = "internal", export = "internal", ask = "internal", global_vault = "public", observer = "internal" }
repo_max = "internal"        # `fieldbook guard` blocks commits of entries above this

[retention]
inbox_days = 14
journal_days = 365           # older session journals are deleted
rejected_days = 90

# Team vaults: git repos cloned locally. IDs show as NS:ID (e.g. ENG:P-0012).
# shared = [{ path = "~/vaults/eng-practices", namespace = "ENG", level_max = "internal", writable = false, sync = "manual" }]

[consolidation]
enabled = true
every_days = 7
max_proposals = 10

[security]
redact = true                 # replace API keys, tokens and passwords with [REDACTED] on every write

[evidence]
hash_max_mb = 200
skip_ext = [".odb", ".sim"]

# ---- background observer (v0.3) ---------------------------------------------
[observer]
enabled = true
judge = "numbers"            # numbers | all | off
per_checkpoint = 5
per_day = 15
open_max = 30
proposal_ttl_days = 14
inbox_retention_days = 14
max_chars = 40000
idle_debounce_s = 20
min_user_msgs_for_extract = 2
facts = true                 # save dated facts from sessions; `fieldbook facts off` to stop
# auto_accept = ["lesson"]   # opt-in only: kinds accepted without review

# Per-task models. Missing tasks fall back to [models.observer], then to the
# MEMORY_LLM_* env vars. Keys: base_url, model, api_key ("env:NAME"),
# max_concurrency, timeout, max_tokens. Env overrides: MEMORY_<TASK>_MODEL etc.
# [models.observer]          # journal + extraction (frequent, background)
# base_url = "http://gpu-node:8001/v1"
# model = "small-model"
# api_key = "env:OBSERVER_API_KEY"
# max_concurrency = 1
# [models.verify]            # support checks for numeric claims, conflicts
# base_url = "http://gpu-node:8000/v1"
# model = "big-model"
# [models.draft]             # AGENTS.md full drafts
# [models.embed]             # embeddings (no fallback to chat models)
# provider = "auto"         # auto | local | api | none; local = `fieldbook models pull embed`
# local_model = "arctic-embed-s"
"""

KINDS_PROPOSABLE = ("decision", "practice", "assumption", "lesson", "verification")
DEFAULT_LEVELS = ("public", "internal", "restricted")


@dataclass
class Classification:
    levels: tuple[str, ...] = DEFAULT_LEVELS
    default: str = "internal"
    max_level_for: dict = field(default_factory=lambda: {"agents_md": "internal", "export": "internal",
                                                         "ask": "internal", "global_vault": "public",
                                                         "observer": "internal"})
    repo_max: str = "internal"

    def rank(self, level: str) -> int:
        lv = level or self.default
        return self.levels.index(lv) if lv in self.levels else len(self.levels)   # unknown = strictest

    def allows(self, level: str, use: str) -> bool:
        """May an item at `level` go to `use` (agents_md, export, ask, …)?"""
        cap = self.max_level_for.get(use)
        return cap is None or self.rank(level) <= self.rank(cap)

    def max(self, *levels: str) -> str:
        lv = [x or self.default for x in levels] or [self.default]
        return max(lv, key=self.rank)


@dataclass
class Retention:
    inbox_days: int = 14
    journal_days: int = 365
    rejected_days: int = 90


@dataclass
class Retrieval:
    reranker: str = "none"
    graph: str = "bfs"              # bfs | ppr | both (graph_rank.py)
    max_seeds: int = 20             # search hits that seed the graph walk
    rel_cutoff: float = 0.45        # drop entries ranked below this share of the best one
    decompose: bool = False         # let the `plan` model split multi-part questions into sub-queries
    decompose_timeout_s: float = 3.0
    llm_planner: bool = False
    rerank_timeout_s: float = 1.5
    onnx_model: str = ""
    http_url: str = ""
    http_model: str = ""


@dataclass
class Consolidation:
    enabled: bool = True
    every_days: int = 7
    max_proposals: int = 10


@dataclass
class ObserverConfig:
    enabled: bool = True
    judge: str = "numbers"
    per_checkpoint: int = 5
    per_day: int = 15
    open_max: int = 30
    proposal_ttl_days: int = 14
    inbox_retention_days: int = 14
    max_chars: int = 40000
    idle_debounce_s: int = 20
    min_user_msgs_for_extract: int = 2
    auto_accept: tuple[str, ...] = ()
    facts: bool = True              # extract dated facts from sessions (needs an observer model)


@dataclass
class ProjectConfig:
    constants: dict = field(default_factory=dict)
    entity_types: tuple[str, ...] = DEFAULT_ENTITY_TYPES
    budget_tokens: int = 1500
    tool_pattern: str = "abaqus|solidworks|mesh|surrogate"
    bm25_floor: float = 1.5
    cosine_floor: float = 0.35
    hash_max_mb: float = 200
    skip_ext: tuple[str, ...] = (".odb", ".sim")
    observer: ObserverConfig = field(default_factory=ObserverConfig)
    models: dict = field(default_factory=dict)
    packs: tuple[str, ...] = ("engineering",)
    pack_set: object = None
    retrieval: Retrieval = field(default_factory=Retrieval)
    agent_profiles: dict = field(default_factory=dict)
    classification: Classification = field(default_factory=Classification)
    retention: Retention = field(default_factory=Retention)
    shared: list = field(default_factory=list)       # [store.SharedVault]
    consolidation: Consolidation = field(default_factory=Consolidation)
    redact: bool = True
    path: Path | None = None
    error: str = ""
    _explicit_types: bool = False
    _explicit_tool_pattern: bool = False
    _explicit_cosine: bool = False

    @property
    def reranker(self) -> str:
        return self.retrieval.reranker

    @reranker.setter
    def reranker(self, v: str) -> None:
        self.retrieval.reranker = v

    def profile(self, agent: str = "") -> dict:
        return self.pack_set.profile(agent, self.agent_profiles) if self.pack_set else {"name": "*"}

    def constants_line(self) -> str:
        if not self.constants:
            return ""
        return " | ".join(f"{k} {v}" for k, v in self.constants.items())


def _apply_packs(cfg: ProjectConfig, mem_dir: Path) -> None:
    from . import packs as _packs
    extra = [mem_dir / "packs"] if (mem_dir / "packs").is_dir() else []
    try:
        ps = _packs.load(cfg.packs, extra)
    except _packs.PackError as exc:
        cfg.error = (cfg.error + "; " if cfg.error else "") + f"packs: {exc}"
        ps = _packs.load((), extra)
        cfg.packs = ()
    cfg.pack_set = ps
    if not cfg._explicit_types:
        cfg.entity_types = ps.allowed_types()
    if not cfg._explicit_tool_pattern and ps.tool_pattern:
        cfg.tool_pattern = ps.tool_pattern


def _level(v, cl: Classification, default: str) -> str:
    v = str(v or default)
    return v if v in cl.levels else default


def load(mem_dir: Path) -> ProjectConfig:
    path = mem_dir / "project.toml"
    cfg = ProjectConfig(path=path)
    if not path.is_file():
        _apply_packs(cfg, mem_dir)
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        cfg.error = f"project.toml ignored: {exc}"
        _apply_packs(cfg, mem_dir)
        return cfg
    try:
        _parse(cfg, data, mem_dir)
    except (TypeError, ValueError) as exc:
        cfg.error = f"project.toml: {exc}"
    _apply_packs(cfg, mem_dir)
    return cfg


def _parse(cfg: ProjectConfig, data: dict, mem_dir: Path) -> None:
    if isinstance(data.get("packs"), list):
        cfg.packs = tuple(str(p) for p in data["packs"])
    cfg.constants = {str(k): v if isinstance(v, str) else str(v)
                     for k, v in (data.get("constants") or {}).items()}
    et = (data.get("entity_types") or {}).get("allowed")
    if isinstance(et, list) and et:
        cfg.entity_types = tuple(str(t) for t in et)
        cfg._explicit_types = True
    inj = data.get("injection") or {}
    cfg.budget_tokens = int(inj.get("budget_tokens", cfg.budget_tokens))
    if "tool_pattern" in inj:
        cfg.tool_pattern = str(inj["tool_pattern"])
        cfg._explicit_tool_pattern = True
    cfg.bm25_floor = float(inj.get("bm25_floor", cfg.bm25_floor))
    if "cosine_floor" in inj:
        cfg.cosine_floor = float(inj["cosine_floor"])
        cfg._explicit_cosine = True
    ev = data.get("evidence") or {}
    cfg.hash_max_mb = float(ev.get("hash_max_mb", cfg.hash_max_mb))
    if isinstance(ev.get("skip_ext"), list):
        cfg.skip_ext = tuple(str(x).lower() for x in ev["skip_ext"])
    ob = data.get("observer") or {}
    o = cfg.observer
    for name in ("per_checkpoint", "per_day", "open_max", "proposal_ttl_days", "inbox_retention_days",
                 "max_chars", "idle_debounce_s", "min_user_msgs_for_extract"):
        if name in ob:
            setattr(o, name, int(ob[name]))
    if "enabled" in ob:
        o.enabled = bool(ob["enabled"])
    if "facts" in ob:
        o.facts = bool(ob["facts"])
    if str(ob.get("judge", o.judge)) in ("numbers", "all", "off"):
        o.judge = str(ob.get("judge", o.judge))
    if isinstance(ob.get("auto_accept"), list):
        o.auto_accept = tuple(k for k in map(str, ob["auto_accept"]) if k in KINDS_PROPOSABLE)
    m = data.get("models") or {}
    cfg.models = {k: v for k, v in m.items() if isinstance(v, dict)}
    r = data.get("retrieval") or {}
    rt = cfg.retrieval
    if str(r.get("reranker", rt.reranker)) in ("none", "llm", "onnx", "http"):
        rt.reranker = str(r.get("reranker", rt.reranker))
    if str(r.get("graph", rt.graph)) in ("bfs", "ppr", "both"):
        rt.graph = str(r.get("graph", rt.graph))
    rt.llm_planner = bool(r.get("llm_planner", rt.llm_planner))
    rt.decompose = bool(r.get("decompose", rt.decompose))
    try:
        rt.decompose_timeout_s = max(0.5, float(r.get("decompose_timeout_s", rt.decompose_timeout_s)))
    except (TypeError, ValueError):
        pass
    try:
        rt.max_seeds = max(1, min(100, int(r.get("max_seeds", rt.max_seeds))))
        rt.rel_cutoff = max(0.0, min(1.0, float(r.get("rel_cutoff", rt.rel_cutoff))))
    except (TypeError, ValueError):
        pass
    rt.rerank_timeout_s = float(r.get("rerank_timeout_s", rt.rerank_timeout_s))
    rt.onnx_model = str(r.get("onnx_model", rt.onnx_model))
    rt.http_url = str(r.get("http_url", rt.http_url))
    rt.http_model = str(r.get("http_model", rt.http_model))
    cfg.agent_profiles = {k: dict(v) for k, v in (data.get("agent_profiles") or {}).items() if isinstance(v, dict)}
    c = data.get("classification") or {}
    cl = cfg.classification
    if isinstance(c.get("levels"), list) and c["levels"]:
        cl.levels = tuple(map(str, c["levels"]))
    cl.default = _level(c.get("default"), cl, cl.default if cl.default in cl.levels else cl.levels[0])
    if isinstance(c.get("max_level_for"), dict):
        cl.max_level_for = {**cl.max_level_for,
                            **{str(k): _level(v, cl, cl.default) for k, v in c["max_level_for"].items()}}
    cl.repo_max = _level(c.get("repo_max"), cl, cl.repo_max if cl.repo_max in cl.levels else cl.default)
    rn = data.get("retention") or {}
    for name in ("inbox_days", "journal_days", "rejected_days"):
        if name in rn:
            setattr(cfg.retention, name, int(rn[name]))
    if "inbox_retention_days" not in ob and "inbox_days" in rn:
        o.inbox_retention_days = cfg.retention.inbox_days
    sec = data.get("security") or {}
    cfg.redact = bool(sec.get("redact", cfg.redact))
    co = data.get("consolidation") or {}
    cfg.consolidation.enabled = bool(co.get("enabled", cfg.consolidation.enabled))
    cfg.consolidation.every_days = int(co.get("every_days", cfg.consolidation.every_days))
    cfg.consolidation.max_proposals = int(co.get("max_proposals", cfg.consolidation.max_proposals))
    from .store import SharedVault
    for i, v in enumerate(data.get("shared") or []):
        if not isinstance(v, dict) or not v.get("path"):
            raise ValueError(f"shared[{i}] needs a path")
        vp = Path(str(v["path"])).expanduser()
        if not vp.is_absolute():
            vp = (mem_dir.parent / vp).resolve()
        vt = _vault_toml(vp)
        ns = str(v.get("namespace") or vt.get("namespace") or vp.name.split("-")[0][:8]).upper()
        if not ns.replace("_", "").isalnum() or not ns[0].isalpha():
            raise ValueError(f"shared vault {vp}: namespace {ns!r} must be letters/digits")
        cap = _level(v.get("level_max"), cl, cl.default)
        levels = tuple(lv for lv in cl.levels if cl.rank(lv) <= cl.rank(cap))
        cfg.shared.append(SharedVault(path=vp, ns=ns, writable=bool(v.get("writable", False)), levels=levels,
                                      sync=str(v.get("sync") or "manual"),
                                      merge_request=bool(v.get("merge_request", vt.get("merge_request", False))),
                                      reviewers=_reviewers(vt.get("reviewers") or v.get("reviewers"))))


def _reviewers(raw) -> tuple[str, ...]:
    """["alice"] or {"*" = ["alice"], decision = ["bob"]} → ("alice", "decision:bob")."""
    if isinstance(raw, dict):
        out = []
        for kind, users in raw.items():
            for u in ([users] if isinstance(users, str) else users or []):
                out.append(str(u) if kind == "*" else f"{kind}:{u}")
        return tuple(out)
    return tuple(map(str, raw or []))


def _vault_toml(path: Path) -> dict:
    try:
        return tomllib.loads((path / "vault.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def set_setting(path: Path, section: str, key: str, value: str) -> None:
    """Set `key = value` (a TOML literal) in [section] of a TOML file, keeping everything else
    (comments, order). Adds the section at the end when it is missing."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = text.splitlines()
    head = re.compile(r"^\s*\[([^\[\]]+)\]\s*(#.*)?$")
    start = next((i for i, ln in enumerate(lines) if (m := head.match(ln)) and m.group(1).strip() == section), None)
    new = f"{key} = {value}"
    if start is None:
        lines += ([""] if lines and lines[-1].strip() else []) + [f"[{section}]", new]
    else:
        end = next((i for i in range(start + 1, len(lines)) if head.match(lines[i])), len(lines))
        kre = re.compile(rf"^\s*{re.escape(key)}\s*=")
        hit = next((i for i in range(start + 1, end) if kre.match(lines[i])), None)
        if hit is not None:
            lines[hit] = new
        else:
            ins = end
            while ins > start + 1 and not lines[ins - 1].strip():
                ins -= 1
            lines.insert(ins, new)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
