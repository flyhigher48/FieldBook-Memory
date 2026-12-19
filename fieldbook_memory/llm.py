"""Thin client for any OpenAI-compatible endpoint (vLLM, llama.cpp, Ollama,
LM Studio, LiteLLM, Azure-style gateways...). Endpoints come from models.py
(per-task routing); nothing is sent anywhere except the configured base URLs."""
from __future__ import annotations

import json
import os
import random
import re
import time

from . import models as _models


def strip_think(text: str) -> str:
    """Drop reasoning blocks that some local models emit."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    return text.strip()


def extract_json(text: str) -> dict:
    text = strip_think(text)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.M)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError(f"model did not return JSON: {text[:200]!r}")
    return json.loads(text[start:end + 1])


def _retryable(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status is not None:
        return status == 429 or status >= 500
    name = type(exc).__name__
    return name in ("APIConnectionError", "APITimeoutError", "RateLimitError", "InternalServerError")


class LLM:
    """Chat on one endpoint, embeddings on another. `LLM()` keeps the v0.1
    behaviour (env vars only); `LLM.for_task(task, models)` routes per task."""

    def __init__(self, chat: _models.Endpoint | None = None, embed: _models.Endpoint | None = None,
                 legacy: bool = True):
        if legacy and chat is None and embed is None:
            chat, embed = _models.resolve("draft"), _models.resolve("embed")
        self.chat_ep, self.embed_ep = chat, embed
        self._chat = None
        self._emb = None
        self.usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "seconds": 0.0}
        self.retries = int(os.environ.get("MEMORY_LLM_RETRIES", "3"))
        self.backoff = float(os.environ.get("MEMORY_BACKOFF_BASE", "1.0"))

    @classmethod
    def for_task(cls, task: str, models: dict | None = None) -> "LLM":
        chat = None if task == "embed" else _models.resolve(task, models)
        return cls(chat, _models.resolve("embed", models), legacy=False)

    # ---- v0.1-compatible attributes --------------------------------------
    @property
    def model(self) -> str:
        return self.chat_ep.model if self.chat_ep else ""

    @property
    def base_url(self):
        return self.chat_ep.base_url if self.chat_ep else None

    @property
    def embed_model(self) -> str:
        return self.embed_ep.model if self.embed_ep else ""

    @property
    def can_chat(self) -> bool:
        return self.chat_ep is not None

    @property
    def can_embed(self) -> bool:
        return self.embed_ep is not None

    # ---- calls -------------------------------------------------------------------
    @staticmethod
    def _client(ep: _models.Endpoint):
        from openai import OpenAI  # imported lazily so the server starts without it
        # retries are ours (below), so they also cover the semaphore wait
        return OpenAI(base_url=ep.base_url, api_key=ep.api_key, timeout=ep.timeout, max_retries=0)

    def _call(self, ep: _models.Endpoint, fn):
        sem = _models.semaphore(ep)
        attempt = 0
        while True:
            with sem:
                t0 = time.perf_counter()
                try:
                    r = fn()
                    self.usage["seconds"] += time.perf_counter() - t0
                    self.usage["calls"] += 1
                    u = getattr(r, "usage", None)
                    if u is not None:
                        self.usage["prompt_tokens"] += getattr(u, "prompt_tokens", 0) or 0
                        self.usage["completion_tokens"] += getattr(u, "completion_tokens", 0) or 0
                    return r
                except Exception as exc:
                    if attempt >= self.retries or not _retryable(exc):
                        raise
            # back off outside the semaphore so other callers can proceed
            delay = self.backoff * (2 ** attempt) * (0.75 + 0.5 * random.random())
            attempt += 1
            time.sleep(delay)

    def chat(self, system: str, user: str, temperature: float = 0.2, max_tokens: int | None = None) -> str:
        if not self.can_chat:
            raise RuntimeError("no chat model configured (MEMORY_LLM_MODEL or [models.<task>])")
        ep = self.chat_ep
        if self._chat is None:
            self._chat = self._client(ep)
        r = self._call(ep, lambda: self._chat.chat.completions.create(
            model=ep.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=temperature,
            max_tokens=max_tokens or ep.max_tokens,
        ))
        return strip_think(r.choices[0].message.content or "")

    def chat_json(self, system: str, user: str, max_tokens: int | None = None) -> dict:
        return extract_json(self.chat(
            system + "\n\nRespond with one JSON object and nothing else.", user, max_tokens=max_tokens))

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.can_embed:
            raise RuntimeError("no embedding model configured")
        ep = self.embed_ep
        if self._emb is None:
            self._emb = self._client(ep)
        out: list[list[float]] = []
        for i in range(0, len(texts), 64):
            batch = texts[i:i + 64]
            r = self._call(ep, lambda: self._emb.embeddings.create(model=ep.model, input=batch))
            out.extend(d.embedding for d in sorted(r.data, key=lambda d: d.index))
        return out
