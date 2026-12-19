"""Pluggable reranker for retrieval candidates.

  [retrieval] reranker = "none" | "llm" | "onnx" | "http"

  none   keep the fused order (default)
  llm    model task `rerank`; only when there are > 12 candidates and the scores
         are flat (top1/top5 < 1.3); 1.5 s timeout; invented ids are dropped;
         results cached per (query, candidate set)
  onnx   local cross-encoder (onnx_model = path to a directory with model.onnx and
         tokenizer.json); needs `onnxruntime` and `tokenizers`
  http   POST {model, query, documents} to http_url (TEI / Jina / Cohere-style
         /rerank) → [{index, relevance_score}]

Any failure or timeout returns the input order unchanged, with a note.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import re
import urllib.request
from collections import OrderedDict
from pathlib import Path

MIN_CANDIDATES = 12
FLATNESS = 1.3
CACHE_SIZE = 256
_CACHE: "OrderedDict[str, list[str]]" = OrderedDict()
_POOL = cf.ThreadPoolExecutor(max_workers=2, thread_name_prefix="oc-rerank")
_ONNX: dict = {}

Candidate = tuple[str, str, float]          # (id, text, score)


def flat(scores: list[float]) -> bool:
    s = sorted(scores, reverse=True)
    if len(s) < 5 or s[4] <= 0:
        return False
    return s[0] / s[4] < FLATNESS


def _key(query: str, cands: list[Candidate], mode: str) -> str:
    h = hashlib.sha1(f"{mode}\n{query}\n".encode())
    for cid, text, _ in cands:
        h.update(f"{cid}\x00{hashlib.sha1(text.encode()).hexdigest()[:8]}\n".encode())
    return h.hexdigest()


def _cached(key: str) -> list[str] | None:
    v = _CACHE.get(key)
    if v is not None:
        _CACHE.move_to_end(key)
    return v


def _store(key: str, order: list[str]) -> None:
    _CACHE[key] = order
    _CACHE.move_to_end(key)
    while len(_CACHE) > CACHE_SIZE:
        _CACHE.popitem(last=False)


def rerank(query: str, cands: list[Candidate], retrieval_cfg, llm=None) -> tuple[list[str], str]:
    """Return (ids in new order, note). The order always holds exactly the input ids."""
    ids = [c[0] for c in cands]
    mode = (getattr(retrieval_cfg, "reranker", "none") or "none").lower()
    if mode == "none" or len(cands) < 2:
        return ids, ""
    if mode == "llm" and (len(cands) <= MIN_CANDIDATES or not flat([c[2] for c in cands])):
        return ids, ""
    key = _key(query, cands, mode)
    hit = _cached(key)
    if hit is not None:
        return hit, f"reranked ({mode}, cached)"
    timeout = float(getattr(retrieval_cfg, "rerank_timeout_s", 1.5) or 1.5)
    fn = {"llm": _llm, "onnx": _onnx, "http": _http}.get(mode)
    if fn is None:
        return ids, f"(unknown reranker {mode!r}; kept fused order)"
    fut = _POOL.submit(fn, query, cands, retrieval_cfg, llm)
    try:
        order = fut.result(timeout=timeout)
    except cf.TimeoutError:
        return ids, f"(reranker {mode} timed out after {timeout:g}s; kept fused order)"
    except Exception as exc:
        return ids, f"(reranker {mode} failed: {exc}; kept fused order)"
    seen = set(ids)
    order = [i for i in dict.fromkeys(order) if i in seen]          # drop invented ids
    order += [i for i in ids if i not in order]                      # keep the rest, in fused order
    _store(key, order)
    return order, f"reranked ({mode})"


# ---- backends -------------------------------------------------------------------------------
RERANK_SYSTEM = ("Rank project-memory entries by how useful each is for answering the question. "
                 "Use only the ids given. Return {\"ranked\": [ids, most useful first]}; leave out "
                 "entries that do not help.")


def _llm(query, cands, _cfg, llm):
    if llm is None or not getattr(llm, "can_chat", False):
        raise RuntimeError("no model for task `rerank`")
    body = "\n".join(f"[{cid}] {' '.join(text.split())[:300]}" for cid, text, _ in cands)
    data = llm.chat_json(RERANK_SYSTEM, f"Question: {query}\n\nEntries:\n{body}", 300)
    ranked = data.get("ranked") or []
    return [str(x).strip("[] ") for x in ranked if isinstance(x, (str, int))]


def _http(query, cands, cfg, _llm):
    url = getattr(cfg, "http_url", "")
    if not url:
        raise RuntimeError("[retrieval] http_url is not set")
    payload = {"query": query, "documents": [t for _, t, _ in cands], "texts": [t for _, t, _ in cands]}
    if getattr(cfg, "http_model", ""):
        payload["model"] = cfg.http_model
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=float(getattr(cfg, "rerank_timeout_s", 1.5) or 1.5)) as r:
        data = json.loads(r.read().decode("utf-8"))
    rows = data.get("results", data) if isinstance(data, dict) else data
    scored = []
    for row in rows or []:
        i = row.get("index")
        s = row.get("relevance_score", row.get("score"))
        if isinstance(i, int) and 0 <= i < len(cands) and isinstance(s, (int, float)):
            scored.append((s, cands[i][0]))
    return [cid for _, cid in sorted(scored, key=lambda x: -x[0])]


def _onnx(query, cands, cfg, _llm):
    d = Path(getattr(cfg, "onnx_model", "") or "")
    if not d.is_dir():
        raise RuntimeError("[retrieval] onnx_model must name a directory with model.onnx and tokenizer.json")
    sess, tok = _ONNX.get(str(d), (None, None))
    if sess is None:
        import onnxruntime as ort          # optional dependency
        from tokenizers import Tokenizer
        sess = ort.InferenceSession(str(d / "model.onnx"), providers=["CPUExecutionProvider"])
        tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        tok.enable_truncation(512)
        tok.enable_padding()
        _ONNX[str(d)] = (sess, tok)
    import numpy as np
    enc = tok.encode_batch([(query, re.sub(r"\s+", " ", t)[:2000]) for _, t, _ in cands])
    feeds = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
             "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
    names = {i.name for i in sess.get_inputs()}
    if "token_type_ids" in names:
        feeds["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
    logits = sess.run(None, {k: v for k, v in feeds.items() if k in names})[0]
    scores = [float(x[0] if getattr(x, "shape", ()) else x) for x in logits]
    return [cands[i][0] for i in sorted(range(len(cands)), key=lambda i: -scores[i])]
