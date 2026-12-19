"""MCP server (stdio) exposing project memory to OpenCode or any MCP client."""
from __future__ import annotations

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from .core import Memory

mcp = _Server(
    "fieldbook",
    instructions=(
        "Project engineering memory: decisions, practices, modelling assumptions, verifications, "
        "solver lessons and entities (parts, model files, load cases, materials…), stored as linked "
        "Markdown in .agent-memory/. Relevant entries are usually injected as <project_memory>; use "
        "memory_get / memory_neighbors for depth, memory_search before design choices, record what the "
        "user agrees to, and link new entries to the entities they concern."
    ),
)

_MEM: Memory | None = None


def _m() -> Memory:
    # One warm instance: the store re-reads only files whose mtime changed,
    # so hand edits (Obsidian) are still picked up on the next call.
    global _MEM
    if _MEM is None:
        _MEM = Memory()
    return _MEM


# ---- read ---------------------------------------------------------------
@mcp.tool()
def memory_search(query: str, kind: str = "any", include_inactive: bool = False,
                  limit: int = 8, as_of: str = "") -> str:
    """Search memory. kind: any|decision|practice|assumption|verification|lesson|entity.
    Call this before choosing libraries, element types, solver settings, architecture or tooling.
    as_of=YYYY-MM-DD searches what was valid on that date."""
    return _m().search(query, kind, include_inactive, limit, as_of)


@mcp.tool()
def memory_ask(question: str, as_of: str = "", max_sources: int = 12) -> str:
    """Answer a question from reviewed memory only. Every sentence cites [IDs]; uncited sentences and
    numbers not found in the cited entries are removed; gaps lists what memory does not say.
    Use for "why did we…", "what do we know about…", "what was true on <date>" (as_of=YYYY-MM-DD)."""
    return _m().ask(question, as_of, max_sources)


@mcp.tool()
def memory_promote(entry_id: str, vault: str = "") -> str:
    """Propose an accepted entry to a shared team vault: commits it on a branch of the vault repo and
    pushes it (GitLab: opens a merge request for the vault's reviewers). Only when the user asks."""
    from . import team
    return team.promote(_m(), entry_id, vault)


@mcp.tool()
def memory_timeline(entity_id: str) -> str:
    """Chronological history of an entity: decisions and assumptions (with what superseded what),
    verifications, lessons, evidence recordings and revision changes."""
    from . import temporal
    return temporal.render_timeline(_m(), entity_id)


@mcp.tool()
def memory_get(entry_id: str) -> str:
    """Full text, links, evidence state and file path of one entry, e.g. D-0003, L-0007, part-bracket-rev-c."""
    return _m().get(entry_id)


@mcp.tool()
def memory_list(kind: str = "any", status: str = "accepted") -> str:
    """List entries. kind: any|decision|practice|assumption|verification|lesson|entity.
    status: accepted|proposed|superseded|deprecated|any."""
    return _m().list(kind, status)


@mcp.tool()
def memory_neighbors(entry_id: str, depth: int = 1, rels: list[str] | None = None) -> str:
    """Entries linked to one entry, both directions, e.g. "what verified D-0012" (rels=["verified_by"])
    or "what depends on this part". rels from: applies_to, depends_on, verified_by, supersedes,
    caused_by, fixed_by, derived_from, contradicts, related."""
    return _m().neighbors(entry_id, depth, rels or [])


@mcp.tool()
def memory_context(query: str, budget_tokens: int = 1500, focus_paths: list[str] | None = None,
                   agent: str = "", explain: bool = False) -> str:
    """The same <project_memory> pack the plugin injects: search seeds expanded over the link graph,
    cut to a token budget. For harnesses without the plugin. agent selects a pack profile (plan, build…).
    explain=true appends why each entry is there (search hit, link path, ranking factors)."""
    m = _m()
    pack = m.context_pack(query, budget_tokens, focus_paths or [], agent=agent)
    m.log_pack(pack, agent or "mcp", query)
    text = pack.text or f"(no relevant memory: {pack.reason})"
    if explain:
        from . import retrieval
        text += "\n\n" + retrieval.explain_text(pack)
    return text


