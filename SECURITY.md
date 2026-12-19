# Security policy

## Supported versions

Only the latest release receives security fixes. FieldBook is in beta (0.x), so fixes ship in a new minor or patch release, not as backports.

## Reporting a vulnerability

Please do not open a public issue. Report it privately through GitHub: on the repository's **Security** tab, choose **Report a vulnerability**.

Please include:

- the affected version and how FieldBook is run (MCP server, daemon, plugin, CLI);
- steps to reproduce, or a proof of concept;
- what an attacker gains.

You should get an acknowledgement within a week. Please allow time for a fix before you disclose the issue publicly.

## Secret redaction

FieldBook redacts recognised secrets (API keys, tokens, passwords in assignments, private keys, credentials in URLs) before it writes entries, proposals, transcripts or team promotions, and the pre-commit guard blocks staged secrets. Redaction is pattern-based and best-effort: unknown formats are not caught, so do not paste secrets into memory. A secret that gets through redaction is a bug worth reporting.

## Scope

These are especially relevant:

- **Prompt injection through memory:** text in session journals, tool output or vault files that makes the observer propose, or the agent accept, instructions disguised as memory.
- **Leaks of restricted memory:** entries above the allowed classification level appearing in a context pack, in an export or AGENTS.md, in a team-vault promotion, or getting past the pre-commit guard.
- **`forget` failures:** content that should be removed surviving in indexes, caches, backups made after the forget, or journals.
- **Path handling:** vault or pack paths that read or write outside the project.

Weaknesses in a model provider, or in an agent that hosts the plugin (OpenCode, pi and others), should be reported to that project.
