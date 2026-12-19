"""Keyword (BM25) search, optionally fused with embeddings."""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from pathlib import Path

from .store import Entry

_TOKEN = re.compile(r"[a-z0-9_+#.]+")
_STOP = set("a an and are as at be by for from has have how i in into is it its of on or "
            "that the this to use used using was we what when which with why you "
            "did do does our us should can could would were".split())


def tokens(text: str) -> list[str]:
    return [t.strip(".") for t in _TOKEN.findall(text.lower())
            if t.strip(".") and t.strip(".") not in _STOP and len(t.strip(".")) > 1]


def doc_text(e: Entry) -> str:
    # title, tags, aliases weighted x2; lesson signatures and entity type included
    extra = " ".join(e.aliases + e.signatures + ([e.entity_type, e.id] if e.kind == "entity" else [e.id]))
    tags = " ".join(e.tags)
    return f"{e.title} {e.title} {tags} {tags} {extra} {extra} {e.body}"


def bm25(query: str, entries: list[Entry], k1: float = 1.5, b: float = 0.75) -> list[float]:
    return bm25_texts(query, [doc_text(e) for e in entries], k1, b)


def bm25_texts(query: str, texts: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
    docs = [tokens(t) for t in texts]
    n = len(docs)
    if not n:
        return []
    avg = sum(map(len, docs)) / n or 1.0
    df: Counter = Counter()
    for d in docs:
        df.update(set(d))
    q = tokens(query)
    scores = []
    for d in docs:
        tf = Counter(d)
        s = 0.0
        for t in q:
            if t in tf:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(d) / avg))
        scores.append(s)
    return scores


class BM25Index:
    """Tokenised corpus built once; scoring a query is then cheap. Build it per
    graph build (the graph is rebuilt only when a file changed)."""

    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tfs = [Counter(tokens(t)) for t in texts]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.n = len(texts)
        self.avg = (sum(self.lens) / self.n if self.n else 0.0) or 1.0
        self.df: Counter = Counter()
        for tf in self.tfs:
            self.df.update(tf.keys())
        self.token_sets = [set(tf) for tf in self.tfs]

    def scores(self, query: str) -> list[float]:
        q = tokens(query)
        idf = {t: math.log(1 + (self.n - self.df[t] + 0.5) / (self.df[t] + 0.5)) for t in set(q) if t in self.df}
        out = []
        k1, b, avg = self.k1, self.b, self.avg
        for tf, ln in zip(self.tfs, self.lens):
            s = 0.0
            for t in q:
                f = tf.get(t)
                if f:
                    s += idf[t] * f * (k1 + 1) / (f + k1 * (1 - b + b * ln / avg))
            out.append(s)
        return out


def title_overlap(a: str, b: str) -> float:
    ta, tb = set(tokens(a)), set(tokens(b))
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


INLINE_MAX = 200          # more missing vectors than this: embed in the background, keyword-only meanwhile
_WARMING: set[tuple[str, str]] = set()


class Warming(RuntimeError):
    pass


