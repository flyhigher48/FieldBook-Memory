"""Per-task model routing.

Tasks:
  observer  journal + extraction (frequent, background)
  verify    support checks for numeric claims, conflict judging
  draft     AGENTS.md full drafts (rare)
  embed     embeddings for hybrid search
  rerank    retrieval reranker (llm mode; short timeout)
  plan      optional query planner (≤300 ms)

Resolution per field: env MEMORY_<TASK>_{MODEL,BASE_URL,API_KEY} →
project.toml [models.<task>] → fallback task (verify/draft → observer; rerank/plan → verify) →
the v0.1 env vars (MEMORY_LLM_* / OPENAI_*; MEMORY_EMBED_* for embed).
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass

TASKS = ("observer", "verify", "draft", "embed", "rerank", "plan")
FALLBACK = {"verify": "observer", "draft": "observer", "observer": None, "embed": None,
            "rerank": "verify", "plan": "verify"}


@dataclass(frozen=True)
class Endpoint:
    task: str
    model: str
    base_url: str | None
    api_key: str
    max_concurrency: int = 1
    timeout: float = 180.0
    max_tokens: int = 4096

    @property
    def key(self) -> tuple:
        return (self.base_url or "", self.model)


def _env(*names: str, default: str = "") -> str:
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return default


def _secret(v: str) -> str:
    """`env:NAME` → value of $NAME (keys never live in project.toml)."""
    if isinstance(v, str) and v.startswith("env:"):
        return os.environ.get(v[4:], "")
    return v or ""


def _from_toml(task: str, models: dict) -> dict:
    t = models.get(task) or {}
    return t if isinstance(t, dict) else {}


def _legacy(task: str) -> dict:
    if task == "embed":
        return {"model": _env("MEMORY_EMBED_MODEL"),
                "base_url": _env("MEMORY_EMBED_BASE_URL", "MEMORY_LLM_BASE_URL", "OPENAI_BASE_URL"),
                "api_key": _env("MEMORY_LLM_API_KEY", "OPENAI_API_KEY")}
    return {"model": _env("MEMORY_LLM_MODEL"),
            "base_url": _env("MEMORY_LLM_BASE_URL", "OPENAI_BASE_URL"),
            "api_key": _env("MEMORY_LLM_API_KEY", "OPENAI_API_KEY")}


def resolve(task: str, models: dict | None = None) -> Endpoint | None:
    """The endpoint for a task, or None if no model is configured for it."""
    if task not in TASKS:
        raise ValueError(f"task must be one of {TASKS}")
    models = models or {}
    chain, t = [], task
    while t:
        chain.append(t)
        t = FALLBACK[t]
    fields: dict = {}
    # the first layer in the chain that names a model decides; other fields
    # may come from env overrides of the requested task.
    for t in chain:
        env = {"model": _env(f"MEMORY_{t.upper()}_MODEL"),
               "base_url": _env(f"MEMORY_{t.upper()}_BASE_URL"),
               "api_key": _env(f"MEMORY_{t.upper()}_API_KEY")}
        toml = _from_toml(t, models)
        model = env["model"] or str(toml.get("model") or "")
        if model:
            fields = {"model": model,
                      "base_url": env["base_url"] or str(toml.get("base_url") or ""),
                      "api_key": env["api_key"] or _secret(str(toml.get("api_key") or "")),
                      "max_concurrency": toml.get("max_concurrency", 1),
                      "timeout": toml.get("timeout"), "max_tokens": toml.get("max_tokens")}
            break
    if not fields:
        leg = _legacy(task)
        if not leg["model"]:
            return None
        fields = dict(leg)
    legacy = _legacy(task)
    base = fields.get("base_url") or legacy["base_url"] or None
    key = fields.get("api_key") or legacy["api_key"] or "sk-local"
    return Endpoint(
        task=task, model=fields["model"], base_url=base, api_key=key,
        max_concurrency=max(1, int(fields.get("max_concurrency") or 1)),
        timeout=float(fields.get("timeout") or _env("MEMORY_LLM_TIMEOUT", default="180")),
        max_tokens=int(fields.get("max_tokens") or _env("MEMORY_LLM_MAX_TOKENS", default="4096")),
    )


# ---- per-endpoint concurrency ---------------------------------------------------
_SEMS: dict[tuple, threading.BoundedSemaphore] = {}
_SEMS_LOCK = threading.Lock()


def semaphore(ep: Endpoint) -> threading.BoundedSemaphore:
    """One semaphore per (base_url, model) in this process. Point the observer at
    its own endpoint (or port) so it never competes with your main agent."""
    with _SEMS_LOCK:
        s = _SEMS.get(ep.key)
        if s is None:
            s = _SEMS[ep.key] = threading.BoundedSemaphore(ep.max_concurrency)
        return s
