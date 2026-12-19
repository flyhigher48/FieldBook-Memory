"""Domain packs: vocabulary, rules and tooling on top of a domain-neutral core.

A pack is a folder with a `pack.toml` (data) and optional Python modules that
the manifest names as entry points ("module:function"). Code is imported only
when a selected pack needs it, so a software project never loads engineering
code. Packs never import each other.

Built-in packs live next to this file; a project can add its own under
.agent-memory/packs/<name>/pack.toml (data only: entry points must be importable).

project.toml:   packs = ["engineering", "software"]     (default ["engineering"]; base is always on)
"""
from __future__ import annotations

import importlib
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from ..store import KINDS, KindSpec, register_kind

HERE = Path(__file__).resolve().parent
CORE_KINDS = ("decision", "practice", "lesson", "entity", "journal", "fact")
PSEUDO_KINDS = ("conflict", "entity_page", "constants", "journal")
DEFAULT_PACKS = ("engineering",)


class PackError(ValueError):
    pass


# ---- interfaces the core calls (packs implement them as plain functions/classes) ----------------
class SignatureExtractor(Protocol):
    def __call__(self, text: str) -> list[dict]: ...       # [{"severity", "text", "signature"}]


class Check(Protocol):
    def __call__(self, candidate: dict, batch) -> str: ...  # "pass" | "fail:<reason>" | "warn:<note>"


class EntityResolver(Protocol):
    def __call__(self, mem, etype: str, name: str, aliases, attrs) -> object | None: ...


class ExportPreset(Protocol):
    title: str
    kinds: list[str]
    columns: list[str]


class ToolMatcher(Protocol):
    def match(self, tool: str, input_summary: str) -> bool: ...


# ---- manifest model ----------------------------------------------------------------------------
@dataclass(frozen=True)
class EntityType:
    name: str
    aliases: tuple[str, ...] = ()
    key_attrs: tuple[str, ...] = ()
    evidence: bool = False
    ephemeral: bool = False

    def signature(self) -> tuple:
        return (self.aliases, self.key_attrs, self.evidence, self.ephemeral)


@dataclass
class Pack:
    name: str
    version: str = "1"
    path: Path | None = None
    entity_types: dict[str, EntityType] = field(default_factory=dict)
    kinds: dict[str, dict] = field(default_factory=dict)
    signatures: dict[str, str] = field(default_factory=dict)
    checks: dict[str, object] = field(default_factory=dict)
    tool_pattern: str = ""
    export_presets: dict[str, dict] = field(default_factory=dict)
    agent_profiles: dict[str, dict] = field(default_factory=dict)
    resolver: str = ""


def _find(name: str, extra_dirs) -> Path:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise PackError(f"invalid pack name {name!r}")
    for d in [*extra_dirs, HERE]:
        p = Path(d) / name / "pack.toml"
        if p.is_file():
            return p
    known = sorted(p.parent.name for p in HERE.glob("*/pack.toml"))
    raise PackError(f"unknown pack {name!r}; built-in packs: {', '.join(known)}")


def read(name: str, extra_dirs=()) -> Pack:
    path = _find(name, extra_dirs)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise PackError(f"pack {name}: {path}: {exc}") from None
    p = Pack(name=str(data.get("name") or name), version=str(data.get("version") or "1"), path=path)
    for t, spec in (data.get("entity_types") or {}).items():
        spec = spec if isinstance(spec, dict) else {}
        p.entity_types[t] = EntityType(t, tuple(map(str, spec.get("aliases") or [])),
                                       tuple(map(str, spec.get("key_attrs") or [])),
                                       bool(spec.get("evidence", False)), bool(spec.get("ephemeral", False)))
    p.kinds = {k: dict(v) for k, v in (data.get("kinds") or {}).items() if isinstance(v, dict)}
    p.signatures = {k: str(v) for k, v in (data.get("signatures") or {}).items()}
    p.checks = dict(data.get("checks") or {})
    p.tool_pattern = str((data.get("tool_pattern") or {}).get("match") or "")
    p.export_presets = {k: dict(v) for k, v in (data.get("export_presets") or {}).items() if isinstance(v, dict)}
    p.agent_profiles = {k: dict(v) for k, v in (data.get("agent_profiles") or {}).items() if isinstance(v, dict)}
    p.resolver = str(data.get("resolver") or "")
    return p


def _entry_point(ref: str) -> Callable:
    mod, _, attr = ref.partition(":")
    if not mod or not attr:
        raise PackError(f"entry point {ref!r} must be 'module:function'")
    try:
        return getattr(importlib.import_module(mod), attr)
    except (ImportError, AttributeError) as exc:
        raise PackError(f"cannot load {ref}: {exc}") from None


