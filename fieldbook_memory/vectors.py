"""Embedding vectors cached in SQLite: .agent-memory/.cache/index.sqlite.

A cache, never the source of truth: delete the file and vectors are recomputed
from the Markdown entries. Rows are keyed by (model, key) where key is
`scope:id:content-hash`, so editing an entry or switching models never serves
a stale vector. WAL mode and a busy timeout let the daemon and the MCP server
share the file.
"""
from __future__ import annotations

import sqlite3
import threading
from array import array
from pathlib import Path

try:                                  # optional: fast cosine for large vaults
    import numpy as _np
except ImportError:                   # pragma: no cover - exercised without numpy
    _np = None

_MEM: dict[tuple[str, str], dict[str, object]] = {}     # (db path, model) → {key: vector}
_LOCK = threading.Lock()


def _pack(vec) -> bytes:
    return array("f", (float(x) for x in vec)).tobytes()


def _unpack(blob: bytes):
    a = array("f")
    a.frombytes(blob)
    return _np.frombuffer(blob, dtype=_np.float32) if _np is not None else list(a)


class VectorCache:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _conn(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(self.path, timeout=10)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=10000")
        c.execute("CREATE TABLE IF NOT EXISTS vectors (model TEXT NOT NULL, key TEXT NOT NULL, dim INTEGER NOT NULL, "
                  "vec BLOB NOT NULL, PRIMARY KEY (model, key))")
        return c

    def _mem(self, model: str) -> dict:
        k = (str(self.path), model)
        with _LOCK:
            m = _MEM.get(k)
            if m is None:
                m = {}
                if self.path.exists():
                    c = self._conn()
                    try:
                        for key, blob in c.execute("SELECT key, vec FROM vectors WHERE model = ?", (model,)):
                            m[key] = _unpack(blob)
                    finally:
                        c.close()
                _MEM[k] = m
            return m

    def get_many(self, model: str, keys: list[str]) -> dict:
        m = self._mem(model)
        return {k: m[k] for k in keys if k in m}

    def put_many(self, model: str, items: dict) -> None:
        if not items:
            return
        c = self._conn()
        try:
            with c:
                c.executemany("INSERT OR REPLACE INTO vectors (model, key, dim, vec) VALUES (?, ?, ?, ?)",
                              [(model, k, len(v), _pack(v)) for k, v in items.items()])
        finally:
            c.close()
        m = self._mem(model)
        with _LOCK:
            for k, v in items.items():
                m[k] = _np.asarray(v, dtype=_np.float32) if _np is not None else list(v)

    def count(self, model: str | None = None) -> int:
        if not self.path.exists():
            return 0
        c = self._conn()
        try:
            q = "SELECT COUNT(*) FROM vectors" + (" WHERE model = ?" if model else "")
            return int(c.execute(q, (model,) if model else ()).fetchone()[0])
        finally:
            c.close()

    def prune(self, model: str, live: set[str]) -> int:
        """Delete this model's vectors whose key is not in `live`."""
        m = self._mem(model)
        dead = [k for k in list(m) if k not in live]
        if not dead:
            return 0
        c = self._conn()
        try:
            with c:
                c.executemany("DELETE FROM vectors WHERE model = ? AND key = ?", [(model, k) for k in dead])
        finally:
            c.close()
        with _LOCK:
            for k in dead:
                m.pop(k, None)
        return len(dead)

    def models(self) -> dict[str, int]:
        if not self.path.exists():
            return {}
        c = self._conn()
        try:
            return {m: n for m, n in c.execute("SELECT model, COUNT(*) FROM vectors GROUP BY model")}
        finally:
            c.close()


def drop(path: Path) -> bool:
    """Delete the cache file (and its WAL files). True if anything was removed."""
    path = Path(path)
    with _LOCK:
        for k in [k for k in _MEM if k[0] == str(path)]:
            del _MEM[k]
    gone = False
    for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        if p.exists():
            p.unlink()
            gone = True
    return gone


def cosine_many(q, vecs: list) -> list[float]:
    """Cosine of q against each vector (vectors need not be normalised)."""
    if not vecs:
        return []
    if _np is not None:
        qa = _np.asarray(q, dtype=_np.float32)
        mat = _np.vstack([_np.asarray(v, dtype=_np.float32) for v in vecs])
        qn = float(_np.linalg.norm(qa)) or 1.0
        norms = _np.linalg.norm(mat, axis=1)
        norms[norms == 0] = 1.0
        return ((mat @ qa) / (norms * qn)).astype(float).tolist()
    import math
    qn = math.sqrt(sum(x * x for x in q)) or 1.0
    out = []
    for v in vecs:
        vn = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append(sum(a * b for a, b in zip(q, v)) / (qn * vn))
    return out
