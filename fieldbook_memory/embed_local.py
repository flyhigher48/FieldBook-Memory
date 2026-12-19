"""Local embeddings: semantic search with no API key.

    pip install "fieldbook-memory[onnx]"          # onnxruntime, tokenizers, numpy
    fieldbook models pull embed            # downloads the model once (~130 MB)

    [models.embed]
    provider = "auto"                      # auto | local | api | none
    local_model = "arctic-embed-s"

provider = "auto" uses an API embedding endpoint when one is configured,
otherwise the local model when it is installed and downloaded, otherwise
keyword search only. Nothing is ever downloaded without `models pull`.

The default model is Snowflake's arctic-embed-s (Apache 2.0, 33 M parameters,
384 dimensions), pinned to a Hugging Face revision and checked by SHA-256.
"""
from __future__ import annotations

import hashlib
import os
import sys
import threading
import urllib.request
from pathlib import Path

DEFAULT = "arctic-embed-s"
MODELS = {
    "arctic-embed-s": {
        "repo": "Snowflake/snowflake-arctic-embed-s",
        "revision": "e596f507467533e48a2e17c007f0e1dacc837b33",
        "publisher": "Snowflake (US)", "license": "Apache-2.0",
        "files": {
            "onnx/model.onnx": "579c1f1778a0993eb0d2a1403340ffb491c769247fb46acc4f5cf8ac5b89c1e1",
            "tokenizer.json": "91f1def9b9391fdabe028cd3f3fcc4efd34e5d1f08c3bf2de513ebb5911a1854",
        },
        "dim": 384, "pooling": "cls", "max_tokens": 512,
        "query_prefix": "Represent this sentence for searching relevant passages: ",
        # cosine ranges differ per model: tuned on the knowledge benchmark (dev split)
        "cosine_floor": 0.6, "list_floor": 0.6,
    },
}
HF_BASE = os.environ.get("FIELDBOOK_HF_BASE", "https://huggingface.co")
_LOADED: dict[str, "LocalEmbedder"] = {}
_LOCK = threading.Lock()


class ModelMissing(RuntimeError):
    pass


def model_root() -> Path:
    env = os.environ.get("FIELDBOOK_MODEL_DIR")
    if env:
        return Path(env).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "fieldbook" / "models"
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "fieldbook" / "models"


def model_dir(name: str = DEFAULT) -> Path:
    return model_root() / name


def spec(name: str = DEFAULT) -> dict:
    if name not in MODELS:
        raise ValueError(f"unknown local model {name!r}; known: {', '.join(MODELS)}")
    return MODELS[name]


def deps_ok() -> str:
    """'' when onnxruntime, tokenizers and numpy import; else what is missing."""
    missing = []
    for mod in ("onnxruntime", "tokenizers", "numpy"):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    return ", ".join(missing)


def downloaded(name: str = DEFAULT) -> bool:
    d = model_dir(name)
    return all((d / f).is_file() for f in spec(name)["files"]) and (d / ".complete").is_file()


def available(name: str = DEFAULT) -> bool:
    return not deps_ok() and downloaded(name)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pull(name: str = DEFAULT, log=print) -> str:
    """Download the model files into model_dir(name), verifying SHA-256."""
    s = spec(name)
    d = model_dir(name)
    d.mkdir(parents=True, exist_ok=True)
    (d / ".complete").unlink(missing_ok=True)
    for rel, want in s["files"].items():
        dest = d / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and want and _sha256(dest) == want:
            log(f"  {rel}: already present")
            continue
        url = f"{HF_BASE}/{s['repo']}/resolve/{s['revision']}/{rel}"
        tmp = dest.with_name(dest.name + ".part")
        log(f"  {rel}: downloading {url}")
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as fh:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
        got = _sha256(tmp)
        if want and got != want:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"{rel}: checksum mismatch (got {got[:12]}…, want {want[:12]}…); not installed")
        tmp.replace(dest)
    (d / ".complete").write_text(s["revision"] + "\n", encoding="utf-8")
    return f"Installed {name} ({s['repo']}@{s['revision'][:10]}, {s['license']}) in {d}."