class PackSet:
    """The merged view of the selected packs (base always first)."""

    def __init__(self, packs: list[Pack]):
        self.packs = packs
        self.names = tuple(p.name for p in packs)
        self.entity_types: dict[str, EntityType] = {}
        self.type_alias: dict[str, str] = {}
        owner: dict[str, str] = {}
        for p in packs:
            for t, et in p.entity_types.items():
                if t in self.entity_types and self.entity_types[t].signature() != et.signature():
                    raise PackError(f"packs {owner[t]!r} and {p.name!r} both define entity type {t!r} "
                                    f"differently; make the definitions identical or drop one pack")
                self.entity_types[t], owner[t] = et, p.name
        for t, et in self.entity_types.items():
            for a in et.aliases:
                if a in self.entity_types:
                    raise PackError(f"entity type alias {a!r} (of {t!r}) is also an entity type")
                if self.type_alias.get(a, t) != t:
                    raise PackError(f"entity type alias {a!r} is claimed by {self.type_alias[a]!r} and {t!r}")
                self.type_alias[a] = t
        # kinds
        self.kinds: list[str] = list(CORE_KINDS)
        self.kind_rules: dict[str, dict] = {}
        for p in packs:
            for k, spec in p.kinds.items():
                if k in CORE_KINDS:
                    raise PackError(f"pack {p.name!r} redefines core kind {k!r}")
                prefix = str(spec.get("prefix") or "")
                sections = tuple(map(str, spec.get("sections") or []))
                if k in KINDS:
                    if prefix and KINDS[k].prefix != prefix:
                        raise PackError(f"pack {p.name!r}: kind {k!r} prefix {prefix!r} conflicts with "
                                        f"{KINDS[k].prefix!r}")
                else:
                    if not re.fullmatch(r"[A-Z]{1,2}", prefix) or not sections:
                        raise PackError(f"pack {p.name!r}: new kind {k!r} needs prefix (1-2 capitals) and sections")
                    clash = [n for n, s in KINDS.items() if s.prefix == prefix]
                    if clash:
                        raise PackError(f"pack {p.name!r}: prefix {prefix!r} of kind {k!r} is used by {clash[0]!r}")
                    register_kind(k, KindSpec(prefix, str(spec.get("folder") or k + "s"), sections,
                                              tuple(map(str, spec.get("summary_from") or sections[:1]))))
                if k not in self.kinds:
                    self.kinds.append(k)
                self.kind_rules[k] = {"requires": tuple(map(str, spec.get("requires") or []))}
        known = set(self.kinds) | set(PSEUDO_KINDS)
        # export presets / profiles must reference known kinds
        self.export_presets: dict[str, dict] = {}
        for p in packs:
            for title, spec in p.export_presets.items():
                bad = [k for k in spec.get("kinds") or [] if k not in self.kinds]
                if bad:
                    raise PackError(f"pack {p.name!r}: export preset {title!r} uses unknown kind(s) {bad}")
                self.export_presets[title] = {"title": title, "kinds": list(spec.get("kinds") or []),
                                              "columns": list(spec.get("columns") or []),
                                              "alias": str(spec.get("alias") or "")}
        self.agent_profiles: dict[str, dict] = {}
        for p in packs:
            for agent, spec in p.agent_profiles.items():
                bad = [k for k in spec.get("kinds") or [] if k not in known]
                if bad:
                    raise PackError(f"pack {p.name!r}: agent profile {agent!r} uses unknown kind(s) {bad}")
                self.agent_profiles[agent] = dict(spec)
        self.tool_pattern = "|".join(dict.fromkeys(x for p in packs for x in p.tool_pattern.split("|") if x))
        self._extractors: list[Callable] | None = None
        self._checks: list[tuple[str, Callable]] | None = None

    # ---- lazily loaded code -----------------------------------------------------------------
    def extractors(self) -> list[Callable]:
        if self._extractors is None:
            self._extractors = [_entry_point(ref) for p in self.packs for ref in p.signatures.values()]
        return self._extractors

    def extract(self, text: str) -> list[dict]:
        from ..lessons import extract
        return extract(text, self.extractors())

    def checks(self) -> list[tuple[str, Callable]]:
        if self._checks is None:
            from ..observer.checks import LIBRARY
            out = []
            for p in self.packs:
                for name, val in p.checks.items():
                    if val is False:
                        continue
                    if isinstance(val, str):
                        out.append((name, _entry_point(val)))
                    elif name in LIBRARY:
                        out.append((name, LIBRARY[name]))
                    else:
                        raise PackError(f"pack {p.name!r}: unknown check {name!r}")
            self._checks = out
        return self._checks

    # ---- vocabulary --------------------------------------------------------------------------------
    def canonical_type(self, etype: str) -> str:
        return self.type_alias.get(etype, etype)

    def entity_type(self, etype: str) -> EntityType:
        t = self.canonical_type(etype)
        return self.entity_types.get(t) or EntityType(t)

    def allowed_types(self) -> tuple[str, ...]:
        names = [t for t, et in self.entity_types.items() if not et.ephemeral]
        return tuple(dict.fromkeys(names + list(self.type_alias)))

    def proposable(self) -> tuple[str, ...]:
        return tuple(k for k in self.kinds if k not in ("entity", "journal", "fact"))

    def preset(self, name: str) -> dict | None:
        n = name.strip().lower()
        for title, spec in self.export_presets.items():
            if n in (title.lower(), spec.get("alias", "").lower()):
                return spec
        return None

    def profile(self, agent: str, overrides: dict | None = None) -> dict:
        profiles = {**self.agent_profiles, **(overrides or {})}
        if agent and agent in profiles:
            return dict(profiles[agent], name=agent)
        return dict(profiles.get("*", {}), name="*")


def load(names=DEFAULT_PACKS, extra_dirs=()) -> PackSet:
    order = ["base"] + [n for n in dict.fromkeys(names) if n != "base"]
    return PackSet([read(n, extra_dirs) for n in order])


def available(extra_dirs=()) -> list[str]:
    out = {p.parent.name for p in HERE.glob("*/pack.toml")}
    for d in extra_dirs:
        out |= {p.parent.name for p in Path(d).glob("*/pack.toml")}
    return sorted(out)