class EmbedIndex:
    """Embedding scores for entries; vectors cached in SQLite (.cache/index.sqlite)
    keyed by model + entry id + content hash.

    EmbedIndex(path, llm) embeds through the configured API endpoint. Local models
    pass embed_docs / embed_query (embed_local.py). cosine_floor / list_floor, when
    set, replace the project defaults for this model (score ranges differ)."""

    def __init__(self, cache_path: Path, llm=None, model: str | None = None, embed_docs=None,
                 embed_query=None, cosine_floor: float | None = None, list_floor: float | None = None):
        from . import vectors
        path = Path(cache_path)
        if path.suffix == ".json":            # v0.4 location: one JSON file
            path = path.with_name("index.sqlite")
        self.path = path
        self.cache = vectors.VectorCache(path)
        self.model = model or ("api:" + (getattr(llm, "embed_model", "") or "default"))
        self._docs = embed_docs or (lambda texts: llm.embed(texts))
        self._query = embed_query or (lambda q: llm.embed([q])[0])
        self.cosine_floor = cosine_floor
        self.list_floor = list_floor

    def keys(self, entries: list[Entry]) -> list[tuple[str, str]]:
        out = []
        for e in entries:
            text = doc_text(e)
            out.append((f"{e.scope}:{e.id}:{hashlib.sha1(text.encode()).hexdigest()[:12]}", text))
        return out

    def ensure(self, entries: list[Entry], inline_max: int | None = INLINE_MAX) -> dict:
        kt = self.keys(entries)
        have = self.cache.get_many(self.model, [k for k, _ in kt])
        missing = [(k, t[:8000]) for k, t in kt if k not in have]
        if missing and inline_max is not None and len(missing) > inline_max:
            self._warm_in_background(missing)
            raise Warming(f"embedding index warming up ({len(missing)} notes); keyword search meanwhile")
        if missing:
            vecs = self._docs([t for _, t in missing])
            new = {k: v for (k, _), v in zip(missing, vecs)}
            self.cache.put_many(self.model, new)
            have.update(new)
        return {k: have[k] for k, _ in kt}

    def _warm_in_background(self, missing: list[tuple[str, str]]) -> None:
        import threading
        key = (str(self.path), self.model)
        if key in _WARMING:
            return
        _WARMING.add(key)

        def work():
            try:
                for i in range(0, len(missing), 64):
                    part = missing[i:i + 64]
                    vecs = self._docs([t for _, t in part])
                    self.cache.put_many(self.model, {k: v for (k, _), v in zip(part, vecs)})
            except Exception:
                pass
            finally:
                _WARMING.discard(key)

        threading.Thread(target=work, name="fieldbook-embed-warm", daemon=True).start()

    def scores(self, query: str, entries: list[Entry]) -> list[float]:
        from . import vectors
        vecs = self.ensure(entries)
        qv = self._query(query)
        keys = [k for k, _ in self.keys(entries)]
        return vectors.cosine_many(qv, [vecs[k] for k in keys])

    def prune(self, entries: list[Entry]) -> int:
        return self.cache.prune(self.model, {k for k, _ in self.keys(entries)})


def hybrid(query: str, entries: list[Entry], embed_index: EmbedIndex | None = None,
           kw_index: BM25Index | None = None):
    """Returns (fused {index: rrf score}, bm25 scores, cosine scores or None, note).
    kw_index, if given, must have been built from doc_text() of `entries`, in order."""
    kw = kw_index.scores(query) if kw_index is not None else bm25(query, entries)
    ranked_lists = [[i for i in sorted(range(len(entries)), key=lambda i: -kw[i]) if kw[i] > 0]]
    note, em = "", None
    if embed_index is not None:
        try:
            em = embed_index.scores(query, entries)
            lf = getattr(embed_index, "list_floor", None)
            lf = 0.2 if lf is None else lf
            ranked_lists.append([i for i in sorted(range(len(entries)), key=lambda i: -em[i])
                                 if em[i] > lf])
        except Exception as exc:  # network/model problems shouldn't break search
            em = None
            note = f"(embedding search unavailable, keyword only: {exc})"
    fused: dict[int, float] = {}
    for lst in ranked_lists:
        for rank, i in enumerate(lst):
            fused[i] = fused.get(i, 0.0) + 1.0 / (60 + rank)
    return fused, kw, em, note


def search(query: str, entries: list[Entry], limit: int = 8,
           embed_index: EmbedIndex | None = None) -> tuple[list[tuple[Entry, float]], str]:
    """Return (ranked hits, note). Uses reciprocal-rank fusion when embeddings
    are configured; falls back to BM25 alone if the embedding call fails."""
    if not entries:
        return [], ""
    fused, _, _, note = hybrid(query, entries, embed_index)
    order = sorted(fused, key=lambda i: -fused[i])[:limit]
    return [(entries[i], fused[i]) for i in order], note
