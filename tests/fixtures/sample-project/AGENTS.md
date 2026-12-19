# AGENTS.md

## Project overview

Sample project for FieldBook: one aluminium bracket, one static Abaqus load case.

## Commands

_TODO: build / test / lint / run._

## Conventions

_TODO_

<!-- agent-memory:begin hash=ef058113b68f -->
<!-- Managed by FieldBook. Edit entries in .agent-memory/ or via the memory_* tools; manual edits inside this block are overwritten. -->

**Project constants:** units N, mm, s, tonne, MPa | solver Abaqus 2024 | cad SolidWorks 2025

## Project memory (FieldBook MCP tools)

- Relevant memory is injected automatically as a `<project_memory>` block. Call `memory_get <ID>` for an entry's full text and `memory_neighbors <ID>` for what it links to (verified_by, applies_to, fixed_by…).
- Before choosing a library, architecture, element type, solver setting or tooling, call `memory_search`; an earlier decision may already cover it.
- When you and the user settle a non-obvious choice, record it with `memory_record_decision`, including the rejected alternatives and why. Modelling assumptions go in `memory_record_assumption`, checks with numbers in `memory_record_verification`.
- After fixing a solver or CAD error, record a lesson with `memory_record_lesson` (or `/lesson`) so the next failure surfaces the fix.
- Link new entries to the part and model file they concern: `memory_entity_upsert` (it returns an existing entity instead of creating a duplicate), then `applies_to=[…]` or `memory_link`.
- When the user states a convention ("always…", "never…", "we prefer…"), save it with `memory_add_practice`.
- If a recorded entry looks wrong or outdated, say so to the user; once they agree, record the replacement with `supersedes` instead of silently diverging.

## Best practices

- **Record the mesh seed in every verification**: Every verification entry states the mesh seed and element type in its quantities. `[P-0001]`

## Modelling assumptions

- **A-0001 · Linear elastic Al 7075-T6**: Isotropic linear elastic, E = 71.7 GPa, nu = 0.33.
- **A-0002 · Bolt holes fully fixed**: Encastre on the inner faces of both bolt holes.

## Lessons (solver / CAD)

- **L-0001 · Contact chatter at bolt head stalls Step-2**: fix — Add *CONTACT STABILIZATION with factor 1e-4 in Step-2 and close the initial gap with adjust=0.01.

## Key decisions

- **D-0001 · Use C3D10M for bracket fillets**: Mesh the fillet region with C3D10M modified tets.

<!-- agent-memory:end -->