@mcp.tool()
def memory_import(source: str, apply: bool = False) -> str:
    """Turn existing memory/instruction files into proposals to review: source is claude-memory
    (Claude Code auto-memory), claude-md (CLAUDE.md, .claude/rules), agents-md or cursor-rules.
    apply=false previews; apply=true creates proposals (never accepted entries)."""
    from . import importer
    return importer.run(_m(), source, apply)


@mcp.tool()
def memory_savings(days: int = 30) -> str:
    """How much context the memory packs saved (estimated tokens vs pasting the whole vault),
    how often injected notes were used, and notes never used. Local data only."""
    from . import savings
    m = _m()
    return savings.render(savings.compute(m, days))


@mcp.tool()
def memory_why(entry_id: str, query: str, agent: str = "") -> str:
    """Why an entry is, or is not, in the memory pack for a query: the search hit and link path
    that brought it in, or what kept it out (superseded, below the cutoff, agent profile, not found)."""
    return _m().why(entry_id, query, agent)


# ---- record -------------------------------------------------------------
@mcp.tool()
def memory_record_decision(title: str, decision: str, context: str = "", rationale: str = "",
                           alternatives: str = "", consequences: str = "",
                           tags: list[str] | None = None, supersedes: str = "",
                           applies_to: list[str] | None = None, links: list[dict] | None = None,
                           status: str = "accepted", force: bool = False) -> str:
    """Record a project decision (ADR-style). Only record choices the user agreed to.
    Include rejected alternatives and why. Use supersedes=<id> to replace an older decision.
    applies_to: entity ids; links: [{"rel","to","note"}]. Refuses likely duplicates unless force=true."""
    return _m().record_decision(title, decision, context, rationale, alternatives,
                                consequences, tags, supersedes, status, force, links, applies_to)


@mcp.tool()
def memory_add_practice(title: str, rule: str, why: str = "", example: str = "",
                        tags: list[str] | None = None, scope: str = "project",
                        status: str = "accepted", supersedes: str = "",
                        force: bool = False) -> str:
    """Save a best practice / convention. scope='global' stores it for all your projects
    (in MEMORY_GLOBAL_DIR) instead of this repo."""
    return _m().add_practice(title, rule, why, example, tags, scope, status, force, supersedes)


@mcp.tool()
def memory_record_assumption(title: str, statement: str, validity_range: str = "", basis: str = "",
                             applies_to: list[str] | None = None, links: list[dict] | None = None,
                             tags: list[str] | None = None, status: str = "accepted",
                             supersedes: str = "", exportable: bool = True, force: bool = False) -> str:
    """Record a modelling assumption (BCs, material model, contact, symmetry, load idealisation)
    with its validity range and basis. applies_to: entity ids (parts, model files, load cases)."""
    return _m().record_assumption(title, statement, "", validity_range, basis, tags, applies_to,
                                  links, status, supersedes, force, exportable)


@mcp.tool()
def memory_record_verification(title: str, objective: str = "", method: str = "", results: str = "",
                               conclusion: str = "", quantities: list[dict] | None = None,
                               applies_to: list[str] | None = None, links: list[dict] | None = None,
                               tags: list[str] | None = None, status: str = "accepted",
                               supersedes: str = "", exportable: bool = True, force: bool = False) -> str:
    """Record a verification (mesh convergence, benchmark, surrogate validation) with numbers.
    quantities: [{"name","value","unit","criterion","passed","mesh_size","run"}]; link runs by id,
    never paste raw results. Link the decision it verifies with links=[{"rel":"verified_by",...}]
    on that decision, or memory_link <decision> verified_by <this>."""
    return _m().record_verification(title, objective, method, results, conclusion, quantities, tags,
                                    applies_to, links, status, supersedes, force, exportable)


