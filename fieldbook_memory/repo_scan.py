"""Cheap, bounded snapshot of a repository for drafting AGENTS.md."""
from __future__ import annotations

import os
from pathlib import Path

IGNORE_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build", ".idea", ".vscode",
    ".agent-memory", ".opencode", ".tox", "target", ".next", "site-packages", ".cache",
}
KEY_FILES = [
    "README.md", "README.rst", "CONTRIBUTING.md", "pyproject.toml", "setup.cfg", "setup.py",
    "requirements.txt", "requirements-dev.txt", "environment.yml", "package.json",
    "Cargo.toml", "go.mod", "fpm.toml", "Makefile", "CMakeLists.txt", "Dockerfile",
    "docker-compose.yml", "compose.yaml", ".gitlab-ci.yml", ".pre-commit-config.yaml",
    "tox.ini", "noxfile.py", "pytest.ini", "ruff.toml", ".editorconfig",
]
SOURCE_EXT = {".py", ".f90", ".f", ".f95", ".f03", ".c", ".cpp", ".h", ".hpp", ".js", ".ts",
              ".tsx", ".go", ".rs", ".java", ".cs", ".jl", ".m", ".r", ".sh", ".ps1"}


def _walk(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if d not in IGNORE_DIRS and not d.endswith(".egg-info"))
        yield Path(dirpath), sorted(filenames)


def tree(root: Path, max_depth: int = 3, max_entries: int = 250) -> str:
    lines, count = [], 0
    for d, files in _walk(root):
        rel = d.relative_to(root)
        depth = len(rel.parts)
        if depth > max_depth:
            continue
        indent = "  " * depth
        if depth:
            lines.append(f"{'  ' * (depth - 1)}{rel.name}/")
        for f in files[:40]:
            lines.append(f"{indent}{f}")
            count += 1
            if count >= max_entries:
                return "\n".join(lines + ["... (truncated)"])
        if len(files) > 40:
            lines.append(f"{indent}... (+{len(files) - 40} more files)")
    return "\n".join(lines)


def key_files(root: Path, per_file: int = 3500, total: int = 30000) -> str:
    chunks, used = [], 0
    paths = [root / k for k in KEY_FILES]
    wf = root / ".github" / "workflows"
    if wf.is_dir():
        paths += sorted(wf.glob("*.y*ml"))[:3]
    for p in paths:
        if not p.is_file() or used >= total:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")[:per_file]
        except OSError:
            continue
        chunks.append(f"### {p.relative_to(root).as_posix()}\n```\n{text}\n```")
        used += len(text)
    return "\n\n".join(chunks)


def source_file_count(root: Path, cap: int = 5000) -> int:
    n = 0
    for _, files in _walk(root):
        n += sum(1 for f in files if Path(f).suffix.lower() in SOURCE_EXT)
        if n >= cap:
            break
    return n