class LocalEmbedder:
    def __init__(self, name: str = DEFAULT):
        missing = deps_ok()
        if missing:
            raise ModelMissing(f"local embeddings need {missing}: pip install \"fieldbook-memory[onnx]\"")
        if not downloaded(name):
            raise ModelMissing(f"model {name} is not downloaded: fieldbook models pull embed")
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.name, self.spec, self.np = name, spec(name), np
        d = model_dir(name)
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self.sess = ort.InferenceSession(str(d / "onnx" / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}
        tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        if hasattr(tok, "enable_truncation"):          # tokenizers 0.x
            tok.enable_truncation(max_length=self.spec["max_tokens"])
            tok.enable_padding()
            self.tok = tok
        else:                                          # tokenizers 1.x: settings come from tokenizer.json
            self.tok = tok.compile()
        self._lock = threading.Lock()

    def _run(self, texts: list[str], batch: int = 32) -> list:
        np = self.np
        out = []
        for i in range(0, len(texts), batch):
            enc = self.tok.encode_batch(texts[i:i + batch])
            n = self.spec["max_tokens"]
            ids = np.array([list(e.ids)[:n] for e in enc], dtype=np.int64)
            mask = np.array([list(e.attention_mask)[:n] for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            with self._lock:
                hidden = self.sess.run(None, feed)[0]
            if self.spec["pooling"] == "cls":
                v = hidden[:, 0, :]
            else:
                m = mask[..., None].astype(hidden.dtype)
                v = (hidden * m).sum(1) / np.clip(m.sum(1), 1e-9, None)
            v = v / np.clip(np.linalg.norm(v, axis=1, keepdims=True), 1e-12, None)
            out.extend(v.astype(np.float32))
        return out

    def embed_docs(self, texts: list[str]) -> list:
        return self._run([t or " " for t in texts])

    def embed_query(self, query: str):
        return self._run([self.spec["query_prefix"] + query])[0]


def embedder(name: str = DEFAULT) -> LocalEmbedder:
    with _LOCK:
        e = _LOADED.get(name)
        if e is None:
            e = _LOADED[name] = LocalEmbedder(name)
        return e


def index_for(mem, name: str | None = None):
    """An EmbedIndex backed by the local model, or None when it is not available."""
    from .search import EmbedIndex
    name = name or local_model_name(mem.cfg)
    if not available(name):
        return None
    e = embedder(name)
    s = spec(name)
    return EmbedIndex(mem.store.mem_dir / ".cache" / "index.sqlite", model=f"local:{name}",
                      embed_docs=e.embed_docs, embed_query=e.embed_query,
                      cosine_floor=s["cosine_floor"], list_floor=s["list_floor"])


def provider(cfg) -> str:
    t = (getattr(cfg, "models", {}) or {}).get("embed") or {}
    p = str(t.get("provider") or os.environ.get("FIELDBOOK_EMBED") or "auto").lower()
    return p if p in ("auto", "local", "api", "none") else "auto"


def local_model_name(cfg) -> str:
    t = (getattr(cfg, "models", {}) or {}).get("embed") or {}
    return str(t.get("local_model") or DEFAULT)


def status(cfg, api_ok: bool) -> tuple[str, str]:
    """(which embedder is in use, detail) for doctor."""
    p = provider(cfg)
    name = local_model_name(cfg)
    if p == "none":
        return "none", "off ([models.embed] provider = \"none\"): keyword search only"
    if p in ("api", "auto") and api_ok:
        return "api", "API endpoint"
    if p in ("local", "auto"):
        miss = deps_ok()
        if miss:
            return "none", f"local model unavailable: install {miss} (pip install \"fieldbook-memory[onnx]\")"
        if not downloaded(name):
            return "none", f"local model {name} not downloaded: fieldbook models pull embed"
        return "local", f"{name} ({spec(name)['publisher']}, {spec(name)['license']}) in {model_dir(name)}"
    return "none", "no API endpoint configured (provider = \"api\")"


def warm(mem, log=print) -> str:
    """Embed every entry now (after `models pull`, or from `rebuild`)."""
    idx = mem._embed_index()
    if idx is None:
        return "No embedding model in use; nothing to index."
    import time as _t
    entries = [e for e in mem.graph.nodes.values()]
    t0 = _t.perf_counter()
    idx.ensure(entries, inline_max=None)
    idx.prune(entries)
    return f"Embedded {len(entries)} entries with {idx.model} in {_t.perf_counter() - t0:.1f} s."