@mcp.tool()
def memory_record_lesson(title: str, symptom: str, cause: str = "", fix: str = "",
                         detect_early: str = "", signatures: list[str] | None = None,
                         log_text: str = "", use_last_error: bool = False,
                         applies_to: list[str] | None = None, fixed_by: list[str] | None = None,
                         caused_by: list[str] | None = None, tags: list[str] | None = None,
                         status: str = "accepted", supersedes: str = "", force: bool = False) -> str:
    """Record a solver/CAD lesson: symptom → cause → fix. Signatures come from `signatures`,
    from `log_text` (Abaqus .msg/.sta/.dat excerpt), or from the last matched error
    (use_last_error=true). applies_to: model file/part entity ids; fixed_by: decision ids."""
    return _m().record_lesson(title, symptom, cause, fix, detect_early, signatures, log_text,
                              use_last_error, applies_to, fixed_by, caused_by, None, tags, status,
                              supersedes, force)


@mcp.tool()
def memory_set_status(entry_id: str, status: str, superseded_by: str = "") -> str:
    """Change an entry's status: proposed|accepted|superseded|deprecated."""
    return _m().set_status(entry_id, status, superseded_by)


# ---- graph --------------------------------------------------------------
@mcp.tool()
def memory_link(from_id: str, rel: str, to_id: str, note: str = "") -> str:
    """Add a typed link from_id —rel→ to_id. rel: applies_to, depends_on, verified_by, caused_by,
    fixed_by, derived_from, contradicts, related. Recorded as proposed if either side is not accepted."""
    return _m().link(from_id, rel, to_id, note)


@mcp.tool()
def memory_link_review(from_id: str, rel: str, to_id: str, action: str = "accept") -> str:
    """Accept, reject or remove one link (used by /review-memory)."""
    return _m().link_status(from_id, rel, to_id, action)


@mcp.tool()
def memory_entity_upsert(type: str, name: str, aliases: list[str] | None = None,
                         attrs: dict | None = None, description: str = "") -> str:
    """Find-or-create an entity (part, model_file, load_case, material, component, source_doc).
    Fuzzy-matches name and aliases and returns the existing entity instead of a duplicate."""
    return _m().entity_upsert(type, name, aliases or [], attrs or {}, description)


@mcp.tool()
def memory_entity_merge(keep_id: str, merge_id: str) -> str:
    """Merge a duplicate entity into another: aliases and links move to keep_id, merge_id is deprecated."""
    return _m().entity_merge(keep_id, merge_id)


@mcp.tool()
def memory_lint() -> str:
    """Check the memory graph: dangling links, unknown relations, supersedes cycles, accepted entries
    linking to deprecated ones, orphan entities, quantities without units, changed evidence."""
    issues = _m().lint()
    return "\n".join(issues) if issues else "Memory graph is clean."


@mcp.tool()
def memory_review(limit: int = 10) -> str:
    """Everything awaiting review: observer proposals (conflicts first, with quotes), legacy
    proposed entries, proposed links and likely duplicate entities."""
    return _m().review_list(limit)


@mcp.tool()
def memory_review_list(limit: int = 10) -> str:
    """Open proposals from the background observer, /remember and memory_extract: each with its
    verbatim evidence quotes, check results and the entry it would add to, supersede or contradict."""
    return _m().review_list(limit)


@mcp.tool()
def memory_review_decide(id: str, action: str, reason: str = "", edits: dict | None = None) -> str:
    """Decide one proposal (id like PR-20261208-001). action: accept | reject | edit_accept.
    reject needs reason: not_decided | wrong | duplicate | trivial | sensitive | other (rejections
    teach the observer what not to propose). edit_accept takes edits, e.g. {"title": "...",
    "statement": "...", "rationale": "...", "kind": "practice", "tags": [...], "links": [...]}.
    Only call this with the user's explicit decision."""
    return _m().review_decide(id, action, reason, edits)


@mcp.tool()
def memory_propose(kind: str, title: str, statement: str, quotes: list[str] | None = None,
                   rationale: str = "", session_id: str = "", links: list[dict] | None = None,
                   cause: str = "", fix: str = "", quantities: list[dict] | None = None,
                   tags: list[str] | None = None) -> str:
    """Propose an entry for review (used by /remember). kind: decision|practice|assumption|lesson|
    verification. quotes: the user's/tool's exact words that support it (verified against the session
    log when available). links: [{"rel": "applies_to", "to": "<entity id>"}]. Does not write an entry:
    the user accepts it with /review-memory."""
    return _m().propose(kind, title, statement, quotes, rationale, session_id, links, cause, fix,
                        quantities, tags)


@mcp.tool()
def memory_observer_status() -> str:
    """Background observer: on/paused, models, unprocessed inbox, open proposals, acceptance rate,
    drops by check, last run and any guardrail in effect."""
    return _m().observer_status_text()


@mcp.tool()
def memory_observer_control(action: str) -> str:
    """Pause or resume the background observer for this project. action: pause | resume.
    While paused, nothing from the sessions is captured."""
    return _m().observer_control(action)


@mcp.tool()
def memory_facts(action: str = "status") -> str:
    """Fact extraction from sessions (short dated facts with a quote, no review step). action:
    status | on | off. on/off sets [observer] facts in project.toml."""
    return _m().facts_control(action)


# ---- engineering --------------------------------------------------------
@mcp.tool()
def memory_match_error(log_text: str = "", path: str = "") -> str:
    """Match a solver error (Abaqus .msg/.sta/.dat/.log text, or a path to one) against recorded
    lessons. Also remembers the signatures for /lesson."""
    return _m().match_error_text(log_text, path)


@mcp.tool()
def memory_attach_evidence(entry_id: str, path: str) -> str:
    """Attach a file (model .inp, CAD, results) as evidence: stores its repo-relative path, size and
    hash, so the entry is flagged when the file changes."""
    return _m().attach_evidence(entry_id, path)


@mcp.tool()
def memory_reverify(entry_id: str, note: str = "") -> str:
    """After reviewing an entry whose evidence changed: re-hash its files and log verified_on."""
    return _m().reverify(entry_id, note)


@mcp.tool()
def memory_stale() -> str:
    """Entries whose evidence files changed or disappeared since they were recorded."""
    return _m().stale_report()


@mcp.tool()
def memory_export(kinds: list[str] | None = None, fmt: str = "md", entity: str = "",
                  tags: list[str] | None = None, preset: str = "") -> str:
    """Traceable table (ID, statement, basis, links, status, evidence state) for reports/slides.
    preset: assumptions|verification|decisions. fmt: md|csv|json. Skips exportable=false entries."""
    return _m().export(kinds, fmt, entity or None, tags, preset)


@mcp.tool()
def memory_extract(text: str, save: bool = False, source: dict | None = None) -> str:
    """Pull candidate decisions, practices, assumptions, verifications and lessons out of notes,
    reports or OCR text with the observer model. Every candidate must quote the text verbatim and
    pass the deterministic checks. save=false previews; save=true creates proposals (never entries)
    for /review-memory. source={"doc": "...", "page": 12} creates the source_doc entity and links
    accepted entries derived_from it."""
    return _m().extract(text, save, source)


# ---- AGENTS.md ----------------------------------------------------------
@mcp.tool()
def agents_md_check() -> str:
    """Report whether AGENTS.md is missing or out of date relative to memory."""
    return _m().agents_check()


@mcp.tool()
def agents_md_update(mode: str = "block", write: bool = False) -> str:
    """Create or refresh AGENTS.md. mode='block' rewrites only the managed memory block
    (no LLM); mode='full' also drafts the overview/commands with the LLM. write=false
    returns a diff for review; write=true applies it."""
    return _m().agents_update(mode, write)


def run() -> None:
    import logging
    logging.getLogger("httpx").setLevel(logging.WARNING)
    mcp.run()  # stdio
